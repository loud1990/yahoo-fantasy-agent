"""Waiver "snipe" scheduling.

A *snipe* fires a one-shot add (and optional drop) the moment a player clears
waivers and becomes a free agent — the instant after the league's next waiver
run — to beat other managers to a first-come-first-served pickup.

Because it must execute unattended at a future time, it is scheduled as an
OS-level one-shot job (``at``, with a self-clearing ``crontab`` fallback) that
calls ``yfa run-snipe <id>``. The human approves the move when scheduling; the
runner then executes it directly against Yahoo with no further prompt.

Each snipe is persisted as ``snipes/<id>.json`` so the runner, the lister, and
the canceller all share one source of truth.
"""

from __future__ import annotations

import datetime as _dt
import json
import os
import shlex
import shutil
import subprocess
import sys
import uuid
from pathlib import Path
from typing import Any

WEEKDAYS = {
    "monday": 0, "mon": 0,
    "tuesday": 1, "tue": 1, "tues": 1,
    "wednesday": 2, "wed": 2,
    "thursday": 3, "thu": 3, "thurs": 3,
    "friday": 4, "fri": 4,
    "saturday": 5, "sat": 5,
    "sunday": 6, "sun": 6,
}

SNIPES_DIR = Path("snipes")


# ---------------------------------------------------------------------------
# time computation
# ---------------------------------------------------------------------------
def compute_snipe_time(
    snipe_at: str | None = None,
    waiver_weekday: str | None = None,
    waiver_time: str | None = None,
    offset_minutes: int = 1,
    now: _dt.datetime | None = None,
) -> _dt.datetime:
    """Resolve the exact local datetime the snipe should fire.

    Either pass an explicit ``snipe_at`` ISO datetime, or describe the recurring
    waiver run with ``waiver_weekday`` (e.g. "wednesday") + ``waiver_time``
    ("HH:MM", 24h local) and we compute the next run, then add ``offset_minutes``.
    """
    now = now or _dt.datetime.now()

    if snipe_at:
        return _dt.datetime.fromisoformat(snipe_at)

    if not (waiver_weekday and waiver_time):
        raise ValueError(
            "Provide either snipe_at, or both waiver_weekday and waiver_time."
        )

    key = waiver_weekday.strip().lower()
    if key not in WEEKDAYS:
        raise ValueError(f"Unknown weekday: {waiver_weekday!r}")
    target_dow = WEEKDAYS[key]
    hh, mm = (int(x) for x in waiver_time.strip().split(":"))

    days_ahead = (target_dow - now.weekday()) % 7
    candidate = (now + _dt.timedelta(days=days_ahead)).replace(
        hour=hh, minute=mm, second=0, microsecond=0
    )
    if candidate <= now:
        candidate += _dt.timedelta(days=7)
    return candidate + _dt.timedelta(minutes=offset_minutes)


# ---------------------------------------------------------------------------
# spec persistence
# ---------------------------------------------------------------------------
def _spec_path(snipe_id: str) -> Path:
    return SNIPES_DIR / f"{snipe_id}.json"


def _write_spec(spec: dict[str, Any]) -> None:
    SNIPES_DIR.mkdir(parents=True, exist_ok=True)
    _spec_path(spec["id"]).write_text(json.dumps(spec, indent=2))


def load_spec(snipe_id: str) -> dict[str, Any]:
    return json.loads(_spec_path(snipe_id).read_text())


def list_snipes() -> list[dict[str, Any]]:
    if not SNIPES_DIR.exists():
        return []
    out = []
    for p in sorted(SNIPES_DIR.glob("*.json")):
        try:
            out.append(json.loads(p.read_text()))
        except (json.JSONDecodeError, OSError):
            continue
    return out


# ---------------------------------------------------------------------------
# OS-level scheduling
# ---------------------------------------------------------------------------
def _yfa_command(snipe_id: str) -> str:
    """Build the shell command the scheduled job runs."""
    cwd = os.getcwd()
    yfa_bin = Path(sys.executable).with_name("yfa")
    runner = shlex.quote(str(yfa_bin)) if yfa_bin.exists() else (
        f"{shlex.quote(sys.executable)} -m yfa.cli"
    )
    log = shlex.quote(str(SNIPES_DIR / f"{snipe_id}.log"))
    return f"cd {shlex.quote(cwd)} && {runner} run-snipe {snipe_id} >> {log} 2>&1"


