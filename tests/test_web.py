"""Web layer tests. No HTTP library is needed: a tiny ASGI client talks to the app directly."""
import asyncio
import json
import sys
import time
import uuid
from pathlib import Path
from urllib.parse import urlencode

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from app import auth, chat, config  # noqa: E402
from app.extractors import RuleExtractor  # noqa: E402
from app.main import COOKIE, State, create_app  # noqa: E402
from app.session import SessionStore  # noqa: E402
import samples  # noqa: E402


class Resp:
    def __init__(self, status, headers, body):
        self.status, self.headers, self.body = status, headers, body

    @property
    def text(self):
        return self.body.decode("utf-8", "replace")

    def json(self):
        return json.loads(self.body)


class Client:
    def __init__(self, app, host="testserver"):
        self.app, self.cookies, self.host = app, {}, host

    def request(self, method, path, body=b"", headers=None):
        h = {"host": self.host, **(headers or {})}
        if self.cookies:
            h["cookie"] = "; ".join(f"{k}={v}" for k, v in self.cookies.items())
        scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": method, "scheme": "http",
                 "path": path, "raw_path": path.encode(), "query_string": b"", "root_path": "", "client": ("1.2.3.4", 1),
                 "server": ("testserver", 80), "headers": [(k.lower().encode(), v.encode()) for k, v in h.items()]}
        out = {"status": 0, "headers": [], "body": b""}
        sent = False

        async def receive():
            nonlocal sent
            if not sent:
                sent = True
                return {"type": "http.request", "body": body, "more_body": False}
            await asyncio.sleep(0.01)
            return {"type": "http.disconnect"}

        async def send(m):
            if m["type"] == "http.response.start":
                out["status"], out["headers"] = m["status"], [(k.decode().lower(), v.decode()) for k, v in m["headers"]]
            elif m["type"] == "http.response.body":
                out["body"] += m.get("body", b"")

        asyncio.run(self.app(scope, receive, send))
        for k, v in out["headers"]:
            if k == "set-cookie":
                name, _, rest = v.partition("=")
                val = rest.split(";")[0]
                if "max-age=0" in v.lower() or val in ("", '""'):
                    self.cookies.pop(name, None)
                else:
                    self.cookies[name] = val
        return Resp(out["status"], dict(out["headers"]), out["body"])

    def get(self, path):
        return self.request("GET", path)

    def post_form(self, path, data):
        return self.request("POST", path, urlencode(data).encode(), {"content-type": "application/x-www-form-urlencoded"})

    def post_json(self, path, data, headers=None):
        return self.request("POST", path, json.dumps(data).encode(), {"content-type": "application/json", **(headers or {})})

    def post_files(self, path, files, fields=None):
        b = uuid.uuid4().hex
        parts = []
        for k, v in (fields or {}).items():
            parts.append(f'--{b}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode())
        for name, (fname, data) in files:
            parts.append(f'--{b}\r\nContent-Disposition: form-data; name="{name}"; filename="{fname}"\r\n'
                         f'Content-Type: application/octet-stream\r\n\r\n'.encode() + data + b"\r\n")
        body = b"".join(parts) + f"--{b}--\r\n".encode()
        return self.request("POST", path, body, {"content-type": f"multipart/form-data; boundary={b}"})


@pytest.fixture
def env(tmp_path):
    acc = auth.Accounts({"hr": auth.hash_password("pw-123")}, secret="s3cret")
    st = State(config.Settings(max_files=20, max_file_mb=1), acc, SessionStore(root=tmp_path / "w"),
               RuleExtractor(), chat.RuleChat())
    return create_app(st), st, tmp_path


def login(app, pw="pw-123", user="hr"):
    c = Client(app)
    r = c.post_form("/login", {"username": user, "password": pw})
    return c, r


def upload_all(c, tmp_path):
    files = [("files", (p.name, p.read_bytes())) for p in samples.make_all(tmp_path / "res")]
    return c.post_files("/api/resumes", files)


def wait_done(c, secs=20):
    end = time.time() + secs
    while time.time() < end:
        p = c.get("/api/progress").json()
        if p["stage"] in ("done", "error"):
            return p
        time.sleep(0.05)
    raise AssertionError("timed out")


FORM = {"title": "Data Analyst", "must_have": "Python, SQL, Excel", "nice_to_have": ["Power BI", "Tableau", "Statistics"],
        "min_years": 3, "education_level": "bachelor", "shortlist_n": 3}


# ------------------------------------------------------------------ login and security

def test_everything_needs_login(env):
    app, *_ = env
    c = Client(app)
    assert c.get("/").status == 303 and c.get("/").headers["location"] == "/login"
    for path in ("/api/progress", "/api/results"):
        assert c.get(path).status == 401
    for path in ("/api/start", "/api/chat", "/api/export.pdf", "/api/clear"):
        assert c.post_json(path, {}).status == 401
    assert c.get("/healthz").text == "ok"


def test_login_ok_wrong_and_lockout(env):
    app, st, _ = env
    c, r = login(app)
    assert r.status == 303 and COOKIE in c.cookies
    page = c.get("/")
    assert page.status == 200 and "Resume Screening" in page.text and "Offline demo" not in page.text
    bad, r = login(app, pw="nope")
    assert "Wrong username or password" in r.text and COOKIE not in bad.cookies
    for _ in range(6):
        r = Client(app).post_form("/login", {"username": "hr", "password": "bad"})
    assert "Too many attempts" in r.text
    assert "Too many attempts" in Client(app).post_form("/login", {"username": "hr", "password": "pw-123"}).text


def test_forged_and_expired_cookies_rejected(env):
    app, st, _ = env
    c, _ = login(app)
    good = c.cookies[COOKIE]
    c2 = Client(app)
    c2.cookies[COOKIE] = good[:-3] + "abc"
    assert c2.get("/api/progress").status == 401
    other = auth.Accounts(st.accounts.users, secret="different")
    c2.cookies[COOKIE] = other.make_cookie("hr", "x")
    assert c2.get("/api/progress").status == 401
    old = st.accounts.make_cookie("hr", "x", now=time.time() - 9 * 3600)
    c2.cookies[COOKIE] = old
    assert c2.get("/api/progress").status == 401


def test_cross_site_post_blocked(env):
    app, *_ = env
    c, _ = login(app)
    r = c.post_json("/api/clear", {}, headers={"origin": "https://evil.example"})
    assert r.status == 403
    r = c.post_json("/api/clear", {}, headers={"origin": "http://testserver"})
    assert r.status == 200
    assert c.post_json("/api/clear", {}, headers={"sec-fetch-site": "cross-site"}).status == 403
    assert c.post_json("/api/clear", {}, headers={"sec-fetch-site": "same-origin"}).status == 200
    assert c.post_json("/api/clear", {}, headers={"origin": "null"}).status == 200      # browsers send this with strict referrer rules
    out = Client(app).post_form("/login", {"username": "hr", "password": "pw-123"})
    assert out.status == 303


def test_security_headers_and_static_whitelist(env):
    app, *_ = env
    c, _ = login(app)
    r = c.get("/")
    assert "default-src 'self'" in r.headers["content-security-policy"] and r.headers["cache-control"] == "no-store"
    assert c.get("/static/app.js").status == 200 and c.get("/static/style.css").status == 200
    assert c.get("/static/main.py").status == 404 and c.get("/static/..%2Fmain.py").status == 404
    assert "innerHTML" not in (ROOT / "app/web/app.js").read_text(encoding="utf-8")      # resume text is never parsed as HTML


# ------------------------------------------------------------------ full flow

def test_full_flow_upload_screen_chat_export_and_wipe(env):
    app, st, tmp_path = env
    c, _ = login(app)
    sid = st.accounts.read_cookie(c.cookies[COOKIE])[1]
    ws = st.store.get(sid)
    folder = ws.dir

    jd = c.post_files("/api/jd", [("file", ("jd.txt", b"Data Analyst\nWe need Python, SQL and Excel. Tableau is a plus."))])
    assert jd.status == 200 and {"Python", "SQL", "Excel"} <= set(jd.json()["suggested_skills"])
    assert "Tableau" in ws.jd_text

    up = upload_all(c, tmp_path)
    assert up.json()["saved"] == 12 and up.json()["errors"] == []
    bad = c.post_files("/api/resumes", [("files", ("virus.exe", b"MZ")), ("files", ("x.pdf", b"not a pdf"))])
    assert len(bad.json()["errors"]) == 2

    assert c.post_json("/api/start", {"title": "x", "must_have": ""}).status == 422
    r = c.post_json("/api/start", FORM)
    assert r.status == 202
    assert wait_done(c)["stage"] == "done"
    res = c.get("/api/results").json()["results"]
    assert {x["display_name"] for x in res if x["shortlisted"]} == samples.STRONG

    a = c.post_json("/api/chat", {"question": "Why was Priya Sharma shortlisted?"}).json()["answer"]
    assert "Priya Sharma" in a and "/100" in a

    z = c.request("POST", "/api/export.zip")
    assert z.status == 200 and z.body[:2] == b"PK" and folder.exists()   # ZIP does not clear anything

    pdf = c.request("POST", "/api/export.pdf")
    assert pdf.status == 200 and pdf.body[:4] == b"%PDF"
    assert not folder.exists()                                           # wiped once the response was sent
    assert st.store.get(sid) is None
    assert c.get("/api/progress").status == 401                          # old session is gone


def test_export_with_no_shortlist_and_busy_rules(env):
    app, st, tmp_path = env
    c, _ = login(app)
    assert c.post_json("/api/export.pdf", {}).status == 400
    assert c.post_json("/api/start", FORM).status == 400                 # nothing uploaded
    ws = st.store.get(st.accounts.read_cookie(c.cookies[COOKIE])[1])
    ws.progress = {"stage": "running", "done": 0, "total": 1}
    assert upload_all(c, tmp_path).status == 409
    assert c.post_json("/api/start", FORM).status == 409


def test_clear_now_gives_fresh_session(env):
    app, st, tmp_path = env
    c, _ = login(app)
    sid = st.accounts.read_cookie(c.cookies[COOKIE])[1]
    ws = st.store.get(sid)
    upload_all(c, tmp_path)
    folder = ws.dir
    assert c.post_json("/api/clear", {}).json()["cleared"]
    assert not folder.exists() and not ws.files
    new_sid = st.accounts.read_cookie(c.cookies[COOKIE])[1]
    assert new_sid != sid and c.get("/api/progress").json()["stage"] == "idle"


def test_logout_wipes_and_server_limits(env):
    app, st, tmp_path = env
    c, _ = login(app)
    sid = st.accounts.read_cookie(c.cookies[COOKIE])[1]
    folder = st.store.get(sid).dir
    upload_all(c, tmp_path)
    c.post_form("/logout", {})
    assert not folder.exists() and COOKIE not in c.cookies
    for _ in range(3):
        login(app)
    assert "busy" in login(app)[1].text                                  # session cap protects memory


def test_upload_limit_enforced(env):
    app, st, _ = env
    c, _ = login(app)
    big = [("files", (f"r{i}.txt", b"Python " * 5)) for i in range(25)]
    r = c.post_files("/api/resumes", big).json()
    assert r["saved"] == 20 and len(r["errors"]) == 5                    # max_files=20 in this fixture
    r = c.post_files("/api/resumes", [("files", ("huge.txt", b"x" * 1_100_000))]).json()
    assert r["saved"] == 0 or "larger than" in " ".join(r["errors"]) or "Too many" in " ".join(r["errors"])


def test_state_endpoint_reports_what_the_server_holds(env):
    app, st, tmp_path = env
    c, _ = login(app)
    assert c.get("/api/state").json() == {"files": 0, "stage": "idle", "has_results": False}
    upload_all(c, tmp_path)
    assert c.get("/api/state").json()["files"] == 12
    c.post_json("/api/clear", {})
    assert c.get("/api/state").json()["files"] == 0
    assert Client(app).get("/api/state").status == 401


def test_resume_viewer_and_extracted_email(env, tmp_path):
    app, st, _ = env
    c, _ = login(app)
    assert c.get("/api/resume/C-001").status == 404                  # nothing uploaded yet
    up = upload_all(c, tmp_path)
    assert up.json()["saved"] == 12
    c.post_json("/api/start", FORM)
    wait_done(c)
    res = c.get("/api/results").json()["results"]
    with_mail = [r for r in res if r.get("email")]
    assert with_mail and all("@" in r["email"] for r in with_mail)
    # the email is kept on the HR screen only: never in the text that goes to the model
    ws = next(iter(st.store._sessions.values()))
    assert all(e not in ws.texts[cid] for cid, e in ws.emails.items() if cid in ws.texts)
    by_ext = {}
    for cid, f in ws.files.items():
        by_ext.setdefault(f.path.suffix, cid)
    pdf = c.get("/api/resume/" + by_ext[".pdf"])
    assert pdf.status == 200 and pdf.headers["content-type"] == "application/pdf" and pdf.body[:4] == b"%PDF"
    assert pdf.headers["content-disposition"].startswith("inline")
    assert pdf.headers.get("x-content-type-options") == "nosniff"
    doc = c.get("/api/resume/" + by_ext[".docx"])
    assert doc.status == 200 and doc.headers["content-disposition"].startswith("attachment")
    txt = c.get("/api/resume/" + by_ext[".txt"])
    assert txt.status == 200 and txt.headers["content-type"].startswith("text/plain")
    assert c.get("/api/resume/..%2f..%2fetc%2fpasswd").status == 404
    assert c.get("/api/resume/C-9999").status == 404
    anon = Client(app)
    assert anon.get("/api/resume/" + res[0]["candidate_id"]).status == 401
    c.post_json("/api/clear", {})
    assert c.get("/api/resume/" + res[0]["candidate_id"]).status == 404   # gone once the data is cleared


@pytest.fixture
def open_env(tmp_path):
    st = State(config.Settings(max_files=20, max_file_mb=1), auth.Accounts({}, secret="s3cret"),
               SessionStore(root=tmp_path / "w"), RuleExtractor(), chat.RuleChat())
    return create_app(st), st, tmp_path


def test_no_accounts_means_no_login_page_and_private_workspaces(open_env):
    app, st, tmp_path = open_env
    a = Client(app)
    page = a.get("/")
    assert page.status == 200 and "Resume Screening" in page.text and "Sign out" not in page.text
    assert a.get("/login").status == 303 and a.get("/login").headers["location"] == "/"
    assert len(st.store._sessions) == 0                         # merely opening the page takes no workspace
    assert a.get("/api/results").status == 401                  # no workspace yet
    assert a.post_json("/api/session", {}).status == 200 and COOKIE in a.cookies
    assert upload_all(a, tmp_path).json()["saved"] == 12
    b = Client(app)                                             # another browser never sees A's files
    assert b.post_json("/api/session", {}).status == 200
    assert b.get("/api/resume/C-001").status == 404 and a.get("/api/resume/C-001").status == 200
    assert a.post_json("/api/session", {}).status == 200 and len(st.store._sessions) == 2


def test_open_mode_session_limit_and_foreign_site_blocked(open_env):
    app, st, _ = open_env
    for _ in range(3):
        assert Client(app).post_json("/api/session", {}).status == 200
    assert Client(app).post_json("/api/session", {}).status == 503
    evil = Client(app).request("POST", "/api/session", b"{}", {"sec-fetch-site": "cross-site", "content-type": "application/json"})
    assert evil.status == 403


def test_sign_in_still_works_when_accounts_are_set(env):
    app, st, _ = env
    anon = Client(app)
    assert anon.get("/").status == 303 and anon.post_json("/api/session", {}).status == 401
    c, _ = login(app)
    assert c.get("/").status == 200 and "Sign out" in c.get("/").text and c.post_json("/api/session", {}).status == 200
