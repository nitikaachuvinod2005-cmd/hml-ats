"""The fixed workflow: read -> remove personal fields -> extract -> score -> rank.
One resume is handled at a time while reading, so memory stays flat."""
from __future__ import annotations

import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from .extractors import Extractor, QuotaExhausted, clean_error, is_temporary
from .reader import read_resume
from .redact import find_email, looks_like_injection, redact
from .schemas import CandidateExtract, JobRequirements
from .scoring import rank_and_shortlist, score_candidate
from .session import Workspace


def _stem_name(original: str) -> str:
    return re.sub(r"[_\-]+", " ", Path(original).stem).strip() or original


def prepare(ws: Workspace) -> dict[str, list[str]]:
    """Read and redact every uploaded file. Returns {candidate_id: [flags]} for the unreadable ones."""
    problems: dict[str, list[str]] = {}
    ws.progress = {"stage": "reading", "done": 0, "total": len(ws.files)}
    items = list(ws.files.items())
    reads = (read_resume(f.path) for _, f in items)           # one at a time: the PDF reader is not thread-safe
    return _redact_reads(ws, items, reads, problems)


def _redact_reads(ws: Workspace, items, reads, problems):
    for i, ((cid, f), rr) in enumerate(zip(items, reads), 1):
        if ws.cancelled:
            break
        flags: list[str] = []
        if rr.error:
            flags.append(rr.error + ": review it manually")
        elif rr.scanned or len(rr.text.strip()) < 40:
            flags.append("Looks like a scanned image with no readable text: review it manually")
        if flags:
            problems[cid] = flags
            ws.names[cid] = _stem_name(f.original_name)
        else:
            mail = find_email(rr.text)
            if mail:
                ws.emails[cid] = mail
            red = redact(rr.text, filename_hint=_stem_name(f.original_name))
            ws.texts[cid] = red.text
            ws.names[cid] = red.display_name or _stem_name(f.original_name)
            if rr.truncated:
                problems.setdefault(cid, []).append("Resume was very long: only the first part was read")
            if looks_like_injection(rr.text):
                problems.setdefault(cid, []).append(
                    "Contains text that looks like instructions to an AI: check this resume by hand")
        ws.progress["done"] = i
    return problems


class ProcessingError(Exception):
    """A failure whose message is safe and useful to show to HR."""


def extract_all(ws: Workspace, job: JobRequirements, extractor: Extractor, *,
                batch_size: int = 5, workers: int = 2) -> None:
    ids = [cid for cid in ws.texts if cid not in ws.extracts]
    batches = [ids[i:i + batch_size] for i in range(0, len(ids), batch_size)]
    ws.progress = {"stage": "analysing", "done": 0, "total": len(ids)}

    state = {"fatal": None, "last_error": None}

    def run(batch: list[str]) -> list[CandidateExtract]:
        if state["fatal"] or ws.cancelled:
            return []
        items = [(cid, ws.texts[cid]) for cid in batch]
        try:
            got = extractor.extract_batch(job, items)
            by_id = {e.candidate_id: e for e in got if e.candidate_id in batch}
            if set(by_id) == set(batch) and len(got) == len(batch):
                return [by_id[c] for c in batch]
        except QuotaExhausted as e:
            state["fatal"] = str(e)
            return []
        except Exception as e:  # noqa: BLE001
            state["last_error"] = clean_error(e)
            if is_temporary(e):          # Gemini is busy or limiting us: one-by-one would only make it worse
                return []
        out = []
        for cid, text in items:          # wrong shape or count: retry each resume on its own
            try:
                got = extractor.extract_batch(job, [(cid, text)])
                if len(got) == 1:
                    e = got[0]
                    e.candidate_id = cid
                    out.append(e)
            except QuotaExhausted as e:
                state["fatal"] = str(e)
                break
            except Exception as e:  # noqa: BLE001
                state["last_error"] = clean_error(e)
                if is_temporary(e):
                    break
        return out

    with ThreadPoolExecutor(max_workers=max(workers, 1)) as pool:
        for res in pool.map(run, batches):
            for e in res:
                ws.extracts[e.candidate_id] = e
            ws.progress["done"] = len(ws.extracts)
            if ws.cancelled:
                break
    if state["fatal"]:
        raise ProcessingError(state["fatal"])
    if ids and not ws.extracts and not ws.cancelled:
        raise ProcessingError("Gemini returned nothing for these resumes. Last error: "
                              + (state["last_error"] or "unknown") + ". Check the key, the model name and your limits.")


def score_all(ws: Workspace, job: JobRequirements, problems: dict[str, list[str]]) -> None:
    results = []
    for cid, f in ws.files.items():
        flags = list(problems.get(cid, []))
        if cid in ws.texts and cid in ws.extracts:
            r = score_candidate(job, ws.extracts[cid], ws.texts[cid], ws.names[cid], extra_flags=flags)
        else:
            r = score_candidate(job, None, "", ws.names.get(cid, f.original_name), readable=False,
                                extra_flags=flags or ["Analysis failed for this resume: review it manually"])
            r.candidate_id = cid
        r.email = ws.emails.get(cid)
        results.append(r)
    ws.results = rank_and_shortlist(results, job)
    ws.progress = {"stage": "done", "done": len(results), "total": len(results)}


def process_batch(ws: Workspace, job: JobRequirements, extractor: Extractor, *,
                  batch_size: int = 5, workers: int = 2) -> None:
    ws.job = job
    ws.cancelled = False
    problems = prepare(ws)
    if ws.cancelled:
        return
    extract_all(ws, job, extractor, batch_size=batch_size, workers=workers)
    if ws.cancelled:
        return
    score_all(ws, job, problems)
