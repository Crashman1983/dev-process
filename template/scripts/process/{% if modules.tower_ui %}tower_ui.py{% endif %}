#!/usr/bin/env python3
"""tower_ui — minimalist single-repo LAN web view for tower.py and dispatch.py.

    uv run scripts/process/tower_ui.py                        # loopback 127.0.0.1:8765
    uv run scripts/process/tower_ui.py --host 0.0.0.0         # LAN (write + /api/log token-gated)
    uv run scripts/process/tower_ui.py --read-only            # disable all write operations
    uv run scripts/process/tower_ui.py --remote --auth-all    # also fetch origin & gate /api/state

Displays active worktrees/workers (with inline plan tasks and on-demand log tail),
queue.json, red gates, and overlaps on one calm page — zero external dependencies,
no CDN, stdlib only. Write actions invoke an explicit allowlist of dispatch.py
subcommands (shell=False) and require a Bearer token plus same-origin CSRF checks.

Trust boundary: stdlib HTTP has no TLS. Use only on a trusted private LAN or over
an SSH/WireGuard tunnel. Never embed the token in URLs or share it with untrusted hosts."""
from __future__ import annotations

import argparse
import hmac
import http.server
import ipaddress
import json
import math
import os
import re
import secrets
import signal
import socket
import stat
import subprocess
import sys
import threading
import time
import urllib.parse
from pathlib import Path
from typing import Any

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))  # sibling imports

import check_review as _review  # noqa: E402
import dispatch as _dispatch  # noqa: E402
import process_git  # noqa: E402
import tower as _tower  # noqa: E402

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8765
DEFAULT_CACHE_SECONDS = 3.0
MIN_LOCAL_REFRESH_SECONDS = 1.0
MIN_REMOTE_COOLDOWN_SECONDS = 15.0
MAX_BODY_BYTES = 8192
MAX_LOG_BYTES = 16384
MAX_ACTION_OUTPUT_BYTES = 8192
MAX_PLAN_FILE_BYTES = 256 * 1024
MAX_TASKS_PER_ITEM = 40
MAX_TASK_TEXT_CHARS = 200
MAX_SAY_CHARS = 1000
MAX_CONCURRENT_REQUESTS = 32
SOCKET_TIMEOUT_SECONDS = 10.0
AUTH_WINDOW_SECONDS = 60.0
AUTH_MAX_FAILURES = 10
AUTH_MAX_TRACKED_CLIENTS = 256
MIN_TOKEN_LEN = 12
SHORT_ACTION_TIMEOUT = 20.0
LONG_ACTION_TIMEOUT = 60.0

_CLOSED_TASK = re.compile(r"^\s*[-*+]\s+\[[xX]\]\s+(.+)$", re.MULTILINE)
_HOSTNAME_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9.-]{0,251}[A-Za-z0-9])?$")
_BRANCH_SAFE_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9._/@+=-]{0,254}$")

_FAILED_KINDS = frozenset({
    "failed", "dead-worker", "session-defect", "codex-handoff-failed", "handover-failed",
})
_STALE_KINDS = frozenset({"stale", "stale-worker"})

_URGENCY = {
    "prompt": 0,
    "failed": 1,
    "blocked": 2,
    "stale": 3,
    "running": 4,
    "review-pass": 5,
    "idle": 6,
}

_CSP_HTML = (
    "default-src 'none'; "
    "style-src 'unsafe-inline'; "
    "script-src 'unsafe-inline'; "
    "connect-src 'self'"
)


def _is_ascii_digits(s: str) -> bool:
    return bool(s) and s.isascii() and s.isdigit()


def _sanitize(obj: Any) -> Any:
    """Replace lone UTF-16 surrogates (e.g. surrogateescape paths) recursively."""
    if isinstance(obj, str):
        try:
            obj.encode("utf-8")
            return obj
        except UnicodeEncodeError:
            return obj.encode("utf-8", errors="replace").decode("utf-8")
    if isinstance(obj, list):
        return [_sanitize(v) for v in obj]
    if isinstance(obj, tuple):
        return [_sanitize(v) for v in obj]
    if isinstance(obj, dict):
        return {_sanitize(str(k)): _sanitize(v) for k, v in obj.items()}
    return obj


def _json_bytes(payload: Any) -> bytes:
    return json.dumps(_sanitize(payload), ensure_ascii=False).encode("utf-8")


def _tail_utf8(text: str, max_bytes: int) -> str:
    clean = _sanitize(text)
    raw = clean.encode("utf-8")
    if len(raw) <= max_bytes:
        return clean
    return raw[-max_bytes:].decode("utf-8", errors="ignore")


def _head_utf8(text: str, max_bytes: int) -> str:
    clean = _sanitize(text)
    raw = clean.encode("utf-8")
    if len(raw) <= max_bytes:
        return clean
    return raw[:max_bytes].decode("utf-8", errors="ignore") + "\n…(truncated)"


def _parse_bind_host(host: str) -> tuple[str, bool, bool, bool]:
    """Validate --host -> (normalized_host, is_loopback, is_ipv6, is_wildcard)."""
    if not host or any(ord(c) <= 32 or ord(c) >= 127 for c in host) or host != host.strip():
        raise ValueError(f"invalid --host value: {host!r}")
    low = host.lower()
    if low == "localhost":
        return "127.0.0.1", True, False, False
    try:
        ip = ipaddress.ip_address(host)
        return str(ip), ip.is_loopback, ip.version == 6, ip.is_unspecified
    except ValueError:
        if not _HOSTNAME_RE.match(low):
            raise ValueError(f"invalid --host value: {host!r}") from None
        return low, False, False, False


def _parse_host_port(raw: str, default_port: int) -> tuple[str, int] | None:
    """Canonical parser for HTTP Host or Origin host[:port]; handles IPv6 brackets."""
    if not raw or any(ord(c) <= 32 or ord(c) >= 127 for c in raw):
        return None
    if "@" in raw or "/" in raw or "\\" in raw or "?" in raw or "#" in raw:
        return None
    if raw.startswith("["):
        end = raw.find("]")
        if end < 2:
            return None
        host_part = raw[1:end]
        rest = raw[end + 1:]
        try:
            ip = ipaddress.ip_address(host_part)
            if ip.version != 6:
                return None
            host = str(ip)
        except ValueError:
            return None
        if not rest:
            return host, default_port
        if not rest.startswith(":"):
            return None
        port_str = rest[1:]
    else:
        if raw.count(":") > 1:
            return None  # unbracketed IPv6 is invalid in Host/Origin
        if ":" in raw:
            host_part, port_str = raw.rsplit(":", 1)
        else:
            host_part, port_str = raw, ""
        low = host_part.lower()
        if not low:
            return None
        try:
            ip = ipaddress.ip_address(low)
            if ip.version != 4:
                return None
            host = str(ip)
        except ValueError:
            if not _HOSTNAME_RE.match(low):
                return None
            host = low
    if not port_str:
        return host, default_port
    if not _is_ascii_digits(port_str):
        return None
    port = int(port_str)
    if port < 1 or port > 65535:
        return None
    return host, port


def _parse_origin(origin: str) -> tuple[str, int] | None:
    """Validate an Origin header strictly; return canonical (host, port) or None."""
    if not origin or origin.strip().lower() == "null":
        return None
    if any(ord(c) <= 32 or ord(c) >= 127 for c in origin):
        return None
    if "?" in origin or "#" in origin:
        return None
    parsed = urllib.parse.urlsplit(origin)
    if parsed.scheme.lower() not in ("http", "https"):
        return None
    if parsed.path != "":
        return None  # Origin never carries a path or trailing slash
    if not parsed.netloc or "@" in parsed.netloc:
        return None
    default_port = 443 if parsed.scheme.lower() == "https" else 80
    return _parse_host_port(parsed.netloc, default_port)


def _detect_local_ips() -> set[str]:
    ips: set[str] = set()
    for target in (("192.0.2.1", 80), ("2001:db8::1", 80)):
        family = socket.AF_INET6 if ":" in target[0] else socket.AF_INET
        try:
            with socket.socket(family, socket.SOCK_DGRAM) as s:
                s.connect(target)
                addr = s.getsockname()[0]
                ips.add(str(ipaddress.ip_address(addr.split("%", 1)[0])))
        except OSError:
            pass
    try:
        host = socket.gethostname()
        if host and _HOSTNAME_RE.match(host.lower()):
            ips.add(host.lower())
        for info in socket.getaddrinfo(host, None):
            addr = info[4][0].split("%", 1)[0]
            try:
                ips.add(str(ipaddress.ip_address(addr)))
            except ValueError:
                pass
    except OSError:
        pass
    return ips


def _build_allowed_hosts(bind_host: str, bound_port: int, is_loopback: bool,
                         is_wildcard: bool, extra_hosts: list[str] | tuple[str, ...] = ()) -> set[tuple[str, int]]:
    allowed: set[tuple[str, int]] = set()
    if is_loopback or is_wildcard:
        for h in ("127.0.0.1", "localhost", "::1"):
            allowed.add((h, bound_port))
    if is_wildcard:
        for h in _detect_local_ips():
            allowed.add((h, bound_port))
    else:
        allowed.add((bind_host, bound_port))
    for raw in extra_hosts:
        hp = _parse_host_port(raw.strip(), bound_port)
        if hp is None:
            raise ValueError(f"invalid --allowed-host value: {raw!r}")
        allowed.add(hp)
    return allowed