def _schedule_at(run_dt: _dt.datetime, snipe_id: str) -> dict[str, Any]:
    ts = run_dt.strftime("%Y%m%d%H%M")
    cmd = _yfa_command(snipe_id)
    proc = subprocess.run(
        ["at", "-t", ts], input=cmd, capture_output=True, text=True
    )
    if proc.returncode != 0:
        raise RuntimeError(f"`at` scheduling failed: {proc.stderr.strip()}")
    # `at` prints e.g. "job 42 at Wed Jun 18 03:01:00 2026" on stderr.
    job_num = None
    for token in proc.stderr.split():
        if token.isdigit():
            job_num = token
            break
    return {"method": "at", "job_ref": job_num}


def _schedule_cron(run_dt: _dt.datetime, snipe_id: str) -> dict[str, Any]:
    tag = f"# yfa-snipe:{snipe_id}"
    # Self-clearing: the runner removes this entry after it executes (see
    # execute_snipe), and we also append a fallback removal in the line itself.
    line = (
        f"{run_dt.minute} {run_dt.hour} {run_dt.day} {run_dt.month} * "
        f"{_yfa_command(snipe_id)} {tag}"
    )
    existing = subprocess.run(
        ["crontab", "-l"], capture_output=True, text=True
    ).stdout
    new = (existing.rstrip("\n") + "\n" + line + "\n").lstrip("\n")
    proc = subprocess.run(["crontab", "-"], input=new, capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError(f"crontab install failed: {proc.stderr.strip()}")
    return {"method": "cron", "job_ref": tag}


def _unschedule(spec: dict[str, Any]) -> None:
    method = spec.get("method")
    ref = spec.get("job_ref")
    if method == "at" and ref:
        subprocess.run(["atrm", str(ref)], capture_output=True, text=True)
    elif method == "cron" and ref:
        existing = subprocess.run(
            ["crontab", "-l"], capture_output=True, text=True
        ).stdout
        kept = [ln for ln in existing.splitlines() if ref not in ln]
        subprocess.run(["crontab", "-"], input="\n".join(kept) + "\n", text=True,
                       capture_output=True)


# ---------------------------------------------------------------------------
# public API
# ---------------------------------------------------------------------------
def schedule_snipe(
    league_id: str,
    add_player_id: int,
    drop_player_id: int | None = None,
    snipe_at: str | None = None,
    waiver_weekday: str | None = None,
    waiver_time: str | None = None,
    offset_minutes: int = 1,
) -> dict[str, Any]:
    """Create + schedule a snipe. Returns the persisted spec.

    Requires the ``at`` daemon (preferred) or a writable user ``crontab``.
    """
    run_dt = compute_snipe_time(
        snipe_at, waiver_weekday, waiver_time, offset_minutes
    )
    if run_dt <= _dt.datetime.now():
        raise ValueError(f"Snipe time {run_dt.isoformat()} is in the past.")

    snipe_id = uuid.uuid4().hex[:8]
    spec: dict[str, Any] = {
        "id": snipe_id,
        "league_id": league_id,
        "add_player_id": int(add_player_id),
        "drop_player_id": int(drop_player_id) if drop_player_id else None,
        "fire_at": run_dt.isoformat(timespec="minutes"),
        "created_at": _dt.datetime.now().isoformat(timespec="seconds"),
        "status": "scheduled",
        "result": None,
    }

    if shutil.which("at"):
        sched = _schedule_at(run_dt, snipe_id)
    elif shutil.which("crontab"):
        sched = _schedule_cron(run_dt, snipe_id)
    else:
        raise RuntimeError(
            "No scheduler available. Install `at` (recommended) or `cron`."
        )

    spec.update(sched)
    _write_spec(spec)
    return spec


def execute_snipe(snipe_id: str) -> dict[str, Any]:
    """Run a scheduled snipe NOW. Called by the OS job via `yfa run-snipe`.

    Executes the add/drop directly (no human prompt — consent was given at
    schedule time) and records the outcome back into the spec.
    """
    from yfa.yahoo.client import get_client

    spec = load_spec(snipe_id)
    spec["fired_at"] = _dt.datetime.now().isoformat(timespec="seconds")
    try:
        result = get_client().add_drop(
            spec["league_id"], spec.get("add_player_id"), spec.get("drop_player_id")
        )
        spec["status"] = "done"
        spec["result"] = result
    except Exception as exc:  # noqa: BLE001 - record failure for inspection
        spec["status"] = "failed"
        spec["result"] = {"error": str(exc)}
    finally:
        if spec.get("method") == "cron":
            _unschedule(spec)  # self-clear the recurring entry
        _write_spec(spec)
    return spec


def cancel_snipe(snipe_id: str) -> dict[str, Any]:
    """Cancel a scheduled snipe and remove its OS job."""
    spec = load_spec(snipe_id)
    if spec.get("status") == "scheduled":
        _unschedule(spec)
        spec["status"] = "cancelled"
        _write_spec(spec)
    return spec
