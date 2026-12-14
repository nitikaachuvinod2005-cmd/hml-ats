"""Per-user workspace: uploaded files live in a temporary folder on disk (not in RAM), and
everything is deleted on export, on request, on logout, or after the idle time."""
from __future__ import annotations

import shutil
import tempfile
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable

from .schemas import CandidateExtract, CandidateResult, JobRequirements

ALLOWED = {".pdf": b"%PDF", ".docx": b"PK", ".txt": None}
SWEEP_PREFIX = "ats-"


class UploadError(Exception):
    pass


@dataclass
class StoredFile:
    candidate_id: str
    path: Path
    original_name: str
    size: int


@dataclass
class Workspace:
    session_id: str
    dir: Path
    last_active: float = field(default_factory=time.monotonic)
    files: dict[str, StoredFile] = field(default_factory=dict)
    texts: dict[str, str] = field(default_factory=dict)       # redacted text, a few KB each
    names: dict[str, str] = field(default_factory=dict)       # HR-screen names, never sent out
    emails: dict[str, str] = field(default_factory=dict)      # contact email read from each resume; HR screen only
    extracts: dict[str, CandidateExtract] = field(default_factory=dict)
    job: JobRequirements | None = None
    jd_text: str = ""                                          # job description text (not personal data)
    results: list[CandidateResult] = field(default_factory=list)
    progress: dict = field(default_factory=lambda: {"stage": "idle", "done": 0, "total": 0})
    chat: list[dict] = field(default_factory=list)
    cancelled: bool = False
    _n: int = 0

    def touch(self) -> None:
        self.last_active = time.monotonic()

    def add_upload(self, original_name: str, chunks: Iterable[bytes], *, max_bytes: int, max_files: int) -> str:
        """Write an upload to disk in chunks. The stored name is our own id, never the user's name."""
        if len(self.files) >= max_files:
            raise UploadError(f"Too many files (limit {max_files})")
        ext = Path(original_name).suffix.lower()
        if ext not in ALLOWED:
            raise UploadError(f"{original_name}: only PDF, Word (.docx) and text files are accepted")
        self._n += 1
        cid = f"C-{self._n:03d}"
        path = self.dir / f"{cid}{ext}"
        size, first = 0, b""
        with open(path, "wb") as f:
            for chunk in chunks:
                if not first:
                    first = chunk[:8]
                size += len(chunk)
                if size > max_bytes:
                    f.close()
                    path.unlink(missing_ok=True)
                    raise UploadError(f"{original_name}: larger than {max_bytes // (1024 * 1024)} MB")
                f.write(chunk)
        magic = ALLOWED[ext]
        if size == 0 or (magic and not first.startswith(magic)):
            path.unlink(missing_ok=True)
            raise UploadError(f"{original_name}: the file content does not match its type")
        self.files[cid] = StoredFile(cid, path, original_name, size)
        self.touch()
        return cid

    def wipe(self) -> None:
        """Delete every uploaded file and forget everything held in memory."""
        shutil.rmtree(self.dir, ignore_errors=True)
        self.files.clear()
        self.texts.clear()
        self.names.clear()
        self.emails.clear()
        self.extracts.clear()
        self.results = []
        self.job = None
        self.jd_text = ""
        self.chat = []
        self.progress = {"stage": "idle", "done": 0, "total": 0}
        self.cancelled = True


class SessionStore:
    def __init__(self, root: Path | None = None, idle_seconds: float = 1800):
        self.root = Path(root) if root else Path(tempfile.gettempdir())
        self.root.mkdir(parents=True, exist_ok=True)
        self.idle_seconds = idle_seconds
        self._sessions: dict[str, Workspace] = {}
        self._lock = threading.Lock()

    def create(self) -> Workspace:
        sid = uuid.uuid4().hex
        ws = Workspace(session_id=sid, dir=Path(tempfile.mkdtemp(prefix=SWEEP_PREFIX, dir=self.root)))
        with self._lock:
            self._sessions[sid] = ws
        return ws

    def get(self, sid: str) -> Workspace | None:
        with self._lock:
            ws = self._sessions.get(sid)
        if ws:
            ws.touch()
        return ws

    def wipe(self, sid: str) -> None:
        with self._lock:
            ws = self._sessions.pop(sid, None)
        if ws:
            ws.wipe()

    def sweep_idle(self, now: float | None = None) -> int:
        now = time.monotonic() if now is None else now
        with self._lock:
            stale = [s for s, w in self._sessions.items() if now - w.last_active > self.idle_seconds]
        for sid in stale:
            self.wipe(sid)
        return len(stale)

    def sweep_orphans(self) -> int:
        """At start-up: remove leftover folders from a crashed run."""
        with self._lock:
            live = {w.dir.name for w in self._sessions.values()}
        n = 0
        for p in self.root.glob(SWEEP_PREFIX + "*"):
            if p.is_dir() and p.name not in live:
                shutil.rmtree(p, ignore_errors=True)
                n += 1
        return n