def _format_url(host: str, port: int, is_ipv6: bool) -> str:
    shown = f"[{host}]" if is_ipv6 else host
    return f"http://{shown}:{port}/"


def _startup_urls(bind_host: str, bound_port: int, is_ipv6: bool, is_wildcard: bool) -> list[str]:
    if not is_wildcard:
        return [_format_url(bind_host, bound_port, is_ipv6)]
    urls = [_format_url("::1" if is_ipv6 else "127.0.0.1", bound_port, is_ipv6)]
    for addr in sorted(_detect_local_ips()):
        try:
            ip = ipaddress.ip_address(addr)
        except ValueError:
            continue
        if ip.is_loopback or ip.is_unspecified or ip.is_link_local:
            continue
        urls.append(_format_url(str(ip), bound_port, ip.version == 6))
    return urls


def _validate_token_value(raw: str) -> str:
    if len(raw) < MIN_TOKEN_LEN or any(ord(c) < 33 or ord(c) > 126 for c in raw):
        raise ValueError(
            f"token must be at least {MIN_TOKEN_LEN} printable ASCII characters without whitespace"
        )
    return raw


def _valid_branch_syntax(branch: object) -> str | None:
    if not isinstance(branch, str) or not branch:
        return None
    if ".." in branch or branch.startswith("-") or branch.endswith("/") or "//" in branch:
        return None
    if not _BRANCH_SAFE_RE.match(branch):
        return None
    return branch


def _valid_say_text(text: object) -> str | None:
    if not isinstance(text, str):
        return None
    if not text.strip() or len(text) > MAX_SAY_CHARS:
        return None
    if any(ord(c) < 32 or ord(c) == 127 or 0x80 <= ord(c) <= 0x9F for c in text):
        return None
    return text


def _extract_tasks_from_file(wroot_resolved: Path, rel: str) -> list[dict[str, Any]]:
    try:
        candidate = (wroot_resolved / rel).resolve()
        candidate.relative_to(wroot_resolved)
        st = candidate.stat()
    except (OSError, ValueError):
        return []
    if not stat.S_ISREG(st.st_mode):
        return []
    try:
        with candidate.open("rb") as fh:
            raw_bytes = fh.read(MAX_PLAN_FILE_BYTES + 1)
    except OSError:
        return []
    if len(raw_bytes) > MAX_PLAN_FILE_BYTES:
        raw_bytes = raw_bytes[:MAX_PLAN_FILE_BYTES]
    text = _review._unfenced(raw_bytes.decode("utf-8", errors="replace"))
    tasks: list[dict[str, Any]] = []
    for ln in text.splitlines():
        m_open = _review.OPEN_TASK.match(ln)
        if m_open:
            label = (m_open.group("task") or "").strip()[:MAX_TASK_TEXT_CHARS]
            tasks.append({"text": label, "done": False})
        else:
            m_closed = _CLOSED_TASK.match(ln)
            if m_closed:
                tasks.append({"text": m_closed.group(1).strip()[:MAX_TASK_TEXT_CHARS], "done": True})
        if len(tasks) >= MAX_TASKS_PER_ITEM:
            break
    return tasks


def _worktree_plans_and_tasks(wt_path: Path) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    if not wt_path.is_dir():
        return [], []
    wroot_resolved = wt_path.resolve()
    plans = _tower.plans(wt_path)
    tasks: list[dict[str, Any]] = []
    seen_files: set[str] = set()
    for p in plans:
        rel_raw = str(p.get("path") or "")
        if not rel_raw:
            continue
        rel_posix = Path(rel_raw.replace("\\", "/")).as_posix()
        p["path"] = rel_posix
        files_to_read = [rel_posix]
        if rel_posix.startswith(f"{_tower.SPECS_DIR}/") and rel_posix.endswith("/plan.md"):
            files_to_read.append(Path(rel_posix).with_name("tasks.md").as_posix())
        for target in files_to_read:
            if not target or target in seen_files:
                continue
            seen_files.add(target)
            tasks.extend(_extract_tasks_from_file(wroot_resolved, target))
            if len(tasks) >= MAX_TASKS_PER_ITEM:
                tasks = tasks[:MAX_TASKS_PER_ITEM]
                break
        if len(tasks) >= MAX_TASKS_PER_ITEM:
            break
    return plans, tasks


def _issue_int(value: object) -> int | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return value if value > 0 else None
    if isinstance(value, str):
        s = value.strip().lstrip("#")
        return int(s) if _is_ascii_digits(s) and int(s) > 0 else None
    return None


def _finding_matches_branch(finding: dict[str, Any], branch: str) -> bool:
    what = str(finding.get("what") or "").strip()
    if not what or not branch:
        return False
    if what == branch:
        return True
    if what.startswith(branch + " ") or what.startswith(branch + ":"):
        return True
    if f"({branch})" in what or f"[{branch}]" in what:
        return True
    if what.endswith(f" on {branch}") or f" on {branch} " in what:
        return True
    if finding.get("kind") == "overlap":
        if what.startswith(f"{branch} and ") or f" and {branch} " in what or what.endswith(f" and {branch}"):
            return True
    return False


def _report_note(rec: dict[str, Any] | None) -> str:
    if not rec:
        return ""
    for key in ("note", "message", "detail", "reason"):
        val = rec.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    return ""


def _derive_status(session: dict[str, Any] | None, report: dict[str, Any] | None,
                   branch_findings: list[dict[str, Any]], hold: dict[str, Any] | None,
                   *, redact_screen: bool = False) -> tuple[str, str]:
    if session and session.get("prompt"):
        msg = "Waiting at prompt (unlock to view details)" if redact_screen else str(session["prompt"])
        return "prompt", msg
    rep_state = (report or {}).get("state") or (session or {}).get("report_state")
    rep_msg = _report_note(report)
    if rep_state == "failed":
        return "failed", rep_msg or "Worker reported failed"
    failed_finding = next((f for f in branch_findings if f.get("kind") in _FAILED_KINDS), None)
    if failed_finding is not None:
        return "failed", str(failed_finding.get("because") or failed_finding.get("what") or "Worker failed")
    if rep_state == "blocked":
        return "blocked", rep_msg or "Blocked — awaiting decision"
    if hold:
        return "blocked", _report_note(hold) or "Held by merge train"
    stale_finding = next((f for f in branch_findings if f.get("kind") in _STALE_KINDS), None)
    if stale_finding is not None:
        return "stale", str(stale_finding.get("because") or "Worker appears stale")
    if session and session.get("alive"):
        if redact_screen:
            return "running", "Running (unlock to view live output)"
        return "running", str(session.get("last_output") or "")
    if rep_state == "review-pass":
        return "review-pass", rep_msg or "Review passed"
    if session and session.get("state") == "remote":
        return "running", str(session.get("where") or "Running remotely")
    return "idle", rep_msg


def _sanitize_tower_table(table: dict[str, Any], *, redact_screen: bool = False) -> dict[str, Any]:
    """Strip local filesystem paths (and optional live screen snippets) for HTTP responses."""
    gates = [
        {"gate": g.get("gate"), "since": g.get("since"), "age_days": g.get("age_days"),
         "reason": g.get("reason", "")}
        for g in (table.get("gates") or [])
    ]
    overlaps = [
        {"a": o.get("a"), "b": o.get("b"), "kind": o.get("kind"), "paths": list(o.get("paths") or [])}
        for o in (table.get("overlaps") or [])
    ]
    findings = []
    for f in (table.get("findings") or []):
        kind = f.get("kind")
        what = f.get("what")
        if redact_screen and kind in ("permission-prompt", "prompt", "question-unrouted"):
            what = "Worker screen output redacted (unlock to view details)"
        findings.append({
            "kind": kind, "severity": f.get("severity"),
            "what": what, "because": f.get("because"),
        })
    questions = [
        {"plan": q.get("plan"), "branch": q.get("branch"), "issue": q.get("issue"),
         "date": q.get("date"), "who": q.get("who"), "question": q.get("question"),
         "remote": bool(q.get("remote"))}
        for q in (table.get("questions") or [])
    ]
    wip = list(table.get("wip") or [])
    lanes = list(table.get("lanes") or [])
    elsewhere = [
        {"branch": e.get("branch"), "ahead": e.get("ahead"), "behind": e.get("behind"),
         "minutes_since_commit": e.get("minutes_since_commit")}
        for e in (table.get("elsewhere") or [])
    ]
    return {
        "gates": gates,
        "overlaps": overlaps,
        "findings": findings,
        "questions": questions,
        "wip": wip,
        "lanes": lanes,
        "elsewhere": elsewhere,
    }


def _apply_remote_preserve(table: dict[str, Any], preserved: dict[str, Any] | None) -> None:
    """Keep previously fetched remote slices during remote-fetch cooldown so UI does not flicker."""
    if not preserved:
        return
    table["remote_fetched"] = preserved.get("remote_fetched")
    if not table.get("elsewhere") and preserved.get("elsewhere"):
        table["elsewhere"] = list(preserved["elsewhere"])
    local_reports = list(table.get("reports") or [])
    local_keys = {(r.get("worker") or r.get("branch")) for r in local_reports}
    for r in preserved.get("remote_reports") or []:
        rk = r.get("worker") or r.get("branch")
        if rk and rk not in local_keys:
            local_reports.append(r)
            local_keys.add(rk)
    table["reports"] = local_reports
    local_qs = list(table.get("questions") or [])
    seen_q = {(q.get("plan"), q.get("date"), q.get("question")) for q in local_qs}
    for q in preserved.get("remote_questions") or []:
        qk = (q.get("plan"), q.get("date"), q.get("question"))
        if qk not in seen_q:
            local_qs.append(q)
            seen_q.add(qk)
    table["questions"] = local_qs


