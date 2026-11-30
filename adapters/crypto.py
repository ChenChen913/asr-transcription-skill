# -*- coding: utf-8 -*-
"""Pure-Python AES-128-CBC (no third-party dependency).

Two callers need it and neither may add a hard dependency:
  * yangshipin_adapter.py signs the playvinfo request with AES-128-CBC and a
    fixed key/IV (this is what ysp.js did with node's crypto);
  * HLS AES-128 media segments (EXT-X-KEY:METHOD=AES-128).

The pure implementation is intentionally the only path: one code path, testable
offline against FIPS-197 / SP800-38A vectors, no optional C backend whose
absence would only show up on the machine of whoever is unlucky. Speed is not an
issue - an HLS audio window is a few MB at most, and only when encrypted.
"""
import binascii

# --- GF(2^8) arithmetic -----------------------------------------------------

def _xtime(a):
    a <<= 1
    return (a ^ 0x11B) & 0xFF if a & 0x100 else a


def _gmul(a, b):
    r = 0
    while b:
        if b & 1:
            r ^= a
        a = _xtime(a)
        b >>= 1
    return r


def _build_tables():
    sbox = [0] * 256
    inv = [0] * 256
    for x in range(256):
        # multiplicative inverse in GF(2^8), 0 maps to 0
        if x == 0:
            iv = 0
        else:
            iv = 1
            for _ in range(254):
                iv = _gmul(iv, x)
        s = iv
        for k in range(1, 5):
            s ^= ((iv << k) | (iv >> (8 - k))) & 0xFF
        s ^= 0x63
        sbox[x] = s
        inv[s] = x
    return sbox, inv


SBOX, INV_SBOX = _build_tables()
RCON = [0x01, 0x02, 0x04, 0x08, 0x10, 0x20, 0x40, 0x80, 0x1B, 0x36]


def _expand_key(key):
    assert len(key) == 16
    w = [list(key[i:i + 4]) for i in range(0, 16, 4)]
    for i in range(4, 44):
        t = list(w[i - 1])
        if i % 4 == 0:
            t = t[1:] + t[:1]
            t = [SBOX[b] for b in t]
            t[0] ^= RCON[i // 4 - 1]
        w.append([w[i - 4][j] ^ t[j] for j in range(4)])
    return [sum(w[4 * r:4 * r + 4], []) for r in range(11)]


def _add_round_key(s, rk):
    return [s[i] ^ rk[i] for i in range(16)]


def _sub_bytes(s, box):
    return [box[b] for b in s]


def _shift_rows(s):
    out = [0] * 16
    for c in range(4):
        for r in range(4):
            out[4 * c + r] = s[4 * ((c + r) % 4) + r]
    return out


def _inv_shift_rows(s):
    out = [0] * 16
    for c in range(4):
        for r in range(4):
            out[4 * ((c + r) % 4) + r] = s[4 * c + r]
    return out


def _mix_columns(s):
    out = [0] * 16
    for c in range(4):
        a = s[4 * c:4 * c + 4]
        out[4 * c + 0] = _gmul(a[0], 2) ^ _gmul(a[1], 3) ^ a[2] ^ a[3]
        out[4 * c + 1] = a[0] ^ _gmul(a[1], 2) ^ _gmul(a[2], 3) ^ a[3]
        out[4 * c + 2] = a[0] ^ a[1] ^ _gmul(a[2], 2) ^ _gmul(a[3], 3)
        out[4 * c + 3] = _gmul(a[0], 3) ^ a[1] ^ a[2] ^ _gmul(a[3], 2)
    return out


def _inv_mix_columns(s):
    out = [0] * 16
    for c in range(4):
        a = s[4 * c:4 * c + 4]
        out[4 * c + 0] = _gmul(a[0], 14) ^ _gmul(a[1], 11) ^ _gmul(a[2], 13) ^ _gmul(a[3], 9)
        out[4 * c + 1] = _gmul(a[0], 9) ^ _gmul(a[1], 14) ^ _gmul(a[2], 11) ^ _gmul(a[3], 13)
        out[4 * c + 2] = _gmul(a[0], 13) ^ _gmul(a[1], 9) ^ _gmul(a[2], 14) ^ _gmul(a[3], 11)
        out[4 * c + 3] = _gmul(a[0], 11) ^ _gmul(a[1], 13) ^ _gmul(a[2], 9) ^ _gmul(a[3], 14)
    return out


def encrypt_block(block, round_keys):
    s = _add_round_key(list(block), round_keys[0])
    for r in range(1, 10):
        s = _mix_columns(_shift_rows(_sub_bytes(s, SBOX)))
        s = _add_round_key(s, round_keys[r])
    s = _shift_rows(_sub_bytes(s, SBOX))
    return _add_round_key(s, round_keys[10])


def decrypt_block(block, round_keys):
    s = _add_round_key(list(block), round_keys[10])
    for r in range(9, 0, -1):
        s = _inv_shift_rows(_sub_bytes(s, INV_SBOX))
        s = _add_round_key(s, round_keys[r])
        s = _inv_mix_columns(s)
    s = _inv_shift_rows(_sub_bytes(s, INV_SBOX))
    return _add_round_key(s, round_keys[0])


# --- CBC mode ---------------------------------------------------------------

def pkcs7_pad(data, block=16):
    n = block - (len(data) % block)
    return data + bytes([n]) * n


def pkcs7_unpad(data, block=16):
    if not data or len(data) % block:
        return data
    n = data[-1]
    if n < 1 or n > block or data[-n:] != bytes([n]) * n:
        return data          # not padded; return as-is instead of corrupting
    return data[:-n]


def _xor(a, b):
    return bytes(x ^ y for x, y in zip(a, b))


def encrypt_cbc(key, iv, data, pad=True):
    rk = _expand_key(bytes(key))
    if pad:
        data = pkcs7_pad(data)
    out = []
    prev = bytes(iv)
    for i in range(0, len(data), 16):
        block = _xor(data[i:i + 16], prev)
        ct = bytes(encrypt_block(block, rk))
        out.append(ct)
        prev = ct
    return b"".join(out)


def decrypt_cbc(key, iv, data, unpad=True):
    rk = _expand_key(bytes(key))
    if len(data) % 16:
        data = data[:len(data) - (len(data) % 16)]
    out = []
    prev = bytes(iv)
    for i in range(0, len(data), 16):
        block = data[i:i + 16]
        out.append(_xor(bytes(decrypt_block(block, rk)), prev))
        prev = block
    plain = b"".join(out)
    return pkcs7_unpad(plain) if unpad else plain


def encrypt_cbc_hex_upper(key_hex, iv_hex, text):
    """yangshipin's cKey: uppercase hex of AES-128-CBC over a UTF-8 string."""
    key = binascii.unhexlify(key_hex)
    iv = binascii.unhexlify(iv_hex)
    return binascii.hexlify(encrypt_cbc(key, iv, text.encode("utf-8"))).decode().upper()
