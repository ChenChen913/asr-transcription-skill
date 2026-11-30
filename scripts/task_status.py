# -*- coding: utf-8 -*-
"""One shared vocabulary for "did this task actually work?".

Why a separate key. Every script already has its own status words: the probe
returns MediaInfo.status (ok/partial/needs_cookie/unsupported/error), batch
records use ok/skipped/failed/timeout, qc_check.py reports OK/REVIEW/ERROR,
and online_transcribe.py reports windows. Those are kept exactly as they are.
What was missing is a single answer a caller can read without knowing which
script wrote the file:

    "task_status": "completed" | "partial" | "needs_review" | "failed"
    "task_reasons": ["why the task is not completed", ...]

completed    the requested product exists and nothing known is missing
partial      the product exists but is known to cover less than requested
             (missing audio windows, low text coverage, failed batch entries)
needs_review the product exists but a known signal says it may be wrong
             (unreliable timeline, QC REVIEW, sources need adjudication)
failed       no usable product (no text/segments, QC ERROR, everything failed)

Invariant worth stating out loud: writing the .md/.json pair, or exiting 0,
does NOT imply "completed". A half-covered subtitle track is "partial"; a
transcript whose timestamps are known to be shifted is "needs_review".

Severity order below is what merge/combine() uses: one broken part makes the
whole task broken, so a later observation can only ever raise the severity.
"""

VALUES = ("completed", "partial", "needs_review", "failed")
SEVERITY = {"completed": 0, "partial": 1, "needs_review": 2, "failed": 3}


def normalize(status, reasons=None):
    """Validate one status and return the exact key pair to write."""
    if status not in SEVERITY:
        raise ValueError("unknown task_status: %r" % (status,))
    clean = []
    for reason in reasons or []:
        if reason is None:
            continue
        reason = str(reason).strip()
        if reason and reason not in clean:
            clean.append(reason)
    return {"task_status": status, "task_reasons": clean}


def worst(statuses):
    """Reduce several statuses to the most severe one (failed > ... > completed)."""
    picked = "completed"
    for status in statuses:
        if status not in SEVERITY:
            raise ValueError("unknown task_status: %r" % (status,))
        if SEVERITY[status] > SEVERITY[picked]:
            picked = status
    return picked


def combine(status, reasons, extra_status, extra_reasons=None):
    """Fold one more observation into (status, reasons); returns the pair."""
    pair = normalize(extra_status, extra_reasons)
    reasons = [str(r).strip() for r in (reasons or [])
               if r is not None and str(r).strip()]
    for reason in pair["task_reasons"]:
        if reason not in reasons:
            reasons.append(reason)
    return worst([status, extra_status]), reasons
