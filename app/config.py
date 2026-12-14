"""Settings, read from environment variables so local runs and Render behave the same."""
from __future__ import annotations

import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Settings:
    max_files: int = 300
    max_file_mb: int = 10
    batch_size: int = 5          # resumes per Gemini call
    workers: int = 2             # parallel Gemini calls
    rpm: int = 10                # requests per minute we allow ourselves (check AI Studio for real limit)
    idle_minutes: int = 30       # wipe a session after this much inactivity
    gemini_model: str = "gemini-3.7-flash"
    gemini_api_key: str = ""
    use_gemini: bool = False     # False = offline rule-based extractor (demo / tests)


def load() -> Settings:
    env = os.environ.get
    key = env("GEMINI_API_KEY", "")
    return Settings(
        max_files=int(env("ATS_MAX_FILES", 300)),
        max_file_mb=int(env("ATS_MAX_FILE_MB", 10)),
        batch_size=int(env("ATS_BATCH_SIZE", 5)),
        workers=int(env("ATS_WORKERS", 2)),
        rpm=int(env("ATS_RPM", 10)),
        idle_minutes=int(env("ATS_IDLE_MINUTES", 30)),
        gemini_model=env("GEMINI_MODEL", "gemini-3.7-flash"),
        gemini_api_key=key,
        use_gemini=bool(key) and env("ATS_OFFLINE", "0") != "1",
    )
