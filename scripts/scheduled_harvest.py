"""100% resumable THPT Drive harvest orchestrator, health auditor & Telegram reporter.

Usage:
    .venv\\Scripts\\python.exe scripts\\scheduled_harvest.py                      # dry-run + 100% completeness audit
    .venv\\Scripts\\python.exe scripts\\scheduled_harvest.py --apply --notify-telegram
    .venv\\Scripts\\python.exe scripts\\scheduled_harvest.py --test-telegram
    .venv\\Scripts\\python.exe scripts\\scheduled_harvest.py --install-schedule   # Windows Task Scheduler 15:15 & 01:30
"""

from __future__ import annotations

import argparse
import asyncio
import html
import json
import os
import socket
import subprocess
import sys
import time
import uuid
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))


def _patch_windows_localhost() -> None:
    """Force IPv4 loopback for 'localhost' on Windows so Postgres/Redis/Kafka don't hang on ::1."""
    orig = socket.getaddrinfo
    socket.getaddrinfo = lambda h, p, f=0, t=0, pr=0, fl=0: orig(
        "127.0.0.1" if h == "localhost" else h,
        p,
        socket.AF_INET if h == "localhost" else f,
        t,
        pr,
        fl,
    )


def _apply_safe_env_defaults() -> None:
    """Keep scheduled runs balanced across 13+ keys without exceeding RPM/Windows runtime."""
    os.environ.setdefault("AI_MAX_INFLIGHT_REQUESTS", "12")
    os.environ.setdefault("AI_SOLVE_CONCURRENCY", "8")
    os.environ.setdefault("AI_READ_CONCURRENCY", "4")
    os.environ.setdefault("KAFKA_BOOTSTRAP_SERVERS", "127.0.0.1:9092")
    os.environ.setdefault("GATEKEEPER_ACTOR_ID", "01a1df80-8cec-70cb-9590-b7b1ad435674")


DEFAULT_TENANT_ID = uuid.UUID("01a1df80-8c05-71b6-9f25-623e0d1a0148")
DEFAULT_OPERATOR_ID = uuid.UUID("01a1df80-8cec-70cb-9590-b7b1ad435674")
DEFAULT_STATE_FILE = _REPO_ROOT / "data" / "drive_harvest_state.json"
DEFAULT_LOG_FILE = _REPO_ROOT / "logs" / "scheduled_harvest.log"
DEFAULT_SCHEDULE_TIMES = ("15:15", "01:30")
_ICT = timedelta(hours=7)
_NO_WINDOW_FLAGS = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0


def _now_ict_str() -> str:
    return (datetime.now(UTC) + _ICT).strftime("%Y-%m-%d %H:%M ICT")


def _append_log(log_path: Path, message: str) -> None:
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with log_path.open("a", encoding="utf-8") as fh:
        fh.write(message.rstrip("\n") + "\n")
        fh.flush()


_STDIO_REDIRECTED_TO_LOG = False


def _ensure_stdio_for_pythonw(log_path: Path) -> None:
    """When invoked under `pythonw.exe`, `sys.stdout`/`sys.stderr` can be None; bind them to the log file."""
    global _STDIO_REDIRECTED_TO_LOG
    if sys.stdout is not None and sys.stderr is not None:
        return
    log_path.parent.mkdir(parents=True, exist_ok=True)
    stream = log_path.open("a", encoding="utf-8", buffering=1)
    if sys.stdout is None:
        sys.stdout = stream
    if sys.stderr is None:
        sys.stderr = stream
    _STDIO_REDIRECTED_TO_LOG = True


def hidden_python_executable(current_exe: str | None = None) -> str:
    """Prefer sibling `pythonw.exe` on Windows so scheduled runs never pop up an interruptible console."""
    exe_path = Path(current_exe or sys.executable).resolve()
    if sys.platform == "win32" and exe_path.name.lower() == "python.exe":
        pyw = exe_path.with_name("pythonw.exe")
        if pyw.exists():
            return str(pyw)
    return str(exe_path)


def load_harvest_state(path: Path) -> dict[str, Any]:
    """Read persisted subject rotation & run cursor JSON (safe fallback on missing/corrupt file)."""
    try:
        if path.exists():
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
    except Exception:
        pass
    return {"next_subject": None, "runs": [], "subjects": {}}


