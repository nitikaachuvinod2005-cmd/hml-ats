"""Web layer (Starlette). Start with:  uvicorn app.main:app --host 0.0.0.0 --port $PORT"""
from __future__ import annotations

import asyncio
import re
import tempfile
import threading
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import urlparse

from pydantic import ValidationError
from starlette.applications import Starlette
from starlette.background import BackgroundTask
from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response
from starlette.routing import Route

from . import auth, chat, config, export, jdparse, pipeline
from .extractors import GeminiExtractor, RateLimiter, RuleExtractor
from .reader import read_resume
from .schemas import JobRequirements
from .session import SessionStore, UploadError
from .skills import DEFAULT as SKILLS, SEED, _norm

_ACRONYMS = {"sql", "aws", "gcp", "etl", "nlp", "sas", "spss", "api", "ml", "ai", "bi", "css", "html", "php", "r", "c", "hr"}
_SPECIAL = {"power bi": "Power BI", "javascript": "JavaScript", "typescript": "TypeScript", "tensorflow": "TensorFlow",
            "pytorch": "PyTorch", "mysql": "MySQL", "postgresql": "PostgreSQL", "github": "GitHub", ".net": ".NET"}


def _display(skill: str) -> str:
    if skill in _SPECIAL:
        return _SPECIAL[skill]
    return " ".join(w.upper() if w in _ACRONYMS else w.capitalize() for w in skill.split())


DISPLAY = {_norm(k): _display(_norm(k)) for k in SEED}          # 'power bi' -> 'Power BI' for the screen

WEB = Path(__file__).parent / "web"
COOKIE = "ats_session"
MAX_SESSIONS = 3          # keeps memory safe on a 512 MB server
STATIC = {"app.js": "text/javascript", "style.css": "text/css", "logo.png": "image/png"}
HEADERS = {
    "Content-Security-Policy": "default-src 'self'; img-src 'self' data:; frame-ancestors 'none'",
    "X-Content-Type-Options": "nosniff", "Referrer-Policy": "same-origin", "Cache-Control": "no-store",
}


class State:
    """Everything the routes share. Built once; tests can build their own."""

    def __init__(self, settings: config.Settings, accounts: auth.Accounts, store: SessionStore, extractor, chat_model):
        self.settings, self.accounts, self.store = settings, accounts, store
        self.extractor, self.chat_model = extractor, chat_model
        self.jobs: dict[str, threading.Thread] = {}


def build_state(settings: config.Settings | None = None) -> State:
    s = settings or config.load()
    store = SessionStore(idle_seconds=s.idle_minutes * 60)
    store.sweep_orphans()                                   # files left by a crash or restart
    if s.use_gemini:
        limiter = RateLimiter(s.rpm)
        extractor = GeminiExtractor(s.gemini_api_key, s.gemini_model, limiter)
        chat_model = chat.GeminiChat(s.gemini_api_key, s.gemini_model, limiter)
    else:
        extractor, chat_model = RuleExtractor(), chat.RuleChat()
    return State(s, auth.from_env(), store, extractor, chat_model)


# ---------------------------------------------------------------- helpers

def _json(data, status=200):
    return JSONResponse(data, status_code=status, headers=HEADERS)


def _page(name: str, **fill) -> HTMLResponse:
    html = (WEB / name).read_text(encoding="utf-8")
    for k, v in fill.items():
        html = html.replace("{{" + k + "}}", v)
    return HTMLResponse(html, headers=HEADERS)


def _who(request: Request):
    """(user, workspace) for a logged-in request, else None (also None once the idle sweep removed the workspace)."""
    st: State = request.app.state.ats
    got = st.accounts.read_cookie(request.cookies.get(COOKIE))
    if not got:
        return None
    user, sid = got
    ws = st.store.get(sid)
    if ws is None:
        return None
    return user, ws


def _same_origin(request: Request) -> bool:
    """Blocks requests started by another website. Browsers label every request with Sec-Fetch-Site;
    older ones fall back to the Origin header. The login cookie is also SameSite=Strict."""
    site = request.headers.get("sec-fetch-site")
    if site:
        return site in ("same-origin", "none")
    origin = request.headers.get("origin")
    if not origin or origin == "null":
        return True
    return urlparse(origin).netloc == request.headers.get("host", "")


def _guard(request: Request):
    """Returns (user, ws) or an error response."""
    if not _same_origin(request):
        return _json({"error": "Blocked: request came from another site"}, 403)
    who = _who(request)
    if not who:
        return _json({"error": "Please log in again. Your session may have expired and its data was cleared."}, 401)
    return who


