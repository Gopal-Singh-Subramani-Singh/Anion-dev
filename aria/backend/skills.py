"""Skill runner.

Skills live in ``skills/{name}/SKILL.md``. Each ``SKILL.md`` is treated as a
specialized system prompt that turns the worker LLM into an expert for that
task. ``run_skill`` reads the skill instructions, prepends them to the user
brief, calls the LLM, and writes the result into a safe scratch directory.

ARIA does NOT execute arbitrary shell commands. Skill output is text/files
saved to ``skills/<name>/_runs/<id>/`` for the user to inspect.
"""
from __future__ import annotations

import datetime as _dt
import json
import logging
import re
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .config import Settings, get_settings
from .llm import OllamaCloudClient, get_llm
from .work_mode import WorkTask

log = logging.getLogger("aria.skills")


@dataclass
class SkillResult:
    ok: bool
    message: str
    skill: str
    run_dir: str | None = None
    output_text: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "message": self.message,
            "skill": self.skill,
            "run_dir": self.run_dir,
            "output_text": self.output_text,
        }


_NAME_RE = re.compile(r"[a-z0-9][a-z0-9-]{0,63}", re.IGNORECASE)


def _skills_root(settings: Settings | None = None) -> Path:
    settings = settings or get_settings()
    # skills/ lives next to backend/, vault/, etc., at the project root.
    return (settings.vault_abs().parent / "skills").resolve()


def list_skills(settings: Settings | None = None) -> list[dict[str, Any]]:
    root = _skills_root(settings)
    if not root.is_dir():
        return []
    out: list[dict[str, Any]] = []
    for child in sorted(root.iterdir()):
        if not child.is_dir() or child.name.startswith("_"):
            continue
        skill_md = child / "SKILL.md"
        if not skill_md.is_file():
            continue
        out.append({
            "name": child.name,
            "path": str(skill_md),
            "size": skill_md.stat().st_size,
        })
    return out


def load_skill(name: str, settings: Settings | None = None) -> str | None:
    if not name or not _NAME_RE.fullmatch(name):
        return None
    skill_md = _skills_root(settings) / name / "SKILL.md"
    if not skill_md.is_file():
        return None
    try:
        return skill_md.read_text(encoding="utf-8")
    except Exception as err:
        log.warning("could not load skill %s: %s", name, err)
        return None


async def run_skill(
    name: str,
    brief: str,
    *,
    task: WorkTask | None = None,
    llm: OllamaCloudClient | None = None,
    settings: Settings | None = None,
    temperature: float = 0.4,
    max_tokens: int = 1500,
) -> SkillResult:
    """Run a skill end-to-end.

    Steps:
    1. Load the skill instructions.
    2. Build a (system, user) message pair.
    3. Call the LLM via :class:`OllamaCloudClient`.
    4. Save the output to ``skills/<name>/_runs/<timestamp>/output.md``.
    """
    settings = settings or get_settings()
    skill_text = load_skill(name, settings)
    if skill_text is None:
        return SkillResult(
            ok=False,
            message=f"Skill \"{name}\" not found.",
            skill=name,
        )

    # Build the run directory.
    runs_dir = _skills_root(settings) / name / "_runs"
    stamp = _dt.datetime.now().strftime("%Y%m%dT%H%M%S")
    run_dir = runs_dir / stamp
    try:
        run_dir.mkdir(parents=True, exist_ok=True)
    except Exception as err:
        return SkillResult(
            ok=False,
            message=f"Could not create run dir: {err.__class__.__name__}",
            skill=name,
        )

    if task is not None:
        task.log_lines.append(f"loaded skill {name}, run dir {run_dir}")

    messages = [
        {"role": "system", "content": skill_text},
        {"role": "user", "content": (brief or "").strip() or "(no brief)"},
    ]

    client = llm or get_llm()
    try:
        text = await client.chat(messages, temperature=temperature, max_tokens=max_tokens)
    except Exception as err:
        log.warning("skill %s LLM call failed: %s", name, err)
        return SkillResult(
            ok=False,
            message=f"Skill \"{name}\" failed at the LLM step: {err.__class__.__name__}.",
            skill=name,
            run_dir=str(run_dir),
        )

    output_md = run_dir / "output.md"
    meta = {
        "skill": name,
        "brief": brief,
        "model": settings.model_name,
        "started_at": stamp,
        "output_chars": len(text),
    }
    try:
        output_md.write_text(text, encoding="utf-8")
        (run_dir / "meta.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    except Exception as err:
        log.warning("could not persist skill output: %s", err)
        # The text is still returned to the caller.

    if task is not None:
        task.log_lines.append(f"skill output saved to {output_md}")

    return SkillResult(
        ok=True,
        message=f"Ran skill \"{name}\" — output saved.",
        skill=name,
        run_dir=str(run_dir),
        output_text=text,
    )


def cleanup_runs(name: str, keep: int = 5,
                 settings: Settings | None = None) -> int:
    """Keep only the most recent ``keep`` runs for a skill. Returns count removed."""
    runs_dir = _skills_root(settings) / name / "_runs"
    if not runs_dir.is_dir():
        return 0
    children = sorted([c for c in runs_dir.iterdir() if c.is_dir()],
                      key=lambda p: p.name, reverse=True)
    to_remove = children[keep:]
    removed = 0
    for child in to_remove:
        try:
            shutil.rmtree(child)
            removed += 1
        except Exception:
            pass
    return removed
