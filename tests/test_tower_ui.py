"""Tests for scripts/process/tower_ui.py — minimalist single-repo LAN web view."""
from __future__ import annotations

import http.client
import importlib.util
import json
import os
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest


def _git(cwd: Path, *args: str) -> subprocess.CompletedProcess:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(
        GIT_AUTHOR_NAME="t",
        GIT_AUTHOR_EMAIL="t@t",
        GIT_COMMITTER_NAME="t",
        GIT_COMMITTER_EMAIL="t@t",
    )
    return subprocess.run(["git", *args], cwd=cwd, env=env, capture_output=True, text=True, check=True)


def _repo(out: Path) -> None:
    _git(out, "init", "-q", "-b", "main")
    _git(out, "add", ".")
    _git(out, "commit", "-q", "-m", "init")


def _load_ui(out: Path, name: str = "tower_ui_under_test"):
    script = out / "scripts/process/tower_ui.py"
    spec = importlib.util.spec_from_file_location(name, script)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _start_server(mod, root: Path, **kwargs):
    srv, generated = mod.create_server(root, port=0, **kwargs)
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    return srv, generated, th


def _stop_server(srv, th) -> None:
    srv.shutdown()
    srv.server_close()
    th.join(timeout=3.0)


def _raw_http(host: str, port: int, request_bytes: bytes) -> tuple[int, dict[str, str], bytes]:
    with socket.create_connection((host, port), timeout=5.0) as s:
        s.sendall(request_bytes)
        chunks = []
        while True:
            data = s.recv(65536)
            if not data:
                break
            chunks.append(data)
    raw = b"".join(chunks)
    head, _, body = raw.partition(b"\r\n\r\n")
    lines = head.decode("latin-1").split("\r\n")
    status = int(lines[0].split(" ", 2)[1])
    headers: dict[str, str] = {}
    for ln in lines[1:]:
        if ":" in ln:
            k, v = ln.split(":", 1)
            headers[k.strip().lower()] = v.strip()
    return status, headers, body


def _req(port: int, method: str, path: str, *, body: bytes | None = None,
         headers: dict[str, str] | None = None, host_hdr: str | None = None):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5.0)
    hdrs = dict(headers or {})
    if host_hdr is not None:
        hdrs["Host"] = host_hdr
    try:
        conn.request(method, path, body=body, headers=hdrs)
        resp = conn.getresponse()
        data = resp.read()
        return resp.status, {k.lower(): v for k, v in resp.getheaders()}, data
    finally:
        conn.close()


def test_tower_ui_html_security_headers_and_no_cdn(render, tmp_path):
    """GET / serves self-contained offline HTML with strict CSP, no CDN, and headers on errors."""
    out = render(tmp_path / "repo", {"project_name": "ui", "modules": {}})
    _repo(out)
    mod = _load_ui(out, "tower_ui_html")
    srv, tok, th = _start_server(mod, out, host="127.0.0.1")
    try:
        assert tok and len(tok) >= 24
        code, hdrs, body = _req(srv.bound_port, "GET", "/")
        assert code == 200
        html = body.decode("utf-8")
        assert "http://" not in html and "https://" not in html  # zero external CDNs
        assert "innerHTML" not in html
        assert tok not in html  # token never embedded in HTML
        assert hdrs["x-content-type-options"] == "nosniff"
        assert hdrs["x-frame-options"] == "DENY"
        assert hdrs["referrer-policy"] == "no-referrer"
        assert hdrs["cache-control"] == "no-store"
        assert "default-src 'none'" in hdrs["content-security-policy"]

        # 404 and 405 also carry security headers
        c404, h404, _ = _req(srv.bound_port, "GET", "/nope")
        assert c404 == 404 and h404["x-frame-options"] == "DENY"
        c405, h405, _ = _req(srv.bound_port, "DELETE", "/api/state")
        assert c405 == 405 and h405["x-content-type-options"] == "nosniff"
    finally:
        _stop_server(srv, th)