def _is_https(request: Request) -> bool:
    return request.headers.get("x-forwarded-proto", request.url.scheme) == "https"


# ---------------------------------------------------------------- pages and login

_SIGNOUT = ('<form method="post" action="/logout"><button class="ghost">Sign out</button></form>')


async def home(request: Request):
    st: State = request.app.state.ats
    if not st.accounts.open and not _who(request):
        return RedirectResponse("/login", 303)
    return _page("app.html", MAXFILES=str(st.settings.max_files), MAXMB=str(st.settings.max_file_mb),
                 SIGNOUT="" if st.accounts.open else _SIGNOUT)


async def open_session(request: Request):
    """Open mode only: gives this browser its own empty workspace. Called by the page on first use, so
    visitors who never use the app (search bots, link previews) take no workspace."""
    st: State = request.app.state.ats
    if not _same_origin(request):
        return _json({"error": "Blocked: request came from another site"}, 403)
    if _who(request):
        return _json({"ok": True})
    if not st.accounts.open:
        return _json({"error": "Sign in required."}, 401)
    if len(st.store._sessions) >= MAX_SESSIONS:
        st.store.sweep_idle()
        if len(st.store._sessions) >= MAX_SESSIONS:
            return _json({"error": "The server is busy with other users. Try again in a few minutes."}, 503)
    ws = st.store.create()
    resp = _json({"ok": True})
    resp.set_cookie(COOKIE, st.accounts.make_cookie(auth.OPEN_USER, ws.session_id), httponly=True, samesite="strict",
                    secure=_is_https(request), max_age=auth.COOKIE_HOURS * 3600)
    return resp


async def login(request: Request):
    st: State = request.app.state.ats
    if st.accounts.open:
        return RedirectResponse("/", 303)
    if request.method == "GET":
        return _page("login.html", ERROR="")
    if not _same_origin(request):
        return _page("login.html", ERROR="Blocked request.")
    form = await request.form()
    username, password = str(form.get("username", ""))[:60], str(form.get("password", ""))[:200]
    ip = request.headers.get("x-forwarded-for", request.client.host if request.client else "?").split(",")[0].strip()
    key = f"{username.lower()}|{ip}"
    if st.accounts.locked(key):
        return _page("login.html", ERROR="Too many attempts. Wait 10 minutes and try again.")
    user = await run_in_threadpool(st.accounts.check, username, password, key)
    if not user:
        return _page("login.html", ERROR="Wrong username or password.")
    if len(st.store._sessions) >= MAX_SESSIONS:
        st.store.sweep_idle()
        if len(st.store._sessions) >= MAX_SESSIONS:
            return _page("login.html", ERROR="The server is busy with other HR users. Try again in a few minutes.")
    ws = st.store.create()
    resp = RedirectResponse("/", 303, headers=HEADERS)
    resp.set_cookie(COOKIE, st.accounts.make_cookie(user, ws.session_id), httponly=True, samesite="strict",
                    secure=_is_https(request), max_age=auth.COOKIE_HOURS * 3600)
    return resp


async def logout(request: Request):
    got = request.app.state.ats.accounts.read_cookie(request.cookies.get(COOKIE))
    if got and _same_origin(request):
        request.app.state.ats.store.wipe(got[1])
    resp = RedirectResponse("/login", 303, headers=HEADERS)
    resp.delete_cookie(COOKIE)
    return resp


async def static(request: Request):
    name = request.path_params["name"]
    if name not in STATIC:
        return Response(status_code=404)
    return FileResponse(WEB / name, media_type=STATIC[name], headers={"Cache-Control": "no-cache"})


async def health(request: Request):
    return Response("ok", media_type="text/plain")


# ---------------------------------------------------------------- data routes

def _save(ws, st: State, upload) -> str | None:
    """Returns an error message, or None when saved."""
    f = upload.file
    try:
        ws.add_upload(upload.filename or "file", iter(lambda: f.read(65536), b""),
                      max_bytes=st.settings.max_file_mb * 1024 * 1024, max_files=st.settings.max_files)
        return None
    except UploadError as e:
        return str(e)


async def upload_resumes(request: Request):
    g = _guard(request)
    if isinstance(g, Response):
        return g
    _, ws = g
    st: State = request.app.state.ats
    if ws.progress.get("stage") == "running":
        return _json({"error": "Processing is running. Wait until it finishes."}, 409)
    form = await request.form(max_files=60, max_fields=10)
    saved, errors = 0, []
    for up in form.getlist("files"):
        if not hasattr(up, "file"):
            continue
        err = await run_in_threadpool(_save, ws, st, up)
        if err:
            errors.append(err)
        else:
            saved += 1
    return _json({"saved": saved, "errors": errors, "total": len(ws.files)})