def _extract_remote_preserve(table: dict[str, Any]) -> dict[str, Any]:
    host = table.get("host")
    return {
        "remote_fetched": table.get("remote_fetched"),
        "elsewhere": list(table.get("elsewhere") or []),
        "remote_reports": [r for r in (table.get("reports") or []) if r.get("host") and r.get("host") != host],
        "remote_questions": [q for q in (table.get("questions") or []) if q.get("remote")],
    }


def build_ui_state(root: Path, *, remote: bool = False, read_only: bool = False,
                   auth_all: bool = False, needs_token: bool = True,
                   is_loopback: bool = True, redact_screen: bool = False,
                   preserved_remote: dict[str, Any] | None = None,
                   remote_out: dict[str, Any] | None = None) -> dict[str, Any]:
    """Assemble sanitized JSON state for GET /api/state from tower.py + dispatch.py."""
    stale_m = _tower.resolve_stale_minutes(root)
    prompt_m = _tower.resolve_prompt_minutes(root)
    table = _tower.build(root, stale_minutes=stale_m, prompt_minutes=prompt_m, remote=remote)
    if remote:
        if remote_out is not None:
            remote_out.clear()
            remote_out.update(_extract_remote_preserve(table))
    elif preserved_remote:
        _apply_remote_preserve(table, preserved_remote)

    queue = _dispatch.queue_load(root, read_only=True)
    raw_records = {r["branch"]: r for r in _dispatch.records(root) if isinstance(r.get("branch"), str)}

    integration_ref = table.get("integration_ref") or ""
    integration_branch = integration_ref.removeprefix("origin/") if integration_ref else ""

    sessions_by_branch: dict[str, dict[str, Any]] = {}
    for s in table.get("sessions") or []:
        b = s.get("branch")
        if isinstance(b, str) and b:
            sessions_by_branch[b] = s

    # tower.py / report.py key reports and holds by `worker` (newest-first); preserve newest via setdefault
    reports_by_branch: dict[str, dict[str, Any]] = {}
    for r in table.get("reports") or []:
        b = r.get("worker") or r.get("branch")
        if isinstance(b, str) and b:
            reports_by_branch.setdefault(b, r)

    holds_by_branch: dict[str, dict[str, Any]] = {}
    for h in table.get("holds") or []:
        b = h.get("worker") or h.get("branch")
        if isinstance(b, str) and b:
            holds_by_branch.setdefault(b, h)

    all_findings = list(table.get("findings") or [])
    items: list[dict[str, Any]] = []
    seen_branches: set[str] = set()
    detached_idx = 0

    for wt in table.get("worktrees") or []:
        raw_branch = wt.get("branch") or ""
        is_detached = raw_branch in ("", "detached", "?")
        if is_detached:
            detached_idx += 1
            branch = raw_branch or "detached"
            key = f"detached:{detached_idx}"
        else:
            branch = raw_branch
            key = branch
            seen_branches.add(branch)

        sess = None if is_detached else sessions_by_branch.get(branch)
        rep = None if is_detached else reports_by_branch.get(branch)
        hold = None if is_detached else holds_by_branch.get(branch)
        raw_rec = None if is_detached else raw_records.get(branch)

        wt_path = Path(wt["path"]) if wt.get("path") and not wt.get("missing") else None
        wt_plans, tasks = _worktree_plans_and_tasks(wt_path) if wt_path else ([], [])

        # Omit the integration branch unless it actively holds a session, plan, or non-done report
        if (not is_detached and integration_branch and branch == integration_branch
                and sess is None and not wt_plans
                and (rep is None or rep.get("state") in ("done", "idle"))):
            continue

        b_findings = [] if is_detached else [f for f in all_findings if _finding_matches_branch(f, branch)]
        status, note = _derive_status(sess, rep, b_findings, hold, redact_screen=redact_screen)
        first_plan = wt_plans[0] if wt_plans else {}
        issue = _issue_int((sess or {}).get("issue")) or _issue_int(first_plan.get("issue")) or _issue_int((rep or {}).get("issue"))
        tier = first_plan.get("tier")
        phase = (sess or {}).get("phase") or (rep or {}).get("phase") or ""
        model = (sess or {}).get("model") or ""
        can_handoff = bool(raw_rec and raw_rec.get("harness") == "codex" and raw_rec.get("phase") == "review")
        can_say = bool(raw_rec and raw_rec.get("tmux_window") and (sess or {}).get("alive"))
        can_stop = raw_rec is not None

        items.append({
            "key": key,
            "branch": branch,
            "detached": is_detached,
            "issue": issue,
            "tier": tier,
            "phase": phase,
            "model": model,
            "status": status,
            "urgency": _URGENCY.get(status, 6),
            "note": note[:400],
            "ahead": wt.get("ahead"),
            "behind": wt.get("behind"),
            "dirty": bool(wt.get("dirty")),
            "minutes_since_commit": wt.get("minutes_since_commit"),
            "session_alive": bool((sess or {}).get("alive")),
            "session_state": (sess or {}).get("state"),
            "has_record": raw_rec is not None,
            "can_say": can_say,
            "can_stop": can_stop,
            "can_handoff": can_handoff,
            "tasks": tasks,
            "tasks_done": sum(1 for t in tasks if t["done"]),
            "tasks_total": len(tasks),
            "plan_paths": [p["path"] for p in wt_plans if p.get("path")],
            "findings": [{"kind": f.get("kind"), "severity": f.get("severity"),
                          "because": f.get("because")} for f in b_findings],
        })

    # Include remote or non-worktree dispatched sessions
    for branch, sess in sessions_by_branch.items():
        if branch in seen_branches:
            continue
        rep = reports_by_branch.get(branch)
        hold = holds_by_branch.get(branch)
        raw_rec = raw_records.get(branch)
        b_findings = [f for f in all_findings if _finding_matches_branch(f, branch)]
        status, note = _derive_status(sess, rep, b_findings, hold, redact_screen=redact_screen)
        items.append({
            "key": branch,
            "branch": branch,
            "detached": False,
            "issue": _issue_int(sess.get("issue")) or _issue_int((rep or {}).get("issue")),
            "tier": None,
            "phase": sess.get("phase") or "",
            "model": sess.get("model") or "",
            "status": status,
            "urgency": _URGENCY.get(status, 6),
            "note": note[:400],
            "ahead": None,
            "behind": None,
            "dirty": False,
            "minutes_since_commit": sess.get("minutes_since_output"),
            "session_alive": bool(sess.get("alive")),
            "session_state": sess.get("state"),
            "has_record": raw_rec is not None,
            "can_say": bool(raw_rec and raw_rec.get("tmux_window") and sess.get("alive")),
            "can_stop": raw_rec is not None,
            "can_handoff": bool(raw_rec and raw_rec.get("harness") == "codex" and raw_rec.get("phase") == "review"),
            "tasks": [],
            "tasks_done": 0,
            "tasks_total": 0,
            "plan_paths": [],
            "findings": [{"kind": f.get("kind"), "severity": f.get("severity"),
                          "because": f.get("because")} for f in b_findings],
        })

    items.sort(key=lambda it: (it["urgency"], it["branch"]))
    sanitized = _sanitize_tower_table(table, redact_screen=redact_screen)
    clean_queue = []
    for idx, e in enumerate(queue, 1):
        clean_queue.append({
            "position": idx,
            "issue": e["issue"],
            "phase": e["phase"],
            "tier": e.get("tier"),
            "branch": e.get("branch"),
            "plan_review": bool(e.get("plan_review")),
            "warm": bool(e.get("warm")),
            "fix": bool(e.get("fix")),
            "cls": e.get("cls"),
            "track": e.get("track"),
            "brief": (e.get("brief") or "")[:300],
            "refs": list(e.get("refs") or []),
        })

    return _sanitize({
        "repo": root.name,
        "integration_ref": integration_ref,
        "generated": table.get("generated"),
        "remote_fetched": table.get("remote_fetched"),
        "read_only": read_only,
        "auth_all": auth_all,
        "needs_token": needs_token,
        "log_requires_token": (not is_loopback) or auth_all,
        "items": items,
        "queue": clean_queue,
        **sanitized,
    })


