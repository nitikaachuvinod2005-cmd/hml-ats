"""Compare Gemini models on the SAME resumes: speed, reliability and agreement.

Usage (from the ats-web folder, key set, .venv active):
    python benchmark.py "C:\\path\\to\\resume_folder" "Python, SQL, Excel" gemini-3.1-flash-lite,gemini-3.5-flash-lite,gemini-3.7-flash
Optional: --nice "Power BI, Tableau"  --n 10  --batch 5  --rpm 10
The first model in the list is the reference the others are compared with.
Use 'offline' as a model name to include the built-in rule reader (no Gemini).
"""
import argparse
import csv
import os
import sys
import tempfile
import time
from pathlib import Path

from app import pipeline
from app.extractors import GeminiExtractor, RateLimiter, RuleExtractor, clean_error
from app.schemas import JobRequirements
from app.session import SessionStore


class Timed:
    """Wraps an extractor and records how long each Gemini call really took (retries and waits included)."""

    def __init__(self, inner):
        self.inner, self.times, self.errors = inner, [], 0

    def extract_batch(self, job, items):
        t = time.time()
        try:
            return self.inner.extract_batch(job, items)
        except Exception:
            self.errors += 1
            raise
        finally:
            self.times.append(time.time() - t)


def skills(s):
    return [x.strip() for x in s.replace("\n", ",").split(",") if x.strip()]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("folder")
    ap.add_argument("must")
    ap.add_argument("models")
    ap.add_argument("--nice", default="")
    ap.add_argument("--n", type=int, default=10)
    ap.add_argument("--batch", type=int, default=5)
    ap.add_argument("--rpm", type=int, default=10)
    ap.add_argument("--workers", type=int, default=2)
    a = ap.parse_args()

    files = sorted(p for p in Path(a.folder).iterdir() if p.suffix.lower() in (".pdf", ".docx", ".txt"))
    if not files:
        sys.exit("No .pdf/.docx/.txt files found in that folder.")
    job = JobRequirements(title="Benchmark", must_have=skills(a.must), nice_to_have=skills(a.nice), shortlist_n=a.n)
    store = SessionStore(root=Path(tempfile.mkdtemp()) / "w")
    ws = store.create()
    for p in files:
        ws.add_upload(p.name, [p.read_bytes()], max_bytes=20 * 2**20, max_files=500)
    t = time.time()
    problems = pipeline.prepare(ws)
    print(f"{len(files)} resumes read and redacted locally in {time.time() - t:.1f}s "
          f"({len(problems)} with problems)\nRunning each model with batch size {a.batch}, {a.rpm} calls/min...\n")

    rows, ref_short = [], None
    for model in a.models.split(","):
        model = model.strip()
        limiter = RateLimiter(a.rpm)
        inner = RuleExtractor() if model == "offline" else GeminiExtractor(os.environ["GEMINI_API_KEY"], model, limiter)
        ex = Timed(inner)
        ws.extracts.clear()
        ws.results = []
        ws.job, ws.cancelled = job, False
        err = ""
        t0 = time.time()
        try:
            pipeline.extract_all(ws, job, ex, batch_size=a.batch, workers=a.workers)
        except pipeline.ProcessingError as e:
            err = str(e)[:80]
        wall = time.time() - t0
        pipeline.score_all(ws, job, problems)
        res = [r for r in ws.results if r.readable]
        short = {r.candidate_id for r in ws.results if r.shortlisted}
        if ref_short is None:
            ref_short = short
        unverified = sum(any("no supporting line" in f for f in r.flags) for r in res)
        row = {
            "model": model, "resumes_done": f"{len(ws.extracts)}/{len(files)}", "total_s": round(wall, 1),
            "calls": len(ex.times), "avg_call_s": round(sum(ex.times) / max(len(ex.times), 1), 1),
            "slowest_call_s": round(max(ex.times, default=0), 1), "failed_calls": ex.errors,
            "unverified_claims": unverified,
            "avg_score": round(sum(r.score for r in res) / max(len(res), 1), 1),
            "shortlist_overlap": f"{len(short & ref_short)}/{len(ref_short)}", "error": err,
        }
        rows.append(row)
        print(row)
    store.wipe(ws.session_id)

    print("\n" + " | ".join(rows[0].keys()))
    for r in rows:
        print(" | ".join(str(v) for v in r.values()))
    with open("benchmark_results.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)
    print("\nSaved benchmark_results.csv")


if __name__ == "__main__":
    try:
        main()
    except Exception as e:  # noqa: BLE001
        sys.exit("Benchmark stopped: " + clean_error(e))