async def upload_jd(request: Request):
    """Reads the job description and suggests skills found in it. The HR form stays the source of truth."""
    g = _guard(request)
    if isinstance(g, Response):
        return g
    _, ws = g
    st: State = request.app.state.ats
    form = await request.form(max_files=1, max_fields=5)
    up = form.get("file")
    pasted = str(form.get("text", "")).strip()
    text = pasted
    if up is not None and hasattr(up, "file") and up.filename:
        tmp = ws.dir / "jd.tmp"
        suffix = Path(up.filename).suffix.lower()
        if suffix not in (".pdf", ".docx", ".txt"):
            return _json({"error": "The job description must be PDF, Word (.docx) or text."}, 400)
        tmp = tmp.with_suffix(suffix)
        try:
            with open(tmp, "wb") as out:
                n = 0
                for chunk in iter(lambda: up.file.read(65536), b""):
                    n += len(chunk)
                    if n > 5 * 1024 * 1024:
                        return _json({"error": "Job description is larger than 5 MB."}, 400)
                    out.write(chunk)
            res = await run_in_threadpool(read_resume, tmp)
            text = res.text
            if res.error or not text.strip():
                return _json({"error": "Could not read text from that file. Paste the text instead."}, 400)
        finally:
            tmp.unlink(missing_ok=True)
    if not text:
        return _json({"error": "Upload a file or paste the job description."}, 400)
    ws.jd_text = text[:20000]
    found = [DISPLAY.get(s, s) for s in SKILLS.known_skills() if s in DISPLAY and SKILLS.find_line(text, s)]
    first = next((ln.strip() for ln in text.splitlines() if ln.strip()), "")
    return _json({"suggested_skills": found, "title": first[:80], "chars": len(ws.jd_text),
                  "min_years": jdparse.min_years(text), "education_level": jdparse.education(text)})


async def start(request: Request):
    g = _guard(request)
    if isinstance(g, Response):
        return g
    _, ws = g
    st: State = request.app.state.ats
    if ws.progress.get("stage") == "running":
        return _json({"error": "Already processing."}, 409)
    if not ws.files:
        return _json({"error": "Upload resumes first."}, 400)
    try:
        body = await request.json()
        for key in ("must_have", "nice_to_have"):
            if isinstance(body.get(key), str):
                body[key] = [s.strip() for s in body[key].replace("\n", ",").split(",") if s.strip()]
        job = JobRequirements(**{k: v for k, v in body.items() if k in JobRequirements.model_fields and v not in ("", None)})
    except (ValidationError, ValueError, TypeError, AttributeError) as e:
        msg = "Add at least one must-have skill." if "must_have" in str(e) else "Check the form values."
        return _json({"error": msg}, 422)
    ws.progress = {"stage": "running", "done": 0, "total": len(ws.files)}
    ws.results = []

    def work():
        try:
            pipeline.process_batch(ws, job, st.extractor, batch_size=st.settings.batch_size, workers=st.settings.workers)
        except Exception as e:                              # shown to HR as a plain message
            if not ws.cancelled:
                msg = str(e) if isinstance(e, pipeline.ProcessingError) else f"Processing stopped: {type(e).__name__}"
                ws.progress = {"stage": "error", "done": 0, "total": 0, "message": msg}

    t = threading.Thread(target=work, daemon=True)
    st.jobs[ws.session_id] = t
    t.start()
    return _json({"started": True}, 202)


async def held(request: Request):
    """What the server is holding for this login, so a refreshed page can show the truth."""
    g = _guard(request)
    if isinstance(g, Response):
        return g
    ws = g[1]
    return _json({"files": len(ws.files), "stage": ws.progress.get("stage"), "has_results": bool(ws.results)})


async def progress(request: Request):
    g = _guard(request)
    if isinstance(g, Response):
        return g
    return _json(g[1].progress)


async def results(request: Request):
    g = _guard(request)
    if isinstance(g, Response):
        return g
    ws = g[1]
    return _json({"stage": ws.progress.get("stage"), "job": ws.job.model_dump() if ws.job else None,
                  "results": [r.model_dump() for r in ws.results]})


async def ask(request: Request):
    g = _guard(request)
    if isinstance(g, Response):
        return g
    _, ws = g
    st: State = request.app.state.ats
    try:
        q = str((await request.json()).get("question", ""))
    except Exception:
        return _json({"error": "Bad request"}, 400)
    answer, quick = await run_in_threadpool(chat.ask_ex, ws, q, st.chat_model)
    return _json({"answer": answer, "quick": quick})