def save_harvest_state(path: Path, state: dict[str, Any]) -> None:
    """Persist updated harvest rotation state atomically enough for local cron."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")


def ordered_subjects(all_subjects: Sequence[str], start_at: str | None) -> list[str]:
    """Rotate `all_subjects` so the next scheduled run resumes from `start_at`."""
    seq = list(all_subjects)
    if not seq or not start_at or start_at not in seq:
        return seq
    idx = seq.index(start_at)
    return seq[idx:] + seq[:idx]


def choose_next_subject(
    all_subjects: Sequence[str], run_order: Sequence[str], subject_stats: dict[str, Any]
) -> str | None:
    """Pick which subject the next run should start on (interrupted subject first, else next cyclic)."""
    if not all_subjects:
        return None
    for subj in run_order:
        info = subject_stats.get(subj, {})
        if info.get("stopped_reason") in {"QUOTA_EXHAUSTED", "MAX_NEW_UNITS", "TIME_BUDGET"}:
            return subj
    last_subj = run_order[-1] if run_order else all_subjects[-1]
    if last_subj in all_subjects:
        nxt = (list(all_subjects).index(last_subj) + 1) % len(all_subjects)
        return all_subjects[nxt]
    return all_subjects[0]


async def _snapshot_db_counts(tenant_id: uuid.UUID) -> dict[str, Any]:
    """Collect current question, content_item, outbox, and Drive completion counts from PostgreSQL."""
    from sqlalchemy import text

    from app.platform.tenancy import DbRole, tenant_transaction

    async with tenant_transaction(tenant_id, role=DbRole.APP_RW) as session:
        q_row = (
            await session.execute(
                text(
                    "SELECT "
                    "  COUNT(*) FILTER (WHERE publication_status = 'PUBLISHED') AS q_published, "
                    "  COUNT(*) FILTER (WHERE publication_status = 'PUBLISHED' "
                    "    AND verification_status = 'VERIFIED') AS q_verified, "
                    "  COUNT(*) FILTER (WHERE publication_status = 'DRAFT') AS q_draft, "
                    "  COUNT(*) FILTER (WHERE publication_status = 'ARCHIVED') AS q_archived, "
                    "  COUNT(*) AS q_total "
                    "FROM questions WHERE tenant_id = :t"
                ),
                {"t": tenant_id},
            )
        ).mappings().one()
        c_row = (
            await session.execute(
                text(
                    "SELECT "
                    "  COUNT(*) FILTER (WHERE publication_status = 'PUBLISHED') AS c_published, "
                    "  COUNT(*) FILTER (WHERE publication_status = 'DRAFT') AS c_draft, "
                    "  COUNT(*) AS c_total "
                    "FROM content_items WHERE tenant_id = :t"
                ),
                {"t": tenant_id},
            )
        ).mappings().one()
        outbox_pending = (
            await session.execute(
                text("SELECT COUNT(*) FROM outbox_events WHERE tenant_id = :t AND status = 'PENDING'"),
                {"t": tenant_id},
            )
        ).scalar_one()

        sd_rows = (
            await session.execute(
                text(
                    "SELECT external_id, title, "
                    "  (inferred_metadata_json->>'thpt_complete') AS thpt_complete, "
                    "  (inferred_metadata_json->>'expected_questions') AS expected_q, "
                    "  (inferred_metadata_json->>'stored_questions') AS stored_q, "
                    "  (inferred_metadata_json->>'unresolved_questions') AS unresolved_q "
                    "FROM source_documents "
                    "WHERE tenant_id = :t AND external_id LIKE 'gdrive:%'"
                ),
                {"t": tenant_id},
            )
        ).all()

    complete_ids: set[str] = set()
    incomplete_docs: list[dict[str, Any]] = []
    for ext_id, title, flag, exp_q, sto_q, unres_q in sd_rows:
        fid = str(ext_id).removeprefix("gdrive:")
        if flag == "true":
            complete_ids.add(fid)
        else:
            incomplete_docs.append(
                {
                    "drive_file_id": fid,
                    "title": title,
                    "flagged_complete": flag,
                    "expected_questions": int(exp_q) if str(exp_q or "").isdigit() else None,
                    "stored_questions": int(sto_q) if str(sto_q or "").isdigit() else None,
                    "unresolved_questions": int(unres_q) if str(unres_q or "").isdigit() else None,
                }
            )

    return {
        "questions": {k: int(v or 0) for k, v in q_row.items()},
        "content_items": {k: int(v or 0) for k, v in c_row.items()},
        "outbox_pending": int(outbox_pending or 0),
        "drive_complete_count": len(complete_ids),
        "drive_incomplete_count": len(incomplete_docs),
        "drive_complete_ids": sorted(complete_ids),
        "drive_incomplete_sample": incomplete_docs[:15],
    }


def _check_background_daemons() -> dict[str, bool]:
    """Check whether app.worker, question_repairer, and question_gatekeeper Python processes are active."""
    targets = {
        "worker": "app.worker",
        "repairer": "app.question_repairer",
        "gatekeeper": "app.question_gatekeeper",
    }
    if sys.platform != "win32":
        return dict.fromkeys(targets, False)
    try:
        proc = subprocess.run(
            [
                "powershell",
                "-NoProfile",
                "-Command",
                "Get-CimInstance Win32_Process -Filter \"Name='python.exe'\" "
                "| Select-Object -ExpandProperty CommandLine",
            ],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
            creationflags=_NO_WINDOW_FLAGS,
        )
        cmdlines = proc.stdout or ""
    except Exception:
        return dict.fromkeys(targets, False)
    return {k: (needle in cmdlines) for k, needle in targets.items()}


def _top_reasons(counts: dict[str, int], top: int = 3) -> str:
    """`TOO_SHORT=12, BROKEN_KATEX=4` for the most frequent reason codes of the content gate."""
    ranked = sorted(counts.items(), key=lambda kv: (-int(kv[1]), kv[0]))[:top]
    return ", ".join(f"{code}={n}" for code, n in ranked)


def format_telegram_report(summary: dict[str, Any]) -> str:
    """Render a compact, readable Telegram HTML summary of the harvest run & 100% Drive progress."""
    mode = str(summary.get("mode", "dry-run")).upper()
    elapsed = summary.get("duration_seconds", 0)
    ts_ict = summary.get("finished_at_ict") or (datetime.now(UTC) + _ICT).strftime("%Y-%m-%d %H:%M ICT")
    stop_all = summary.get("stopped_reason") or "COMPLETE"

    q_before = summary.get("before", {}).get("questions", {})
    q_after = summary.get("after", {}).get("questions", {})
    c_before = summary.get("before", {}).get("content_items", {})
    c_after = summary.get("after", {}).get("content_items", {})

    q_pub_d = int(q_after.get("q_published", 0)) - int(q_before.get("q_published", 0))
    q_ver_d = int(q_after.get("q_verified", 0)) - int(q_before.get("q_verified", 0))
    q_draft_d = int(q_after.get("q_draft", 0)) - int(q_before.get("q_draft", 0))
    c_tot_d = int(c_after.get("c_total", 0)) - int(c_before.get("c_total", 0))

    lines = [
        f"<b>H2Edu THPT Drive Harvest [{html.escape(mode)}]</b>",
        f"<i>{html.escape(str(ts_ict))} • {elapsed:.1f}s • Trạng thái: {html.escape(str(stop_all))}</i>",
        "",
        "<b>1. Ngân hàng Câu hỏi &amp; Học liệu</b>",
        (
            f"• Câu PUBLISHED: <b>{q_after.get('q_published', 0)}</b> ({q_pub_d:+d}) "
            f"| VERIFIED: <b>{q_after.get('q_verified', 0)}</b> ({q_ver_d:+d})"
        ),
        f"• Câu DRAFT: <b>{q_after.get('q_draft', 0)}</b> ({q_draft_d:+d}) | ARCHIVED: {q_after.get('q_archived', 0)}",
        (
            f"• Học liệu: <b>{c_after.get('c_total', 0)}</b> ({c_tot_d:+d}) "
            f"[Published: {c_after.get('c_published', 0)}, Draft: {c_after.get('c_draft', 0)}]"
        ),
        f"• Outbox pending: {summary.get('after', {}).get('outbox_pending', 0)}",
        "",
        "<b>2. Tiến độ cào 100% theo môn (depth=6)</b>",
    ]

    total_planned = 0
    total_complete = 0
    for subj, s in summary.get("subjects", {}).items():
        planned = int(s.get("planned_units", 0))
        comp = int(s.get("complete_after_run", s.get("already_complete_in_db", 0)))
        total_planned += planned
        total_complete += comp
        pct = (100.0 * comp / planned) if planned else 100.0
        icon = "✅" if planned and comp >= planned else "🔄"
        stop_tag = f" [{s['stopped_reason']}]" if s.get("stopped_reason") else ""
        lines.append(
            f"{icon} <b>{html.escape(subj)}</b>: {comp}/{planned} file ({pct:.0f}%) "
            f"| +{s.get('created_questions', 0)} câu, +{s.get('content_items', 0)} bài, "
            f"thiếu={s.get('partial_or_failed_units', 0)}{html.escape(stop_tag)}"
        )

    overall_pct = (100.0 * total_complete / total_planned) if total_planned else 100.0
    lines.append(f"• Tổng phủ Drive THPT: <b>{total_complete}/{total_planned}</b> ({overall_pct:.1f}%)")

    post = summary.get("post_steps", {})
    daemons = summary.get("daemons", {})
    daemon_str = ", ".join(f"{k}={'ON' if v else 'OFF'}" for k, v in daemons.items())
    if post or daemons:
        lines.extend(
            [
                "",
                "<b>3. Hậu xử lý &amp; Daemon</b>",
                (
                    f"• Flow 2 DB drain: {post.get('flow2_processed', 0)} "
                    f"| Dạng backfill: {post.get('backfill_edited', 0)} "
                    f"| Synthesize: {post.get('synth_updated', 0)}"
                ),
                (
                    f"• Content Gate: tự xuất bản <b>{post.get('content_auto_published', 0)}</b> bài "
                    f"| giữ DRAFT: {post.get('content_gate_blocked', 0)} "
                    f"| lỗi: {post.get('content_gate_errors', 0)}"
                    + (f" [{html.escape(_top_reasons(post.get('content_gate_reasons') or {}))}]"
                       if post.get("content_gate_reasons") else "")
                ),
                (
                    f"• Promote system-public: <b>{post.get('promoted_content', 0)}</b> bài "
                    f"| gỡ: {post.get('promote_archived', 0)} | chặn: {post.get('promote_blocked', 0)} "
                    f"| lỗi: {post.get('promote_errors', 0)}"
                ),
                (
                    f"• Tìm kiếm công khai: {post.get('search_indexed_public', 0)} mục "
                    f"| gỡ khỏi chỉ mục: {post.get('search_removed', 0)}"
                ),
                f"• Next resume: <code>{html.escape(str(summary.get('next_subject') or 'MATH_10'))}</code>",
                f"• Daemons: <code>{html.escape(daemon_str)}</code>",
            ]
        )

    errs = summary.get("errors") or []
    if errs:
        lines.append("")
        lines.append("<b>⚠ Cảnh báo:</b>")
        for err in errs[:6]:
            lines.append(f"• <code>{html.escape(str(err)[:180])}</code>")

    return "\n".join(lines)


def install_windows_schedule(times: Sequence[str] = DEFAULT_SCHEDULE_TIMES) -> list[dict[str, Any]]:
    """Register daily Windows Task Scheduler tasks for unattended 100% Drive harvesting."""
    if sys.platform != "win32":
        raise RuntimeError("--install-schedule only supports Windows Task Scheduler")
    py_exe = hidden_python_executable()
    script_path = str(Path(__file__).resolve())
    workdir = str(_REPO_ROOT)
    log_dir = _REPO_ROOT / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    results: list[dict[str, Any]] = []
    for hhmm in times:
        task_name = f"H2Edu-DriveHarvest-{hhmm.replace(':', '')}"
        arg_str = f'"{script_path}" --apply --notify-telegram'
        ps_cmd = (
            f"$act = New-ScheduledTaskAction -Execute '{py_exe}' "
            f"-Argument '{arg_str}' -WorkingDirectory '{workdir}'; "
            f"$trig = New-ScheduledTaskTrigger -Daily -At '{hhmm}'; "
            "$set = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries "
            "-DontStopIfGoingOnBatteries -StartWhenAvailable "
            "-ExecutionTimeLimit (New-TimeSpan -Hours 4) -MultipleInstances IgnoreNew; "
            f"Register-ScheduledTask -TaskName '{task_name}' -Action $act "
            "-Trigger $trig -Settings $set "
            "-Description 'H2Edu 100% THPT Drive Harvest + Telegram Report' -Force | Out-Null"
        )
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-Command", ps_cmd],
            capture_output=True,
            text=True,
            check=False,
            creationflags=_NO_WINDOW_FLAGS,
        )
        results.append(
            {
                "task_name": task_name,
                "time": hhmm,
                "working_directory": workdir,
                "command": f'"{py_exe}" {arg_str}',
                "returncode": proc.returncode,
                "stdout": (proc.stdout or "").strip(),
                "stderr": (proc.stderr or "").strip(),
            }
        )
    return results


async def _wait_for_db(timeout_seconds: float = 120.0) -> None:
    """Wait briefly when scheduled right at login/wake while Docker PostgreSQL finishes booting."""
    from sqlalchemy import text

    from app.db import SessionLocal

    deadline = time.monotonic() + max(0.0, timeout_seconds)
    while True:
        try:
            async with SessionLocal() as session:
                await session.execute(text("SELECT 1"))
            return
        except Exception:
            if time.monotonic() >= deadline:
                raise
            await asyncio.sleep(5.0)


async def run_harvest(args: argparse.Namespace) -> dict[str, Any]:
    """Execute one scheduled/manual Drive harvest + completeness audit + Telegram notification."""
    from app.config import get_settings
    from app.infrastructure.ai_solver import AiSolver
    from app.modules.drive_sync.public import (
        ALL_DRIVE_ROOTS,
        THPT_EXAM_ROOTS,
        THPT_PRIORITY_ROOTS,
        THPT_TOPIC_ROOTS,
        backfill_content_by_dang,
        ingest_thpt_subject,
    )
    from app.modules.quality.public import run_content_gate_batch, run_flow2_batch_from_db
    from app.modules.questions.public import default_numeric_checker
    from app.ops.telegram_notify import send_telegram_message
    from scripts.synthesize_skill_guides import synthesize

    cfg = get_settings()
    if args.test_telegram:
        now_ict = _now_ict_str()
        ok = await send_telegram_message(
            (
                f"<b>H2Edu Telegram Check OK</b>\n"
                f"Thời gian: <code>{now_ict}</code>\n"
                "Kết nối báo cáo cào Drive đã sẵn sàng."
            ),
            bot_token=cfg.telegram_bot_token,
            chat_id=cfg.telegram_chat_id,
            parse_mode="HTML",
        )
        return {"test_telegram": True, "telegram_sent": ok}

    t0 = time.monotonic()
    tenant_id = args.tenant_id
    operator_id = args.operator_user_id
    groups = {"ALL_EXAMS": list(THPT_EXAM_ROOTS), "ALL_TOPICS": [*THPT_PRIORITY_ROOTS, *THPT_TOPIC_ROOTS]}
    asked = [s.strip().upper() for s in args.subjects.split(",") if s.strip()]
    req_subjects = [k for s in asked for k in groups.get(s, [s])]  # ALL_EXAMS / ALL_TOPICS expand to their roots
    bad = [s for s in req_subjects if s not in ALL_DRIVE_ROOTS]
    if bad or not req_subjects:
        raise ValueError(f"Invalid --subjects {bad or args.subjects!r}; valid: {tuple(ALL_DRIVE_ROOTS)}")

    state = load_harvest_state(args.state_file)
    run_order = ordered_subjects(req_subjects, state.get("next_subject"))
    _append_log(
        DEFAULT_LOG_FILE,
        f"\n=== START {_now_ict_str()} mode={'apply' if args.apply else 'dry-run'} order={run_order} ===",
    )
    await _wait_for_db(timeout_seconds=120.0)

    before = await _snapshot_db_counts(tenant_id)
    complete_before = set(before.pop("drive_complete_ids"))

    solver = AiSolver(numeric_checker=default_numeric_checker())
    errors: list[str] = []
    subj_results: dict[str, Any] = {}
    stopped_overall: str | None = None
    max_new = None if args.max_new_units == 0 else args.max_new_units
    budget_seconds = max(0.0, float(getattr(args, "max_runtime_minutes", 0) or 0) * 60.0)
    deadline_monotonic = (t0 + budget_seconds) if (args.apply and budget_seconds > 0) else None

    for idx, subj in enumerate(run_order):
        if args.apply and stopped_overall in ("QUOTA_EXHAUSTED", "TIME_BUDGET"):
            break
        if deadline_monotonic is not None and time.monotonic() >= deadline_monotonic:
            stopped_overall = "TIME_BUDGET"
            _append_log(DEFAULT_LOG_FILE, f"[{_now_ict_str()}] [TIME_BUDGET] stopping cleanly before {subj}")
            break
        try:
            rep = await ingest_thpt_subject(
                subject_key=subj,
                tenant_id=tenant_id,
                created_by=operator_id,
                solver=solver,
                max_units=args.max_units,
                max_new_units=max_new if args.apply else None,
                max_depth=args.max_depth,
                dry_run=not args.apply,
                stop_on_quota_exhaustion=True,
                deadline_monotonic=deadline_monotonic,
                school_only=args.school_only,
            )
            planned_ids = {o.drive_file_id for o in rep.outcomes}
            already_complete = len(planned_ids & complete_before) if not args.apply else rep.skipped_already_ingested
            newly_complete = sum(
                1 for o in rep.outcomes if o.status == "INGESTED" and o.unresolved_questions == 0
            )
            subj_results[subj] = {
                "listed_files": rep.listed_files,
                "planned_units": rep.planned_units,
                "skipped_duplicates_or_assets": rep.skipped_duplicates_or_assets,
                "already_complete_in_db": already_complete,
                "complete_after_run": already_complete + newly_complete,
                "skipped_already_ingested": rep.skipped_already_ingested,
                "partial_or_failed_units": rep.partial_or_failed_units,
                "created_questions": rep.created_questions_total,
                "content_items": rep.content_items_total,
                "stopped_reason": rep.stopped_reason,
                "remaining_incomplete": (
                    max(0, rep.planned_units - already_complete)
                    if not args.apply
                    else max(0, rep.planned_units - (already_complete + newly_complete))
                ),
            }
            msg_line = (
                f"[{_now_ict_str()}] [{subj}] listed={rep.listed_files} planned={rep.planned_units} "
                f"complete={subj_results[subj]['complete_after_run']} (+{rep.created_questions_total}q "
                f"stop={rep.stopped_reason or 'OK'})"
            )
            _append_log(DEFAULT_LOG_FILE, msg_line)
            if not _STDIO_REDIRECTED_TO_LOG:
                print(msg_line, file=sys.stderr, flush=True)
            if args.apply:
                state["next_subject"] = choose_next_subject(req_subjects, run_order[: idx + 1], subj_results)
                state.setdefault("subjects", {})[subj] = subj_results[subj]
                save_harvest_state(args.state_file, state)
            if rep.stopped_reason in ("QUOTA_EXHAUSTED", "TIME_BUDGET"):
                stopped_overall = rep.stopped_reason
                break
        except Exception as exc:
            err_msg = f"{subj}: {type(exc).__name__}: {str(exc)[:180]}"
            errors.append(err_msg)
            subj_results[subj] = {"error": err_msg, "stopped_reason": "ERROR"}
            _append_log(DEFAULT_LOG_FILE, f"[{_now_ict_str()}] [ERROR] {err_msg}")
        if args.apply and idx + 1 < len(run_order) and args.cooldown_seconds > 0:
            await asyncio.sleep(args.cooldown_seconds)

    post_steps: dict[str, Any] = {}
    if args.apply:
        if not args.skip_flow2 and stopped_overall not in ("QUOTA_EXHAUSTED", "TIME_BUDGET"):
            try:
                f2 = await run_flow2_batch_from_db(tenant_id=tenant_id, limit=args.flow2_limit, solver=solver)
                post_steps["flow2_processed"] = len(f2)
                post_steps["flow2_repaired"] = sum(1 for o in f2 if o.repaired)
            except Exception as exc:
                errors.append(f"flow2: {type(exc).__name__}: {str(exc)[:160]}")

        if not args.skip_content:
            try:
                bf = await backfill_content_by_dang(
                    tenant_id, created_by=operator_id, dry_run=False, reextract=False, use_ai=False
                )
                post_steps["backfill_edited"] = bf.edited_in_place + bf.forked
            except Exception as exc:
                errors.append(f"backfill: {type(exc).__name__}: {str(exc)[:160]}")

            if args.synthesize_limit > 0 and stopped_overall not in ("QUOTA_EXHAUSTED", "TIME_BUDGET"):
                try:
                    sy = await synthesize(
                        tenant_id,
                        operator_user_id=operator_id,
                        mode="all",
                        limit=args.synthesize_limit,
                        concurrency=2,
                        apply=True,
                    )
                    post_steps["synth_updated"] = sy.fill_created + sy.rewrite_updated + sy.rewrite_forked
                except Exception as exc:
                    errors.append(f"synthesize: {type(exc).__name__}: {str(exc)[:160]}")

            if args.content_gate_limit > 0:
                try:  # after backfill + synthesize, so the freshly rewritten lessons are checked in the same run
                    cg = await run_content_gate_batch(
                        tenant_id, actor_id=operator_id, limit=args.content_gate_limit, dry_run=False
                    )
                    post_steps["content_gate_evaluated"] = len(cg.outcomes)
                    post_steps["content_auto_published"] = cg.published
                    post_steps["content_gate_blocked"] = cg.blocked
                    post_steps["content_gate_errors"] = cg.errors
                    post_steps["content_gate_reasons"] = cg.reason_counts()
                except Exception as exc:
                    errors.append(f"content_gate: {type(exc).__name__}: {str(exc)[:160]}")

        if not args.skip_promote:
            try:  # last: what the gate has just published reaches system-public in the same run (lessons only)
                from app.public_promotion import run_public_promotion

                pr = await run_public_promotion(
                    tenant_id, actor_id=operator_id, dry_run=False, entities=("content",)
                )
                post_steps["promoted_content"] = pr.promoted_content
                post_steps["promote_archived"] = pr.content.archived
                post_steps["promote_blocked"] = pr.content.actions["BLOCKED"]
                post_steps["promote_errors"] = pr.content.actions["ERROR"]
            except Exception as exc:
                errors.append(f"promote_public: {type(exc).__name__}: {str(exc)[:160]}")

            try:  # the visitor's search follows what is public now (promotions, archives, takedowns)
                from app.modules.search.public import reindex_tenant
                from app.platform.models import SYSTEM_PUBLIC_TENANT_ID
                from app.platform.tenancy import DbRole, tenant_transaction

                async with tenant_transaction(SYSTEM_PUBLIC_TENANT_ID, role=DbRole.APP_RW) as session:
                    rx = await reindex_tenant(session, tenant_id=SYSTEM_PUBLIC_TENANT_ID)
                post_steps["search_indexed_public"] = rx.indexed_public
                post_steps["search_removed"] = rx.removed
            except Exception as exc:
                errors.append(f"reindex_search: {type(exc).__name__}: {str(exc)[:160]}")

    after = await _snapshot_db_counts(tenant_id)
    after_complete_ids = set(after.pop("drive_complete_ids"))
    for _subj, s_data in subj_results.items():
        if "planned_units" in s_data and args.apply:
            s_data["db_total_complete_ids"] = len(after_complete_ids)

    next_subj = choose_next_subject(req_subjects, run_order, subj_results) if args.apply else state.get("next_subject")
    finished_ict = (datetime.now(UTC) + _ICT).strftime("%Y-%m-%d %H:%M ICT")
    summary: dict[str, Any] = {
        "mode": "apply" if args.apply else "dry-run",
        "tenant_id": str(tenant_id),
        "finished_at_ict": finished_ict,
        "duration_seconds": round(time.monotonic() - t0, 2),
        "stopped_reason": stopped_overall or ("COMPLETE" if not errors else "PARTIAL_WITH_ERRORS"),
        "subject_order": run_order,
        "next_subject": next_subj,
        "before": before,
        "after": after,
        "subjects": subj_results,
        "post_steps": post_steps,
        "daemons": _check_background_daemons(),
        "errors": errors,
    }

    if args.apply:
        runs = list(state.get("runs") or [])
        runs.append(
            {
                "finished_at_ict": finished_ict,
                "stopped_reason": summary["stopped_reason"],
                "q_published": after["questions"]["q_published"],
                "q_draft": after["questions"]["q_draft"],
                "c_total": after["content_items"]["c_total"],
            }
        )
        state["next_subject"] = next_subj
        state["runs"] = runs[-30:]
        state.setdefault("subjects", {}).update(subj_results)
        save_harvest_state(args.state_file, state)

    if args.notify_telegram:
        msg = format_telegram_report(summary)
        summary["telegram_sent"] = await send_telegram_message(
            msg,
            bot_token=cfg.telegram_bot_token,
            chat_id=cfg.telegram_chat_id,
            parse_mode="HTML",
        )

    return summary


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="100% resumable THPT Drive harvest + Telegram reporter")
    p.add_argument("--tenant-id", type=uuid.UUID, default=DEFAULT_TENANT_ID)
    p.add_argument("--operator-user-id", type=uuid.UUID, default=DEFAULT_OPERATOR_ID)
    p.add_argument("--subjects", default="MATH_10,MATH_11,MATH_12,PHYS_10,PHYS_11,PHYS_12")
    p.add_argument(
        "--school-only", action="store_true", help="exam banks: only the school / So / Bo papers (no review sets)"
    )
    p.add_argument("--max-depth", type=int, default=6)
    p.add_argument("--max-units", type=int, default=None, help="slice planned units per subject")
    p.add_argument(
        "--max-new-units",
        type=int,
        default=12,
        help="newly processed units per subject per scheduled run (0 = unlimited)",
    )
    p.add_argument("--cooldown-seconds", type=float, default=2.0)
    p.add_argument(
        "--max-runtime-minutes",
        type=float,
        default=180.0,
        help="soft wall-clock limit before Task Scheduler 4h cutoff (0 = unlimited)",
    )
    p.add_argument("--flow2-limit", type=int, default=25)
    p.add_argument("--synthesize-limit", type=int, default=15)
    p.add_argument(
        "--content-gate-limit", type=int, default=200, help="DRAFT lessons checked for auto-publish (0 = skip)"
    )
    p.add_argument("--skip-flow2", action="store_true")
    p.add_argument("--skip-content", action="store_true")
    p.add_argument("--skip-promote", action="store_true", help="do not copy published lessons to system-public")
    p.add_argument("--apply", action="store_true", help="actually write to DB (default: dry-run audit)")
    p.add_argument("--notify-telegram", action="store_true", help="send summary report to Telegram")
    p.add_argument("--test-telegram", action="store_true", help="send a test Telegram message and exit")
    p.add_argument("--install-schedule", action="store_true", help="register Windows Task Scheduler 15:15 & 01:30 jobs")
    p.add_argument("--state-file", type=Path, default=DEFAULT_STATE_FILE)
    p.add_argument("--json-out", type=Path, default=None)
    return p


def main() -> int:
    import traceback

    os.chdir(_REPO_ROOT)
    _patch_windows_localhost()
    _apply_safe_env_defaults()
    args = build_parser().parse_args()

    if args.install_schedule:
        installed = install_windows_schedule()
        print(json.dumps({"installed_tasks": installed}, ensure_ascii=False, indent=2))
        return 0 if all(item["returncode"] == 0 for item in installed) else 1

    log_path = DEFAULT_LOG_FILE
    _ensure_stdio_for_pythonw(log_path)
    args = build_parser().parse_args()

    if args.install_schedule:
        installed = install_windows_schedule()
        print(json.dumps({"installed_tasks": installed}, ensure_ascii=False, indent=2))
        return 0 if all(item["returncode"] == 0 for item in installed) else 1

    log_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        summary = asyncio.run(run_harvest(args))
    except (KeyboardInterrupt, asyncio.CancelledError) as exc:
        ts_ict = _now_ict_str()
        _append_log(log_path, f"\n=== INTERRUPTED {ts_ict}: {type(exc).__name__} ===")
        if args.notify_telegram:
            from app.config import get_settings
            from app.ops.telegram_notify import send_telegram_message

            cfg = get_settings()
            asyncio.run(
                send_telegram_message(
                    (
                        f"<b>H2Edu THPT Drive Harvest BỊ NGẮT GIỮA CHỪNG</b>\n"
                        f"<i>{html.escape(ts_ict)}</i>\n"
                        "Tiến độ các môn đã xong đã được lưu lại để lần sau chạy tiếp."
                    ),
                    bot_token=cfg.telegram_bot_token,
                    chat_id=cfg.telegram_chat_id,
                    parse_mode="HTML",
                )
            )
        return 130
    except Exception as exc:
        ts_ict = _now_ict_str()
        tb = traceback.format_exc()
        _append_log(log_path, f"\n=== FAILED {ts_ict} ===\n{tb}\n")
        if args.notify_telegram:
            from app.config import get_settings
            from app.ops.telegram_notify import send_telegram_message

            cfg = get_settings()
            err_msg = (
                f"<b>H2Edu THPT Drive Harvest LỖI KHỞI ĐỘNG</b>\n"
                f"<i>{html.escape(ts_ict)}</i>\n"
                f"<code>{html.escape(type(exc).__name__)}: {html.escape(str(exc)[:300])}</code>\n"
                "Kiểm tra Docker/PostgreSQL &amp; file <code>logs/scheduled_harvest.log</code>."
            )
            asyncio.run(
                send_telegram_message(
                    err_msg,
                    bot_token=cfg.telegram_bot_token,
                    chat_id=cfg.telegram_chat_id,
                    parse_mode="HTML",
                )
            )
        print(tb, file=sys.stderr)
        return 1

    payload = json.dumps(summary, ensure_ascii=False, indent=2, default=str)
    if args.json_out:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(payload, encoding="utf-8")
    with log_path.open("a", encoding="utf-8") as fh:
        fh.write(f"\n=== {summary.get('finished_at_ict', '')} ===\n{payload}\n")
    print(payload)
    if args.test_telegram and not summary.get("telegram_sent"):
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