def test_tower_ui_host_csrf_framing_and_ipv6_parsers(render, tmp_path):
    """DNS rebinding Host rejection, IPv6 bracket matching, Origin: null, Sec-Fetch-Site, and body framing."""
    out = render(tmp_path / "repo", {"project_name": "sec", "modules": {}})
    _repo(out)
    mod = _load_ui(out, "tower_ui_sec")

    # Parser unit checks (IPv6 brackets, default ports, Origin: null, localhost)
    assert mod._parse_bind_host("localhost") == ("127.0.0.1", True, False, False)
    assert mod._parse_bind_host("::1") == ("::1", True, True, False)
    assert mod._parse_host_port("[::1]:8765", 80) == ("::1", 8765)
    assert mod._parse_origin("http://[::1]:8765") == ("::1", 8765)
    assert mod._parse_origin("http://[::1]") == ("::1", 80)
    assert mod._parse_origin("null") is None
    assert mod._parse_origin("http://127.0.0.1:8765/path") is None
    assert mod._parse_origin("http://user@127.0.0.1:8765") is None
    assert mod._format_url("::1", 8765, True) == "http://[::1]:8765/"
    with pytest.raises(ValueError):
        mod._parse_bind_host("bad host")

    srv, tok, th = _start_server(mod, out, host="127.0.0.1")
    port = srv.bound_port
    try:
        # DNS rebinding Host header rejected on both GET and POST
        st_get, _, _ = _raw_http(
            "127.0.0.1", port,
            f"GET /api/state HTTP/1.1\r\nHost: evil.rebind.test:{port}\r\nConnection: close\r\n\r\n".encode(),
        )
        assert st_get == 403

        # Origin: null and Sec-Fetch-Site: same-site / cross-site rejected on POST
        auth_h = {"Authorization": f"Bearer {tok}", "Content-Type": "application/json"}
        c1, _, _ = _req(port, "POST", "/api/auth/check", body=b"{}", headers={**auth_h, "Origin": "null"})
        assert c1 == 403
        c2, _, _ = _req(port, "POST", "/api/auth/check", body=b"{}", headers={**auth_h, "Sec-Fetch-Site": "same-site"})
        assert c2 == 403
        c3, _, _ = _req(port, "POST", "/api/auth/check", body=b"{}", headers={**auth_h, "Sec-Fetch-Site": "cross-site"})
        assert c3 == 403
        c4, _, _ = _req(
            port, "POST", "/api/auth/check", body=b"{}",
            headers={**auth_h, "Origin": f"http://127.0.0.1:{port}", "Sec-Fetch-Site": "same-origin"},
        )
        assert c4 == 200

        # Transfer-Encoding: chunked, missing Content-Length, negative Content-Length, oversize, bad Content-Type
        st_chunked, _, _ = _raw_http(
            "127.0.0.1", port,
            (
                f"POST /api/action HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\n"
                f"Authorization: Bearer {tok}\r\nContent-Type: application/json\r\n"
                "Transfer-Encoding: chunked\r\nConnection: close\r\n\r\n2\r\n{}\r\n0\r\n\r\n"
            ).encode(),
        )
        assert st_chunked == 400

        st_nocl, _, _ = _raw_http(
            "127.0.0.1", port,
            (
                f"POST /api/action HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\n"
                f"Authorization: Bearer {tok}\r\nContent-Type: application/json\r\n"
                "Connection: close\r\n\r\n"
            ).encode(),
        )
        assert st_nocl == 411

        st_neg, _, _ = _raw_http(
            "127.0.0.1", port,
            (
                f"POST /api/action HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\n"
                f"Authorization: Bearer {tok}\r\nContent-Type: application/json\r\n"
                "Content-Length: -5\r\nConnection: close\r\n\r\n"
            ).encode(),
        )
        assert st_neg == 400

        st_big, _, _ = _raw_http(
            "127.0.0.1", port,
            (
                f"POST /api/action HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\n"
                f"Authorization: Bearer {tok}\r\nContent-Type: application/json\r\n"
                "Content-Length: 99999\r\nConnection: close\r\n\r\n"
            ).encode(),
        )
        assert st_big == 413

        c_ct, _, _ = _req(
            port, "POST", "/api/action", body=b'{"action":"drain"}',
            headers={"Authorization": f"Bearer {tok}", "Content-Type": "text/plain"},
        )
        assert c_ct == 415
    finally:
        _stop_server(srv, th)