def _build_action_argv(root: Path, payload: dict[str, Any]) -> tuple[list[str] | None, float, str | None]:
    """Validate POST /api/action payload and return (dispatch_sub_argv, timeout, error_msg)."""
    if not isinstance(payload, dict):
        return None, SHORT_ACTION_TIMEOUT, "JSON body must be an object"
    action = payload.get("action")
    if not isinstance(action, str):
        return None, SHORT_ACTION_TIMEOUT, "missing string field `action`"

    if action == "drain":
        return ["drain"], LONG_ACTION_TIMEOUT, None

    if action == "autopilot":
        dry_run = payload.get("dry_run", False)
        tidy = payload.get("tidy", False)
        if not isinstance(dry_run, bool) or not isinstance(tidy, bool):
            return None, LONG_ACTION_TIMEOUT, "`dry_run` and `tidy` must be booleans"
        argv = ["autopilot"]
        if dry_run:
            argv.append("--dry-run")
        if tidy:
            argv.append("--tidy")
        return argv, LONG_ACTION_TIMEOUT, None

    if action in ("say", "stop", "handoff"):
        branch = _valid_branch_syntax(payload.get("branch"))
        if branch is None:
            return None, SHORT_ACTION_TIMEOUT, "invalid `branch`"
        recs = {r["branch"]: r for r in _dispatch.records(root) if isinstance(r.get("branch"), str)}
        rec = recs.get(branch)
        if rec is None:
            return None, SHORT_ACTION_TIMEOUT, f"unknown dispatched session branch: {branch}"
        if action == "stop":
            return ["stop", "--", branch], SHORT_ACTION_TIMEOUT, None
        if action == "handoff":
            if rec.get("harness") != "codex" or rec.get("phase") != "review":
                return None, SHORT_ACTION_TIMEOUT, f"handoff only applies to Codex review sessions ({branch})"
            return ["handoff", "--", branch], LONG_ACTION_TIMEOUT, None
        text = _valid_say_text(payload.get("text"))
        if text is None:
            return None, SHORT_ACTION_TIMEOUT, "`text` must be 1..1000 chars without control characters"
        return ["say", "--", branch, text], SHORT_ACTION_TIMEOUT, None

    if action in ("queue_move", "queue_drop"):
        issue = payload.get("issue")
        phase = payload.get("phase")
        plan_review = payload.get("plan_review", False)
        warm = payload.get("warm", False)
        fix = payload.get("fix", False)
        if not (isinstance(issue, int) and not isinstance(issue, bool) and issue > 0):
            return None, SHORT_ACTION_TIMEOUT, "`issue` must be a positive integer"
        if phase not in (*_dispatch.PHASES, "build"):
            return None, SHORT_ACTION_TIMEOUT, "`phase` must be a valid phase"
        if not (isinstance(plan_review, bool) and isinstance(warm, bool) and isinstance(fix, bool)):
            return None, SHORT_ACTION_TIMEOUT, "`plan_review`, `warm`, and `fix` must be booleans"
        sub = "move" if action == "queue_move" else "drop"
        argv = ["queue", sub, "--issue", str(issue), "--phase", phase]
        if plan_review:
            argv.append("--plan-review")
        if warm:
            argv.append("--warm")
        if fix:
            argv.append("--fix")
        if action == "queue_move":
            delta = payload.get("delta")
            if not (isinstance(delta, int) and not isinstance(delta, bool) and delta in (-1, 1)):
                return None, SHORT_ACTION_TIMEOUT, "`delta` must be -1 or 1"
            argv.append(f"--delta={delta}")
        return argv, SHORT_ACTION_TIMEOUT, None

    return None, SHORT_ACTION_TIMEOUT, f"unsupported action: {action!r}"


def _run_dispatch_action(root: Path, sub_argv: list[str], timeout: float,
                         *, strip_env_vars: tuple[str, ...] = ("TOWER_UI_TOKEN",)) -> tuple[int, dict[str, Any]]:
    dispatch_py = Path(__file__).resolve().with_name("dispatch.py")
    full_argv = [sys.executable, str(dispatch_py), "--root", str(root), *sub_argv]
    display_cmd = "dispatch.py " + " ".join(sub_argv)
    child_env = process_git.git_environment()
    for var in strip_env_vars:
        child_env.pop(var, None)
    popen_kwargs: dict[str, Any] = {
        "cwd": str(root),
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.PIPE,
        "stderr": subprocess.PIPE,
        "shell": False,
        "env": child_env,
    }
    if os.name != "nt":
        popen_kwargs["start_new_session"] = True
    proc = subprocess.Popen(full_argv, **popen_kwargs)
    try:
        out_b, err_b = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        try:
            if os.name != "nt" and proc.pid > 0:
                os.killpg(proc.pid, signal.SIGTERM)
                try:
                    proc.wait(timeout=2.0)
                except subprocess.TimeoutExpired:
                    os.killpg(proc.pid, signal.SIGKILL)
            else:
                proc.kill()
        except OSError:
            pass
        try:
            out_b, err_b = proc.communicate(timeout=2.0)
        except Exception:
            out_b, err_b = b"", b""
        msg = f"action timed out after {int(timeout)}s"
        return 504, {
            "ok": False,
            "timeout": True,
            "error": msg,
            "returncode": -1,
            "command": display_cmd,
            "stdout": _head_utf8(out_b.decode("utf-8", errors="replace"), MAX_ACTION_OUTPUT_BYTES),
            "stderr": _head_utf8(
                (err_b.decode("utf-8", errors="replace") + f"\ntower_ui: {msg}").strip(),
                MAX_ACTION_OUTPUT_BYTES,
            ),
        }
    rc = int(proc.returncode or 0)
    stdout = _head_utf8(out_b.decode("utf-8", errors="replace"), MAX_ACTION_OUTPUT_BYTES)
    stderr = _head_utf8(err_b.decode("utf-8", errors="replace"), MAX_ACTION_OUTPUT_BYTES)
    busy = sub_argv[:1] == ["autopilot"] and rc == 75
    return 200, {
        "ok": rc == 0,
        "busy": busy,
        "returncode": rc,
        "command": display_cmd,
        "stdout": stdout,
        "stderr": stderr,
    }