def _tmp_file(suffix: str) -> Path:
    fd, p = tempfile.mkstemp(prefix="ats-out-", suffix=suffix)
    import os
    os.close(fd)
    return Path(p)


async def export_pdf(request: Request):
    """Builds the PDF, sends it, then wipes every uploaded file once the download has been sent."""
    g = _guard(request)
    if isinstance(g, Response):
        return g
    _, ws = g
    st: State = request.app.state.ats
    if not any(r.shortlisted for r in ws.results):
        return _json({"error": "Nothing shortlisted yet."}, 400)
    out = _tmp_file(".pdf")
    sid = ws.session_id
    try:
        await run_in_threadpool(export.build_export_pdf, ws, out)
    except Exception:
        out.unlink(missing_ok=True)
        return _json({"error": "Could not build the PDF. Your data is still here; nothing was cleared."}, 500)

    def after():
        out.unlink(missing_ok=True)
        st.store.wipe(sid)

    return FileResponse(out, media_type="application/pdf", filename="shortlisted-candidates.pdf",
                        headers=HEADERS, background=BackgroundTask(after))


async def export_zip(request: Request):
    g = _guard(request)
    if isinstance(g, Response):
        return g
    _, ws = g
    if not any(r.shortlisted for r in ws.results):
        return _json({"error": "Nothing shortlisted yet."}, 400)
    out = _tmp_file(".zip")
    await run_in_threadpool(export.build_zip, ws, out)
    return FileResponse(out, media_type="application/zip", filename="shortlisted-original-resumes.zip",
                        headers=HEADERS, background=BackgroundTask(out.unlink, missing_ok=True))


_VIEW = {".pdf": "application/pdf", ".txt": "text/plain; charset=utf-8"}


async def view_resume(request: Request):
    """Opens one original resume for HR. PDFs and text open in the browser; Word files download.
    Only the logged-in user's own uploads can be reached, by our own id, never by a file path."""
    g = _guard(request)
    if isinstance(g, Response):
        return g
    ws = g[1]
    cid = request.path_params.get("cid", "")
    f = ws.files.get(cid) if re.fullmatch(r"C-\d{3,6}", cid) else None
    if f is None or not f.path.is_file():
        return _json({"error": "That resume is no longer on the server. It may have been cleared."}, 404)
    ext = f.path.suffix.lower()
    headers = {**HEADERS, "Content-Security-Policy": "frame-ancestors 'none'; base-uri 'none'"}
    if ext in _VIEW:
        headers["Content-Disposition"] = f'inline; filename="{cid}{ext}"'
        return FileResponse(f.path, media_type=_VIEW[ext], headers=headers)
    headers["Content-Disposition"] = f'attachment; filename="{cid}{ext}"'
    return FileResponse(f.path, media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                        headers=headers)


async def clear(request: Request):
    g = _guard(request)
    if isinstance(g, Response):
        return g
    ws = g[1]
    st: State = request.app.state.ats
    st.store.wipe(ws.session_id)             # stops any running job, deletes files, forgets everything
    # the workspace is gone; give this login a fresh empty one
    new = st.store.create()
    user = g[0]
    resp = _json({"cleared": True})
    resp.set_cookie(COOKIE, st.accounts.make_cookie(user, new.session_id), httponly=True, samesite="strict",
                    secure=_is_https(request), max_age=auth.COOKIE_HOURS * 3600)
    return resp


# ---------------------------------------------------------------- app

@asynccontextmanager
async def lifespan(app):
    st: State = app.state.ats

    async def sweeper():
        while True:
            await asyncio.sleep(60)
            await run_in_threadpool(st.store.sweep_idle)

    task = asyncio.create_task(sweeper())
    yield
    task.cancel()


def create_app(state: State | None = None) -> Starlette:
    app = Starlette(routes=[
        Route("/", home), Route("/login", login, methods=["GET", "POST"]), Route("/logout", logout, methods=["POST"]), Route("/api/session", open_session, methods=["POST"]),
        Route("/healthz", health), Route("/static/{name}", static),
        Route("/api/resumes", upload_resumes, methods=["POST"]), Route("/api/jd", upload_jd, methods=["POST"]),
        Route("/api/start", start, methods=["POST"]), Route("/api/progress", progress), Route("/api/state", held),
        Route("/api/results", results), Route("/api/resume/{cid}", view_resume), Route("/api/chat", ask, methods=["POST"]),
        Route("/api/export.pdf", export_pdf, methods=["POST"]), Route("/api/export.zip", export_zip, methods=["POST"]),
        Route("/api/clear", clear, methods=["POST"]),
    ], lifespan=lifespan)
    app.state.ats = state or build_state()
    return app


app = create_app()