def test_tower_ui_state_speckit_tasks_no_paths_and_log_bounds(render, tmp_path):
    """GET /api/state merges worktrees + Spec Kit tasks.md + unfenced checkboxes, strips local paths,
    never mutates corrupt queue.json, sanitizes surrogates, and bounds GET /api/log."""
    out = render(tmp_path / "repo", {"project_name": "stateui", "modules": {}})
    _repo(out)

    # Create a feature worktree with both .process-work/plans and specs/*/tasks.md
    wt = tmp_path / "wt-42"
    _git(out, "worktree", "add", "-q", "-b", "42-feature", str(wt), "main")
    pdir = wt / ".process-work/plans"
    pdir.mkdir(parents=True, exist_ok=True)
    (pdir / "2026-11-29-feature.md").write_text(
        "# Plan\n- **Tier:** 2\n- **Issue:** #42\n\n"
        "- [x] Done task\n- [ ] Open task\n```md\n- [ ] Fenced fake task\n```\n",
        encoding="utf-8",
    )
    sdir = wt / "specs/001-demo"
    sdir.mkdir(parents=True, exist_ok=True)
    (sdir / "plan.md").write_text("# Spec Plan\n- **Tier:** 2\n- **Issue:** #42\n", encoding="utf-8")
    (sdir / "tasks.md").write_text("- [x] Spec task done\n- [ ] Spec task open\n", encoding="utf-8")

    # Add a dispatched record with >20 KiB log to test tail truncation + branch allowlist
    rdir = out / ".git/process-dispatch"
    rdir.mkdir(parents=True, exist_ok=True)
    logf = rdir / "42.log"
    logf.write_text(("A" * 100 + "\n") * 250 + "FINAL_TAIL_MARKER\n", encoding="utf-8")
    (rdir / "42-feature.json").write_text(json.dumps({
        "branch": "42-feature", "issue": 42, "phase": "execute", "model": "claude-sonnet-4-6",
        "pid": 999999, "pid_start": "1", "started": int(time.time()),
        "worktree": str(wt), "log": str(logf),
    }), encoding="utf-8")

    # Corrupt queue.json must NOT be touched by GET /api/state
    qdir = rdir / "queue"
    qdir.mkdir(parents=True, exist_ok=True)
    qfile = qdir / "queue.json"
    qfile.write_text("not-json", encoding="utf-8")

    mod = _load_ui(out, "tower_ui_state")
    assert mod._json_bytes({"bad": "x\udcffy"})  # surrogate-safe JSON serialization

    srv, tok, th = _start_server(mod, out, host="127.0.0.1", cache_seconds=30.0)
    port = srv.bound_port
    try:
        code, _, body = _req(port, "GET", "/api/state")
        assert code == 200
        raw_txt = body.decode("utf-8")
        assert str(wt) not in raw_txt and str(logf) not in raw_txt  # no raw local paths leaked
        assert tok not in raw_txt
        data = json.loads(raw_txt)
        assert data["repo"] == "repo"
        item = next(i for i in data["items"] if i["branch"] == "42-feature")
        assert item["issue"] == 42 and item["tier"] == 2
        task_texts = [t["text"] for t in item["tasks"]]
        assert "Done task" in task_texts and "Open task" in task_texts
        assert "Spec task done" in task_texts and "Spec task open" in task_texts
        assert not any("Fenced fake task" in t for t in task_texts)
        assert item["tasks_done"] == 2 and item["tasks_total"] == 4
        # Corrupt queue.json untouched
        assert qfile.is_file() and qfile.read_text(encoding="utf-8") == "not-json"

        # /api/log returns tail-truncated output for known session, 404 for unknown, 400 for invalid
        c_ok, _, b_ok = _req(port, "GET", "/api/log?branch=42-feature&lines=200")
        assert c_ok == 200
        log_data = json.loads(b_ok)
        assert "FINAL_TAIL_MARKER" in log_data["text"]
        assert len(log_data["text"].encode("utf-8")) <= mod.MAX_LOG_BYTES

        c_404, _, _ = _req(port, "GET", "/api/log?branch=unknown-branch")
        assert c_404 == 404
        c_400, _, _ = _req(port, "GET", "/api/log?branch=../etc/passwd")
        assert c_400 == 400
        c_lines, _, _ = _req(port, "GET", "/api/log?branch=42-feature&lines=999")
        assert c_lines == 400
    finally:
        _stop_server(srv, th)