_HTML_PAGE = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>tower — status &amp; queue</title>
  <style>
    :root {
      --bg: #fafafa;
      --card: #ffffff;
      --sub: #f4f4f5;
      --fg: #18181b;
      --muted: #52525b;
      --border: #e4e4e7;
      --accent: #2563eb;
      --ok: #15803d;
      --warn: #b45309;
      --err: #b91c1c;
    }
    @media (prefers-color-scheme: dark) {
      :root {
        --bg: #0f1115;
        --card: #161920;
        --sub: #12151b;
        --fg: #f4f4f5;
        --muted: #a1a1aa;
        --border: #27272a;
        --accent: #60a5fa;
        --ok: #4ade80;
        --warn: #fbbf24;
        --err: #f87171;
      }
    }
    * { box-sizing: border-box; }
    body {
      margin: 0;
      background: var(--bg);
      color: var(--fg);
      font: 14px/1.45 system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
    }
    .wrap { max-width: 920px; margin: 0 auto; padding: 18px 14px 28px; }
    .mono { font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; }
    .muted { color: var(--muted); }
    .xs { font-size: 12px; }
    header {
      display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between;
      gap: 10px; padding-bottom: 12px; border-bottom: 1px solid var(--border);
    }
    h1 { margin: 0; font-size: 15px; font-weight: 600; }
    h2 { margin: 0; font-size: 12px; font-weight: 600; text-transform: uppercase; letter-spacing: .04em; color: var(--muted); }
    .row-bar { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; }
    .sec { margin-top: 20px; }
    .sec-head { display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center; gap: 8px; margin-bottom: 8px; }
    .box { background: var(--card); border: 1px solid var(--border); border-radius: 8px; overflow: hidden; }
    .item-row, .q-row { border-top: 1px solid var(--border); }
    .item-row:first-child, .q-row:first-child { border-top: 0; }
    .item-btn {
      width: 100%; background: transparent; border: 0; color: inherit; text-align: left;
      padding: 10px 12px; display: flex; flex-wrap: wrap; align-items: center;
      justify-content: space-between; gap: 8px; cursor: pointer; font: inherit;
    }
    .item-btn:hover { background: var(--sub); }
    .left { display: flex; align-items: center; gap: 8px; min-width: 0; flex: 1 1 240px; }
    .right { display: flex; align-items: center; gap: 10px; flex-shrink: 0; }
    .trunc { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
    .dot { width: 7px; height: 7px; border-radius: 50%; flex-shrink: 0; }
    .st-prompt { color: var(--warn); }
    .st-failed, .st-blocked { color: var(--err); }
    .st-stale { color: var(--warn); }
    .st-running { color: var(--accent); }
    .st-review-pass { color: var(--ok); }
    .st-idle { color: var(--muted); }
    .detail { padding: 10px 12px 12px; background: var(--sub); border-top: 1px solid var(--border); }
    .detail > * + * { margin-top: 8px; }
    ul.tasks { list-style: none; margin: 0; padding: 0; }
    ul.tasks li { display: flex; gap: 8px; padding: 2px 0; }
    ul.tasks li.done span:last-child { text-decoration: line-through; color: var(--muted); }
    pre.log {
      margin: 0; padding: 8px 10px; background: var(--bg); border: 1px solid var(--border);
      border-radius: 6px; overflow-x: auto; white-space: pre-wrap; max-height: 260px; overflow-y: auto;
    }
    .btn {
      background: transparent; color: var(--fg); border: 1px solid var(--border);
      border-radius: 6px; padding: 4px 9px; font-size: 12px; cursor: pointer;
    }
    .btn:hover:not(:disabled) { background: var(--sub); }
    .btn-danger { color: var(--err); border-color: var(--err); }
    .btn:disabled, input:disabled { opacity: .45; cursor: not-allowed; }
    input.inp {
      background: var(--bg); color: var(--fg); border: 1px solid var(--border);
      border-radius: 6px; padding: 4px 8px; font-size: 12px;
    }
    .q-row {
      padding: 8px 12px; display: flex; flex-wrap: wrap; align-items: center;
      justify-content: space-between; gap: 8px;
    }
    .empty { padding: 12px; color: var(--muted); font-size: 12px; }
    footer {
      margin-top: 22px; padding-top: 10px; border-top: 1px solid var(--border);
      display: flex; flex-wrap: wrap; justify-content: space-between; gap: 8px;
    }
    .link-btn { background: none; border: 0; color: var(--accent); padding: 0; font-size: 12px; cursor: pointer; }
    .link-btn:hover { text-decoration: underline; }
    .token-box { display: flex; align-items: center; gap: 6px; }
  </style>
</head>
<body>
  <div class="wrap">
    <header>
      <div class="row-bar">
        <h1 id="repo-name" class="mono">tower</h1>
        <span id="meta-line" class="xs mono muted"></span>
      </div>
      <div class="row-bar">
        <div id="token-controls" class="token-box"></div>
        <button id="btn-refresh" class="btn">Refresh</button>
        <button id="btn-drain" class="btn">Drain</button>
        <button id="btn-autopilot" class="btn">Autopilot</button>
      </div>
    </header>

    <section class="sec">
      <div class="sec-head">
        <h2 id="items-heading">Active</h2>
        <span id="wip-line" class="xs mono muted"></span>
      </div>
      <div id="items-box" class="box"><div class="empty">Loading…</div></div>
    </section>

    <section class="sec">
      <div class="sec-head">
        <h2 id="queue-heading">Queue</h2>
        <span class="xs mono muted">queue.json</span>
      </div>
      <div id="queue-box" class="box"><div class="empty">Loading…</div></div>
    </section>

    <footer class="xs muted">
      <div id="footer-status" class="row-bar"></div>
      <div id="cmd-echo" class="mono"></div>
    </footer>
  </div>

  <script>
    (() => {
      let token = "";
      let unlocked = false;
      let tokenUiState = "";
      let latest = null;
      let expandedKey = null;
      const openLogs = new Set();
      const logCache = new Map();
      const sayDrafts = new Map();
      let statusLine = "";

      const el = (tag, cls, text) => {
        const n = document.createElement(tag);
        if (cls) n.className = cls;
        if (text !== undefined && text !== null) n.textContent = String(text);
        return n;
      };

      const dotColor = (st) => {
        if (st === "prompt" || st === "stale") return "var(--warn)";
        if (st === "failed" || st === "blocked") return "var(--err)";
        if (st === "review-pass") return "var(--ok)";
        if (st === "running") return "var(--accent)";
        return "var(--muted)";
      };

      const setEcho = (msg) => {
        statusLine = msg;
        document.getElementById("cmd-echo").textContent = msg;
      };

      const authHeaders = (jsonBody) => {
        const h = {};
        if (jsonBody) h["Content-Type"] = "application/json";
        if (token) h["Authorization"] = "Bearer " + token;
        return h;
      };

      async function verifyToken(candidate) {
        try {
          const res = await fetch("/api/auth/check", {
            method: "POST",
            headers: {
              "Content-Type": "application/json",
              "Authorization": "Bearer " + candidate
            },
            body: "{}"
          });
          if (res.ok) {
            token = candidate;
            unlocked = true;
            setEcho("Token verified");
            await fetchState(false);
          } else {
            token = "";
            unlocked = false;
            setEcho(res.status === 429 ? "Too many auth failures — wait" : "Invalid token (" + res.status + ")");
            renderTokenControls(true);
          }
        } catch (_e) {
          setEcho("Auth request failed");
        }
      }

      async function fetchState(force) {
        const url = force ? "/api/state?refresh=1" : "/api/state";
        try {
          const res = await fetch(url, { headers: authHeaders(false) });
          if (res.status === 401) {
            latest = { read_only: false, auth_all: true, needs_token: true, items: [], queue: [], gates: [], overlaps: [], wip: [] };
            setEcho("Token required to view state");
            render();
            return;
          }
          if (!res.ok) {
            setEcho("State error (" + res.status + ")");
            return;
          }
          latest = await res.json();
          render();
        } catch (_e) {
          setEcho("Offline / unreachable");
        }
      }

      async function fetchLog(branch) {
        try {
          const res = await fetch("/api/log?branch=" + encodeURIComponent(branch) + "&lines=50", {
            headers: authHeaders(false)
          });
          if (res.status === 401) {
            logCache.set(branch, "(unlock with token to view logs on LAN)");
          } else if (!res.ok) {
            logCache.set(branch, "(log unavailable: HTTP " + res.status + ")");
          } else {
            const data = await res.json();
            logCache.set(branch, data.text || "(nothing yet)");
          }
        } catch (_e) {
          logCache.set(branch, "(failed to fetch log)");
        }
        render();
      }

      async function runAction(payload) {
        try {
          const res = await fetch("/api/action", {
            method: "POST",
            headers: authHeaders(true),
            body: JSON.stringify(payload)
          });
          const data = await res.json().catch(() => ({}));
          if (!res.ok) {
            setEcho(data.error || ("Action failed (" + res.status + ")"));
            return;
          }
          const detail = (data.stderr || data.stdout || "").trim().split("\n")[0];
          const prefix = data.busy ? "busy: " : (data.ok ? "ok: " : "exit " + data.returncode + ": ");
          setEcho(prefix + (detail || data.command || payload.action));
          await fetchState(true);
        } catch (_e) {
          setEcho("Action request failed");
        }
      }

      function renderTokenControls(forceRebuild) {
        const nextKey = !latest ? "none" : (!latest.needs_token ? "ro" : (unlocked ? "unlocked" : "locked"));
        if (!forceRebuild && nextKey === tokenUiState) return;
        tokenUiState = nextKey;
        const box = document.getElementById("token-controls");
        box.textContent = "";
        if (nextKey === "ro" || nextKey === "none") {
          box.appendChild(el("span", "xs mono muted", "read-only"));
          return;
        }
        if (nextKey === "unlocked") {
          const b = el("button", "btn mono", "Token active (lock)");
          b.style.color = "var(--ok)";
          b.onclick = () => {
            token = "";
            unlocked = false;
            logCache.clear();
            openLogs.clear();
            setEcho("Locked (read-only)");
            renderTokenControls(true);
            fetchState(false);
          };
          box.appendChild(b);
          return;
        }
        const inp = el("input", "inp mono");
        inp.type = "password";
        inp.placeholder = "Token…";
        inp.size = 14;
        const go = el("button", "btn", "Unlock");
        const submit = () => {
          const v = inp.value.trim();
          if (v) verifyToken(v);
        };
        go.onclick = submit;
        inp.onkeydown = (ev) => { if (ev.key === "Enter") submit(); };
        box.appendChild(inp);
        box.appendChild(go);
      }

      function render() {
        if (!latest) return;
        // Capture focused say input and open log scroll positions before DOM update
        const activeEl = document.activeElement;
        const focusedSayBranch = (activeEl && activeEl.dataset && activeEl.dataset.sayBranch) || null;
        const focusedSelStart = focusedSayBranch ? activeEl.selectionStart : null;
        const focusedSelEnd = focusedSayBranch ? activeEl.selectionEnd : null;
        const logScrolls = new Map();
        document.querySelectorAll("pre.log[data-log-branch]").forEach(n => {
          logScrolls.set(n.dataset.logBranch, n.scrollTop);
        });

        document.getElementById("repo-name").textContent = latest.repo || "tower";
        const meta = [latest.integration_ref || "no-integration", latest.generated || ""].filter(Boolean).join(" · ");
        document.getElementById("meta-line").textContent = meta;

        renderTokenControls(false);
        const canWrite = !latest.read_only && unlocked;
        document.getElementById("btn-drain").disabled = !canWrite;
        document.getElementById("btn-autopilot").disabled = !canWrite;

        // WIP line
        const wip = (latest.wip || []).map(w => {
          const cnt = Array.isArray(w.in_progress) ? w.in_progress.length : (w.in_progress ?? w.count ?? 0);
          const lim = (w.limit !== null && w.limit !== undefined) ? "/" + w.limit : "";
          return (w.track || "?") + " " + cnt + lim;
        }).join(" · ");
        document.getElementById("wip-line").textContent = wip ? "WIP: " + wip : "";

        // Items
        const items = latest.items || [];
        document.getElementById("items-heading").textContent = "Active (" + items.length + ")";
        const itemsBox = document.getElementById("items-box");
        itemsBox.textContent = "";
        if (!items.length) {
          itemsBox.appendChild(el("div", "empty", "No active worktrees or sessions."));
        } else {
          for (const it of items) {
            const row = el("div", "item-row");
            const btn = el("button", "item-btn");
            btn.onclick = () => {
              expandedKey = expandedKey === it.key ? null : it.key;
              render();
            };

            const left = el("div", "left");
            const dot = el("span", "dot");
            dot.style.background = dotColor(it.status);
            left.appendChild(dot);
            const st = el("span", "xs mono st-" + it.status, it.status);
            st.style.minWidth = "78px";
            left.appendChild(st);
            if (it.issue !== null && it.issue !== undefined) left.appendChild(el("span", "xs mono muted", "#" + it.issue));
            left.appendChild(el("span", "trunc", it.branch));

            const right = el("div", "right xs mono muted");
            const tierStr = (it.tier !== null && it.tier !== undefined) ? "T" + it.tier : "";
            const pt = [it.phase, tierStr].filter(Boolean).join(" · ");
            if (pt) right.appendChild(el("span", "", pt));
            if (it.model) right.appendChild(el("span", "", it.model));
            if (it.tasks_total > 0) right.appendChild(el("span", "", it.tasks_done + "/" + it.tasks_total));
            if (it.ahead !== null && it.ahead !== undefined) {
              right.appendChild(el("span", "", "+" + it.ahead + "/-" + (it.behind || 0) + (it.dirty ? "*" : "")));
            }
            right.appendChild(el("span", "", expandedKey === it.key ? "▾" : "▸"));

            btn.appendChild(left);
            btn.appendChild(right);
            row.appendChild(btn);

            if (expandedKey === it.key) {
              const det = el("div", "detail xs");
              const top = el("div", "sec-head");
              top.appendChild(el("span", "mono muted", (it.plan_paths || []).join(", ") || it.branch));
              if (it.has_record && !it.detached) {
                const lb = el("button", "link-btn", openLogs.has(it.branch) ? "Hide log" : "Show log");
                lb.onclick = () => {
                  if (openLogs.has(it.branch)) {
                    openLogs.delete(it.branch);
                    render();
                  } else {
                    openLogs.add(it.branch);
                    fetchLog(it.branch);
                  }
                };
                top.appendChild(lb);
              }
              det.appendChild(top);

              if (it.note) det.appendChild(el("div", "", it.note));

              if (it.tasks && it.tasks.length) {
                const ul = el("ul", "tasks");
                for (const t of it.tasks) {
                  const li = el("li", t.done ? "done" : "");
                  const box = el("span", "mono", t.done ? "[x]" : "[ ]");
                  box.style.color = t.done ? "var(--ok)" : "var(--muted)";
                  li.appendChild(box);
                  li.appendChild(el("span", "", t.text));
                  ul.appendChild(li);
                }
                det.appendChild(ul);
              }

              if (openLogs.has(it.branch)) {
                const pre = el("pre", "log mono xs", logCache.get(it.branch) || "Loading log…");
                pre.dataset.logBranch = it.branch;
                det.appendChild(pre);
                if (logScrolls.has(it.branch)) pre.scrollTop = logScrolls.get(it.branch);
              }

              if (it.has_record && !it.detached && !latest.read_only) {
                const act = el("div", "row-bar");
                if (it.can_say) {
                  const sayInp = el("input", "inp");
                  sayInp.type = "text";
                  sayInp.placeholder = "dispatch.py say…";
                  sayInp.style.flex = "1 1 180px";
                  sayInp.dataset.sayBranch = it.branch;
                  sayInp.value = sayDrafts.get(it.branch) || "";
                  sayInp.disabled = !canWrite;
                  sayInp.oninput = () => { sayDrafts.set(it.branch, sayInp.value); };
                  const sayBtn = el("button", "btn", "Send");
                  sayBtn.disabled = !canWrite;
                  const doSay = () => {
                    const msg = sayInp.value.trim();
                    if (!msg) return;
                    sayDrafts.delete(it.branch);
                    sayInp.value = "";
                    runAction({ action: "say", branch: it.branch, text: msg });
                  };
                  sayBtn.onclick = doSay;
                  sayInp.onkeydown = (ev) => { if (ev.key === "Enter") doSay(); };
                  act.appendChild(sayInp);
                  act.appendChild(sayBtn);
                  if (focusedSayBranch === it.branch && !sayInp.disabled) {
                    setTimeout(() => {
                      sayInp.focus();
                      if (focusedSelStart !== null && focusedSelEnd !== null) {
                        sayInp.setSelectionRange(focusedSelStart, focusedSelEnd);
                      }
                    }, 0);
                  }
                }
                if (it.can_handoff) {
                  const hb = el("button", "btn", "Handoff");
                  hb.disabled = !canWrite;
                  hb.onclick = () => runAction({ action: "handoff", branch: it.branch });
                  act.appendChild(hb);
                }
                if (it.can_stop) {
                  const sb = el("button", "btn btn-danger", "Stop");
                  sb.disabled = !canWrite;
                  sb.onclick = () => {
                    if (window.confirm("Stop worker " + it.branch + "? (Runs without --force; uncommitted work is protected.)")) {
                      runAction({ action: "stop", branch: it.branch });
                    }
                  };
                  act.appendChild(sb);
                }
                if (act.childNodes.length) det.appendChild(act);
              }

              row.appendChild(det);
            }
            itemsBox.appendChild(row);
          }
        }

        // Queue
        const queue = latest.queue || [];
        document.getElementById("queue-heading").textContent = "Queue (" + queue.length + ")";
        const qBox = document.getElementById("queue-box");
        qBox.textContent = "";
        if (!queue.length) {
          qBox.appendChild(el("div", "empty", "Queue is empty."));
        } else {
          queue.forEach((q, idx) => {
            const row = el("div", "q-row xs");
            const left = el("div", "left");
            left.appendChild(el("span", "mono muted", q.position + "."));
            left.appendChild(el("span", "mono", "#" + q.issue));
            const flags = [
              q.phase,
              q.plan_review ? "--plan-review" : "",
              q.warm ? "--warm" : "",
              q.fix ? "--fix" : "",
              (q.tier !== null && q.tier !== undefined) ? "T" + q.tier : "",
              q.track || ""
            ].filter(Boolean).join(" ");
            left.appendChild(el("span", "mono muted", flags));
            if (q.brief) left.appendChild(el("span", "trunc muted", q.brief));

            const right = el("div", "right");
            if (!latest.read_only) {
              const keyPayload = {
                issue: q.issue,
                phase: q.phase,
                plan_review: !!q.plan_review,
                warm: !!q.warm,
                fix: !!q.fix
              };
              const up = el("button", "btn mono", "↑");
              up.disabled = !canWrite || idx === 0;
              up.onclick = () => runAction({ action: "queue_move", delta: -1, ...keyPayload });
              const dn = el("button", "btn mono", "↓");
              dn.disabled = !canWrite || idx === queue.length - 1;
              dn.onclick = () => runAction({ action: "queue_move", delta: 1, ...keyPayload });
              const rm = el("button", "btn btn-danger mono", "✕");
              rm.disabled = !canWrite;
              rm.onclick = () => runAction({ action: "queue_drop", ...keyPayload });
              right.appendChild(up);
              right.appendChild(dn);
              right.appendChild(rm);
            }
            row.appendChild(left);
            row.appendChild(right);
            qBox.appendChild(row);
          });
        }

        // Footer
        const foot = document.getElementById("footer-status");
        foot.textContent = "";
        const gates = latest.gates || [];
        const gSpan = el("span", "", gates.length
          ? "Red gates (" + gates.length + "): " + gates.map(g => g.gate).join(", ")
          : "Gates: all green");
        if (gates.length) gSpan.style.color = "var(--err)";
        foot.appendChild(gSpan);
        const ovs = latest.overlaps || [];
        if (ovs.length) {
          const oSpan = el("span", "mono", "Overlaps (" + ovs.length + "): " + ovs.map(o => (o.paths || [])[0] || (o.a + "/" + o.b)).join(", "));
          oSpan.style.color = "var(--warn)";
          foot.appendChild(oSpan);
        }
        document.getElementById("cmd-echo").textContent = statusLine;
      }

      document.getElementById("btn-refresh").onclick = () => fetchState(true);
      document.getElementById("btn-drain").onclick = () => runAction({ action: "drain" });
      document.getElementById("btn-autopilot").onclick = () => runAction({ action: "autopilot" });

      fetchState(false);
      setInterval(() => {
        if (document.visibilityState !== "visible") return;
        if (latest && latest.auth_all && !unlocked) return;
        fetchState(false);
      }, 5000);
    })();
  </script>
</body>
</html>
"""


class TowerUIServer(http.server.ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(
        self,
        server_address: tuple[str, int],
        *,
        root: Path,
        bind_host: str,
        is_loopback: bool,
        is_ipv6: bool,
        is_wildcard: bool,
        remote: bool = False,
        read_only: bool = False,
        auth_all: bool = False,
        token: str | None = None,
        token_env: str = "TOWER_UI_TOKEN",
        cache_seconds: float = DEFAULT_CACHE_SECONDS,
        allowed_extra_hosts: tuple[str, ...] = (),
    ) -> None:
        self.address_family = socket.AF_INET6 if is_ipv6 else socket.AF_INET
        self.root = root
        self.bind_host = bind_host
        self.is_loopback = is_loopback
        self.is_ipv6 = is_ipv6
        self.is_wildcard = is_wildcard
        self.remote = remote
        self.read_only = read_only
        self.auth_all = auth_all
        self.token = token
        self.token_env = token_env
        self.needs_token = (not read_only) or auth_all or (not is_loopback)
        self.cache_seconds = cache_seconds
        self._state_lock = threading.Lock()
        self._state_cache: dict[bool, tuple[dict[str, Any], float]] = {}
        self._remote_at: float = 0.0
        self._remote_preserve: dict[str, Any] = {}
        self._action_lock = threading.Lock()
        self._auth_lock = threading.Lock()
        self._auth_failures_by_ip: dict[str, list[float]] = {}
        self._req_sem = threading.BoundedSemaphore(MAX_CONCURRENT_REQUESTS)
        super().__init__(server_address, _Handler)
        self.bound_port = int(self.server_address[1])
        self.allowed_hosts = _build_allowed_hosts(
            bind_host, self.bound_port, is_loopback, is_wildcard, allowed_extra_hosts
        )

    def invalidate_cache(self) -> None:
        with self._state_lock:
            self._state_cache.clear()

    def get_state(self, *, force_refresh: bool = False, redact_screen: bool = False) -> dict[str, Any]:
        with self._state_lock:
            now = time.monotonic()
            cached = self._state_cache.get(redact_screen)
            min_refresh = min(MIN_LOCAL_REFRESH_SECONDS, self.cache_seconds)
            if cached is not None:
                snap_cached, built_at = cached
                age = now - built_at
                if not force_refresh and age < self.cache_seconds:
                    return snap_cached
                if force_refresh and age < min_refresh:
                    return snap_cached
            do_remote = False
            if self.remote:
                remote_age = now - self._remote_at
                if self._remote_at == 0.0 or remote_age >= MIN_REMOTE_COOLDOWN_SECONDS:
                    do_remote = True
            remote_out: dict[str, Any] | None = {} if do_remote else None
            snap = build_ui_state(
                self.root,
                remote=do_remote,
                read_only=self.read_only,
                auth_all=self.auth_all,
                needs_token=self.needs_token,
                is_loopback=self.is_loopback,
                redact_screen=redact_screen,
                preserved_remote=self._remote_preserve if (self.remote and not do_remote) else None,
                remote_out=remote_out,
            )
            now_done = time.monotonic()
            self._state_cache[redact_screen] = (snap, now_done)
            if do_remote and remote_out is not None:
                self._remote_preserve = remote_out
                self._remote_at = now_done
            return snap

    def is_valid_bearer(self, auth_header: str | None) -> bool:
        """Pure side-effect-free check (never modifies failure counters)."""
        if not self.needs_token or not self.token or not auth_header:
            return False
        scheme, _, supplied = auth_header.partition(" ")
        return scheme.lower() == "bearer" and bool(supplied) and hmac.compare_digest(supplied, self.token)

    def check_bearer(self, auth_header: str | None, client_ip: str) -> tuple[bool, int]:
        """Validate Authorization: Bearer <token>; per-client throttling on bad credentials only."""
        if not self.needs_token or not self.token:
            return False, 403
        if not auth_header or not auth_header.strip():
            # Headerless requests return 401 without consuming the client's brute-force budget
            return False, 401
        now = time.monotonic()
        with self._auth_lock:
            recent = [t for t in self._auth_failures_by_ip.get(client_ip, []) if now - t < AUTH_WINDOW_SECONDS]
            if len(recent) >= AUTH_MAX_FAILURES:
                self._auth_failures_by_ip[client_ip] = recent
                return False, 429
            scheme, _, supplied = auth_header.partition(" ")
            if scheme.lower() == "bearer" and supplied and hmac.compare_digest(supplied, self.token):
                self._auth_failures_by_ip.pop(client_ip, None)
                return True, 200
            recent.append(now)
            self._auth_failures_by_ip[client_ip] = recent
            if len(self._auth_failures_by_ip) > AUTH_MAX_TRACKED_CLIENTS:
                oldest_ip = min(
                    self._auth_failures_by_ip,
                    key=lambda ip: self._auth_failures_by_ip[ip][-1] if self._auth_failures_by_ip[ip] else 0.0,
                )
                self._auth_failures_by_ip.pop(oldest_ip, None)
            return False, 401


class _Handler(http.server.BaseHTTPRequestHandler):
    server: TowerUIServer
    protocol_version = "HTTP/1.1"
    timeout = SOCKET_TIMEOUT_SECONDS

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        return  # stay quiet; never log tokens or noisy polling lines

    def handle(self) -> None:
        if not self.server._req_sem.acquire(blocking=False):
            try:
                body = _json_bytes({"ok": False, "error": "server busy"})
                resp = (
                    b"HTTP/1.1 503 Service Unavailable\r\n"
                    b"X-Content-Type-Options: nosniff\r\n"
                    b"X-Frame-Options: DENY\r\n"
                    b"Referrer-Policy: no-referrer\r\n"
                    b"Cache-Control: no-store\r\n"
                    b"Content-Type: application/json; charset=utf-8\r\n"
                    + f"Content-Length: {len(body)}\r\nConnection: close\r\n\r\n".encode("ascii")
                    + body
                )
                self.connection.sendall(resp)
            except OSError:
                pass
            return
        try:
            super().handle()
        finally:
            self.server._req_sem.release()

    def _is_head(self) -> bool:
        return getattr(self, "command", "") == "HEAD"

    def _client_ip(self) -> str:
        addr = getattr(self, "client_address", None)
        return str(addr[0]) if addr else "unknown"

    def _sec_headers(self, *, is_html: bool = False) -> None:
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cache-Control", "no-store")
        if is_html:
            self.send_header("Content-Security-Policy", _CSP_HTML)

    def _send_bytes(self, code: int, body: bytes, content_type: str, *,
                    is_html: bool = False, extra_headers: dict[str, str] | None = None,
                    head_only: bool | None = None) -> None:
        omit_body = self._is_head() if head_only is None else head_only
        self.close_connection = True
        self.send_response(code)
        self._sec_headers(is_html=is_html)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        if extra_headers:
            for k, v in extra_headers.items():
                self.send_header(k, v)
        self.end_headers()
        if not omit_body:
            self.wfile.write(body)

    def _send_json(self, code: int, payload: Any, *,
                   extra_headers: dict[str, str] | None = None,
                   head_only: bool | None = None) -> None:
        self._send_bytes(
            code,
            _json_bytes(payload),
            "application/json; charset=utf-8",
            extra_headers=extra_headers,
            head_only=head_only,
        )

    def send_error(self, code: int, message: str | None = None, explain: str | None = None) -> None:
        self._send_json(code, {"ok": False, "error": message or f"HTTP {code}"}, head_only=self._is_head())

    def _check_host(self) -> tuple[str, int] | None:
        hosts = self.headers.get_all("Host") or []
        if len(hosts) != 1:
            self._send_json(400, {"ok": False, "error": "missing or duplicate Host header"})
            return None
        hp = _parse_host_port(hosts[0].strip(), 80)
        if hp is None:
            self._send_json(400, {"ok": False, "error": "invalid Host header"})
            return None
        if hp not in self.server.allowed_hosts:
            self._send_json(403, {"ok": False, "error": "disallowed Host header"})
            return None
        return hp

    def _check_post_csrf(self, host_port: tuple[str, int]) -> bool:
        sfs_all = self.headers.get_all("Sec-Fetch-Site") or []
        if len(sfs_all) > 1:
            self._send_json(403, {"ok": False, "error": "multiple Sec-Fetch-Site headers rejected"})
            return False
        if sfs_all and sfs_all[0].strip().lower() != "same-origin":
            self._send_json(403, {"ok": False, "error": "cross-site request rejected"})
            return False
        origins = self.headers.get_all("Origin") or []
        if len(origins) > 1:
            self._send_json(403, {"ok": False, "error": "multiple Origin headers rejected"})
            return False
        if origins:
            orig_hp = _parse_origin(origins[0].strip())
            if orig_hp is None or orig_hp != host_port:
                self._send_json(403, {"ok": False, "error": "cross-origin request rejected"})
                return False
        return True

    def _read_post_body(self, *, allow_empty: bool = False) -> tuple[bytes | None, bool]:
        if self.headers.get("Transfer-Encoding") is not None:
            self._send_json(400, {"ok": False, "error": "Transfer-Encoding is not supported"})
            return None, False
        cl_values = self.headers.get_all("Content-Length") or []
        if len(cl_values) == 0:
            self._send_json(411, {"ok": False, "error": "Content-Length required"})
            return None, False
        if len(cl_values) > 1:
            self._send_json(400, {"ok": False, "error": "duplicate Content-Length"})
            return None, False
        raw_cl = cl_values[0].strip()
        if not _is_ascii_digits(raw_cl):
            self._send_json(400, {"ok": False, "error": "invalid Content-Length"})
            return None, False
        length = int(raw_cl)
        if length > MAX_BODY_BYTES:
            self._send_json(413, {"ok": False, "error": "request body too large"})
            return None, False
        if length == 0:
            if allow_empty:
                return b"", True
            self._send_json(400, {"ok": False, "error": "empty JSON body"})
            return None, False
        ct = (self.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
        if ct != "application/json":
            self._send_json(415, {"ok": False, "error": "Content-Type must be application/json"})
            return None, False
        body = self.rfile.read(length)
        if len(body) != length:
            self._send_json(400, {"ok": False, "error": "incomplete request body"})
            return None, False
        return body, True

    def _dispatch_request(self, method: str) -> None:
        try:
            host_port = self._check_host()
            if host_port is None:
                return
            parsed = urllib.parse.urlsplit(self.path)
            path = parsed.path
            query = urllib.parse.parse_qs(parsed.query, keep_blank_values=True)
            client_ip = self._client_ip()

            if method in ("GET", "HEAD"):
                if path == "/":
                    self._send_bytes(
                        200,
                        _HTML_PAGE.encode("utf-8"),
                        "text/html; charset=utf-8",
                        is_html=True,
                    )
                    return
                if path == "/api/state":
                    authed = False
                    if self.server.auth_all:
                        ok, code = self.server.check_bearer(self.headers.get("Authorization"), client_ip)
                        if not ok:
                            extra = {"Retry-After": str(int(AUTH_WINDOW_SECONDS))} if code == 429 else None
                            self._send_json(code, {"ok": False, "error": "authentication required"},
                                            extra_headers=extra)
                            return
                        authed = True
                    else:
                        authed = self.server.is_valid_bearer(self.headers.get("Authorization"))
                    redact_screen = (not self.server.is_loopback) and (not authed)
                    force = query.get("refresh", ["0"])[0] == "1"
                    snap = self.server.get_state(force_refresh=force, redact_screen=redact_screen)
                    self._send_json(200, snap)
                    return
                if path == "/api/log":
                    if (not self.server.is_loopback) or self.server.auth_all:
                        ok, code = self.server.check_bearer(self.headers.get("Authorization"), client_ip)
                        if not ok:
                            extra = {"Retry-After": str(int(AUTH_WINDOW_SECONDS))} if code == 429 else None
                            self._send_json(code, {"ok": False, "error": "authentication required for logs"},
                                            extra_headers=extra)
                            return
                    branch_vals = query.get("branch", [])
                    branch = _valid_branch_syntax(branch_vals[0]) if len(branch_vals) == 1 else None
                    if branch is None:
                        self._send_json(400, {"ok": False, "error": "missing or invalid branch"})
                        return
                    lines_vals = query.get("lines", ["40"])
                    if len(lines_vals) != 1 or not _is_ascii_digits(lines_vals[0]):
                        self._send_json(400, {"ok": False, "error": "invalid lines parameter"})
                        return
                    lines = int(lines_vals[0])
                    if lines < 1 or lines > 200:
                        self._send_json(400, {"ok": False, "error": "lines must be 1..200"})
                        return
                    rec = next((r for r in _dispatch.records(self.server.root)
                                if r.get("branch") == branch), None)
                    if rec is None:
                        self._send_json(404, {"ok": False, "error": "no dispatched record for branch"})
                        return
                    text, mins = _dispatch.last_output(rec, lines)
                    self._send_json(200, {
                        "branch": branch,
                        "state": rec.get("state"),
                        "phase": rec.get("phase"),
                        "issue": rec.get("issue"),
                        "model": rec.get("model"),
                        "minutes_ago": mins,
                        "text": _tail_utf8(text or "", MAX_LOG_BYTES),
                    })
                    return
                self._send_json(404, {"ok": False, "error": "not found"})
                return

            if method == "POST":
                if not self._check_post_csrf(host_port):
                    return
                if path == "/api/auth/check":
                    if not self.server.needs_token:
                        self._send_json(403, {"ok": False, "error": "read-only mode (no token enabled)"})
                        return
                    body, ok_body = self._read_post_body(allow_empty=True)
                    if not ok_body or body is None:
                        return
                    if body:
                        try:
                            parsed_body = json.loads(body.decode("utf-8"))
                        except (UnicodeDecodeError, ValueError):
                            self._send_json(400, {"ok": False, "error": "invalid JSON"})
                            return
                        if not isinstance(parsed_body, dict):
                            self._send_json(400, {"ok": False, "error": "JSON body must be an object"})
                            return
                    ok_auth, code = self.server.check_bearer(self.headers.get("Authorization"), client_ip)
                    if not ok_auth:
                        extra = {"Retry-After": str(int(AUTH_WINDOW_SECONDS))} if code == 429 else None
                        self._send_json(code, {"ok": False, "error": "invalid token"}, extra_headers=extra)
                        return
                    self._send_json(200, {"ok": True})
                    return

                if path == "/api/action":
                    if self.server.read_only:
                        self._send_json(403, {"ok": False, "error": "server is in read-only mode"})
                        return
                    ok_auth, code = self.server.check_bearer(self.headers.get("Authorization"), client_ip)
                    if not ok_auth:
                        extra = {"Retry-After": str(int(AUTH_WINDOW_SECONDS))} if code == 429 else None
                        self._send_json(code, {"ok": False, "error": "authentication required"},
                                        extra_headers=extra)
                        return
                    body, ok_body = self._read_post_body(allow_empty=False)
                    if not ok_body or body is None:
                        return
                    try:
                        payload = json.loads(body.decode("utf-8"))
                    except (UnicodeDecodeError, ValueError):
                        self._send_json(400, {"ok": False, "error": "invalid JSON"})
                        return
                    sub_argv, timeout, why = _build_action_argv(self.server.root, payload)
                    if why is not None or sub_argv is None:
                        self._send_json(400, {"ok": False, "error": why or "invalid action"})
                        return
                    if not self.server._action_lock.acquire(blocking=False):
                        self._send_json(409, {"ok": False, "error": "another action is already running"})
                        return
                    try:
                        strip_vars = tuple({self.server.token_env, "TOWER_UI_TOKEN"})
                        status_code, result = _run_dispatch_action(
                            self.server.root, sub_argv, timeout, strip_env_vars=strip_vars
                        )
                    finally:
                        self.server.invalidate_cache()
                        self.server._action_lock.release()
                    self._send_json(status_code, result)
                    return

                self._send_json(404, {"ok": False, "error": "not found"})
                return

            self._send_json(405, {"ok": False, "error": f"method {method} not allowed"},
                            extra_headers={"Allow": "GET, HEAD, POST"})
        except Exception:
            try:
                self._send_json(500, {"ok": False, "error": "internal server error"})
            except OSError:
                pass

    def __getattr__(self, name: str) -> Any:
        if name.startswith("do_"):
            method = name[3:]
            return lambda: self._dispatch_request(method)
        raise AttributeError(name)


def _resolve_git_root(raw_root: str) -> Path | None:
    candidate = Path(raw_root).resolve()
    if not candidate.is_dir():
        return None
    r = subprocess.run(
        ["git", "-C", str(candidate), "rev-parse", "--show-toplevel"],
        capture_output=True, text=True, encoding="utf-8", errors="surrogateescape",
        env=process_git.git_environment(),
    )
    if r.returncode != 0 or not r.stdout.strip():
        return None
    return Path(r.stdout.strip()).resolve()


def create_server(
    root: Path,
    *,
    host: str = DEFAULT_HOST,
    port: int = DEFAULT_PORT,
    cache_seconds: float = DEFAULT_CACHE_SECONDS,
    remote: bool = False,
    read_only: bool = False,
    auth_all: bool = False,
    token: str | None = None,
    token_env: str = "TOWER_UI_TOKEN",
    allowed_extra_hosts: tuple[str, ...] = (),
) -> tuple[TowerUIServer, str | None]:
    norm_host, is_loopback, is_ipv6, is_wildcard = _parse_bind_host(host)
    if not isinstance(port, int) or isinstance(port, bool) or port < 0 or port > 65535:
        raise ValueError(f"--port must be 0..65535, got {port!r}")
    if not math.isfinite(cache_seconds) or cache_seconds < 0:
        raise ValueError(f"--cache-seconds must be finite >= 0, got {cache_seconds!r}")
    needs_token = (not read_only) or auth_all or (not is_loopback)
    active_token: str | None = None
    generated_token: str | None = None
    if needs_token:
        if token is not None:
            active_token = _validate_token_value(token)
        else:
            active_token = secrets.token_urlsafe(24)
            generated_token = active_token
    srv = TowerUIServer(
        (norm_host, port),
        root=root,
        bind_host=norm_host,
        is_loopback=is_loopback,
        is_ipv6=is_ipv6,
        is_wildcard=is_wildcard,
        remote=remote,
        read_only=read_only,
        auth_all=auth_all,
        token=active_token,
        token_env=token_env,
        cache_seconds=cache_seconds,
        allowed_extra_hosts=allowed_extra_hosts,
    )
    return srv, generated_token


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="tower_ui.py", description=__doc__.split("\n\n")[0])
    p.add_argument("--root", default=".", help="repository path (default: current directory)")
    p.add_argument("--host", default=DEFAULT_HOST, help=f"bind address (default: {DEFAULT_HOST})")
    p.add_argument("--port", type=int, default=DEFAULT_PORT, help=f"port (0 for ephemeral; default: {DEFAULT_PORT})")
    p.add_argument("--cache-seconds", type=float, default=DEFAULT_CACHE_SECONDS,
                   help=f"state cache TTL in seconds (default: {DEFAULT_CACHE_SECONDS})")
    p.add_argument("--remote", action="store_true", help="include tower.py --remote data (cooldown >= 15s)")
    p.add_argument("--read-only", action="store_true", help="disable all write operations")
    p.add_argument("--auth-all", action="store_true", help="require Bearer token on /api/state too")
    p.add_argument("--token-env", default="TOWER_UI_TOKEN",
                   help="environment variable holding the Bearer token (default: TOWER_UI_TOKEN)")
    p.add_argument("--allowed-host", dest="allowed_hosts", action="append", default=[], metavar="HOST[:PORT]",
                   help="additional allowed Host header value (repeatable, e.g. Tailscale/LAN hostname)")
    a = p.parse_args(argv)

    root = _resolve_git_root(a.root)
    if root is None:
        print(f"tower_ui: not a git repository: {a.root}", file=sys.stderr)
        return 2

    env_token: str | None = os.environ[a.token_env] if a.token_env in os.environ else None
    try:
        srv, generated = create_server(
            root,
            host=a.host,
            port=a.port,
            cache_seconds=a.cache_seconds,
            remote=a.remote,
            read_only=a.read_only,
            auth_all=a.auth_all,
            token=env_token,
            token_env=a.token_env,
            allowed_extra_hosts=tuple(a.allowed_hosts),
        )
    except (ValueError, OSError) as exc:
        print(f"tower_ui: failed to start — {exc}", file=sys.stderr)
        return 2

    urls = _startup_urls(srv.bind_host, srv.bound_port, srv.is_ipv6, srv.is_wildcard)
    mode = "read-only" if srv.read_only else "read-only until unlocked"
    print(f"tower_ui: serving {root.name} on {', '.join(urls)} ({mode})", flush=True)
    if not srv.is_loopback:
        print("tower_ui: note — HTTP has no TLS; expose only on a trusted private LAN or SSH/WireGuard tunnel",
              file=sys.stderr, flush=True)
    if generated is not None:
        print(f"tower_ui: session token: {generated}", flush=True)
    elif srv.needs_token:
        print(f"tower_ui: using token from ${a.token_env}", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
