"""Versioned prompts. Each version is an immutable file; the version id is stored with every
assistant message so behaviour changes can be traced to a prompt change."""

from __future__ import annotations

from datetime import UTC, datetime
from functools import cache
from pathlib import Path

PROMPT_DIR = Path(__file__).parent / "prompts"


@cache
def _load(name: str) -> str:
    path = PROMPT_DIR / f"{name}.md"
    if not path.is_file():
        raise ValueError(f"unknown prompt file: {name}")
    return path.read_text(encoding="utf-8")


def available_versions() -> list[str]:
    return sorted(p.stem.removeprefix("system_") for p in PROMPT_DIR.glob("system_*.md"))


def system_prompt(version: str, *, voice: bool = False, now: datetime | None = None) -> str:
    today = (now or datetime.now(UTC)).date().isoformat()
    text = _load(f"system_{version}").replace("{today}", today)
    if voice:
        text += _load(f"voice_addendum_{version}")
    return text