def test_tower_ui_actions_auth_throttle_and_readonly_lan(render, tmp_path):
    """Live write actions (queue_move, queue_drop, autopilot --dry-run, stop), say control-char
    rejection, auth throttling (429), --read-only (403), --auth-all (401), and LAN /api/log gate."""
    out = render(tmp_path / "repo", {"project_name": "act", "modules": {}})
    _repo(out)
    # Seed queue entries
    disp = [sys.executable, str(out / "scripts/process/dispatch.py"), "--root", str(out)]
    assert subprocess.run([*disp, "queue", "add", "--issue", "20", "--phase", "plan", "--tier", "2"],
                          capture_output=True).returncode == 0
    assert subprocess.run([*disp, "queue", "add", "--issue", "21", "--phase", "build", "--tier", "2"],
                          capture_output=True).returncode == 0
    # Seed a dead session record so stop works cleanly without killing anything
    rdir = out / ".git/process-dispatch"
    rdir.mkdir(parents=True, exist_ok=True)
    (rdir / "feat__dead.json").write_text(json.dumps({
        "branch": "feat/dead", "issue": 22, "phase": "execute", "model": "claude-sonnet-4-6",
        "pid": 999999, "pid_start": "1", "started": 1, "worktree": str(out),
    }), encoding="utf-8")

    mod = _load_ui(out, "tower_ui_actions")

    # Token validation rejects short / whitespace tokens
    with pytest.raises(ValueError):
        mod.create_server(out, host="127.0.0.1", port=0, token="short")
    with pytest.raises(ValueError):
        mod.create_server(out, host="127.0.0.1", port=0, token="token with spaces 123")

    token = "valid_test_token_123456"
    srv, gen, th = _start_server(mod, out, host="127.0.0.1", token=token)
    port = srv.bound_port
    assert gen is None
    try:
        auth_h = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}

        # Missing token -> 401
        c_unauth, _, _ = _req(port, "POST", "/api/action",
                              body=json.dumps({"action": "drain"}).encode(),
                              headers={"Content-Type": "application/json"})
        assert c_unauth == 401

        # say rejects terminal control characters (\x03, \x1b) and unknown branch
        c_ctrl, _, _ = _req(port, "POST", "/api/action",
                            body=json.dumps({"action": "say", "branch": "feat/dead", "text": "hi\x03"}).encode(),
                            headers=auth_h)
        assert c_ctrl == 400
        c_esc, _, _ = _req(port, "POST", "/api/action",
                           body=json.dumps({"action": "say", "branch": "feat/dead", "text": "\x1b[2J"}).encode(),
                           headers=auth_h)
        assert c_esc == 400
        # handoff rejected for non-codex execute session
        c_ho, _, _ = _req(port, "POST", "/api/action",
                          body=json.dumps({"action": "handoff", "branch": "feat/dead"}).encode(),
                          headers=auth_h)
        assert c_ho == 400

        # queue_move moves #21 (warm build) ahead of #20
        c_mv, _, b_mv = _req(
            port, "POST", "/api/action",
            body=json.dumps({"action": "queue_move", "issue": 21, "phase": "execute", "warm": True, "delta": -1}).encode(),
            headers=auth_h,
        )
        assert c_mv == 200 and json.loads(b_mv)["ok"] is True
        st = json.loads(_req(port, "GET", "/api/state")[2])
        assert [q["issue"] for q in st["queue"]] == [21, 20]

        # queue_drop removes #21
        c_dr, _, b_dr = _req(
            port, "POST", "/api/action",
            body=json.dumps({"action": "queue_drop", "issue": 21, "phase": "execute", "warm": True}).encode(),
            headers=auth_h,
        )
        assert c_dr == 200 and json.loads(b_dr)["ok"] is True
        st2 = json.loads(_req(port, "GET", "/api/state")[2])
        assert [q["issue"] for q in st2["queue"]] == [20]

        # autopilot --dry-run
        c_ap, _, b_ap = _req(
            port, "POST", "/api/action",
            body=json.dumps({"action": "autopilot", "dry_run": True}).encode(),
            headers=auth_h,
        )
        assert c_ap == 200 and json.loads(b_ap)["ok"] is True

        # stop removes dead session record cleanly
        c_st, _, b_st = _req(
            port, "POST", "/api/action",
            body=json.dumps({"action": "stop", "branch": "feat/dead"}).encode(),
            headers=auth_h,
        )
        assert c_st == 200 and json.loads(b_st)["ok"] is True
        assert not (rdir / "feat__dead.json").exists()

        # Auth failure throttling triggers 429 after > AUTH_MAX_FAILURES wrong attempts
        bad_h = {"Authorization": "Bearer wrong_token_value_999", "Content-Type": "application/json"}
        codes = [_req(port, "POST", "/api/auth/check", body=b"{}", headers=bad_h)[0]
                 for _ in range(mod.AUTH_MAX_FAILURES + 2)]
        assert 429 in codes
    finally:
        _stop_server(srv, th)

    # --read-only + --auth-all still generates a token so /api/auth/check works while /api/action is 403
    srv_ro, gen_ro, th_ro = _start_server(mod, out, host="127.0.0.1", read_only=True, auth_all=True)
    try:
        assert gen_ro is not None
        assert _req(srv_ro.bound_port, "GET", "/api/state")[0] == 401
        assert _req(srv_ro.bound_port, "GET", "/api/state",
                    headers={"Authorization": f"Bearer {gen_ro}"})[0] == 200
        assert _req(srv_ro.bound_port, "POST", "/api/auth/check", body=b"",
                    headers={"Authorization": f"Bearer {gen_ro}"})[0] == 200
        assert _req(srv_ro.bound_port, "POST", "/api/action", body=b'{"action":"drain"}',
                    headers={"Authorization": f"Bearer {gen_ro}", "Content-Type": "application/json"})[0] == 403
    finally:
        _stop_server(srv_ro, th_ro)

    # Non-loopback (wildcard 0.0.0.0) --read-only requires Bearer token on /api/log
    srv_lan, gen_lan, th_lan = _start_server(mod, out, host="0.0.0.0", read_only=True)
    try:
        assert gen_lan is not None
        assert _req(srv_lan.bound_port, "GET", "/api/log?branch=nope")[0] == 401
        assert _req(srv_lan.bound_port, "GET", "/api/log?branch=nope",
                    headers={"Authorization": f"Bearer {gen_lan}"})[0] == 404
    finally:
        _stop_server(srv_lan, th_lan)
