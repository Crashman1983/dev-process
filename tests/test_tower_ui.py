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


def _cold(code: int, body: bytes) -> bool:
    """v2.117: a cold /api/state answers 503 + Retry-After at once while the
    first build runs; these tests read the first snapshot, so they retry."""
    return code == 503 and b'"building": true' in body


def _raw_http(host: str, port: int, request_bytes: bytes) -> tuple[int, dict[str, str], bytes]:
    for _ in range(200):
        got = _raw_http_once(host, port, request_bytes)
        if not (b"/api/state" in request_bytes and _cold(got[0], got[2])):
            return got
        time.sleep(0.05)
    return got


def _raw_http_once(host: str, port: int, request_bytes: bytes) -> tuple[int, dict[str, str], bytes]:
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
    for _ in range(200):
        got = _req_once(port, method, path, body=body, headers=headers, host_hdr=host_hdr)
        if not (path.startswith("/api/state") and _cold(got[0], got[2])):
            return got
        time.sleep(0.05)
    return got


def _req_once(port: int, method: str, path: str, *, body: bytes | None = None,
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
    out = render(tmp_path / "repo", {"project_name": "ui", "modules": {"tower_ui": True}})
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
    out = render(tmp_path / "repo", {"project_name": "sec", "modules": {"tower_ui": True}})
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
    out = render(tmp_path / "repo", {"project_name": "stateui", "modules": {"tower_ui": True}})
    _repo(out)

    # Create a feature worktree with both .process-work/plans and specs/*/tasks.md
    wt = tmp_path / "wt-42"
    _git(out, "worktree", "add", "-q", "-b", "42-feature", str(wt), "main")
    pdir = wt / ".process-work/plans"
    pdir.mkdir(parents=True, exist_ok=True)
    (pdir / "2026-11-29-feature.md").write_text(
        "# Plan\ntier: 2\nissue: #42\n\n"
        "- [x] Done task\n- [ ] Open task\n```md\n- [ ] Fenced fake task\n```\n",
        encoding="utf-8",
    )
    sdir = wt / "specs/001-demo"
    sdir.mkdir(parents=True, exist_ok=True)
    (sdir / "plan.md").write_text("# Spec Plan\ntier: 2\nissue: #42\n", encoding="utf-8")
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
    out = render(tmp_path / "repo", {"project_name": "act", "modules": {"tower_ui": True}})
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


def test_tower_ui_regressions_review_and_refutation(render, tmp_path, monkeypatch):
    """Regression suite covering symlink containment, worker-keyed reports/holds + note,
    stale-worker status, Windows backslash Spec Kit paths, non-ASCII digits, duplicate
    Sec-Fetch-Site, HEAD error bodies, TRACE 405, 127.0.0.2 loopback bind, --auth-all
    headerless polling non-lockout, LAN screen redaction, cache/remote preserve, live
    drain, 409 contention, 504 timeout JSON, and TOKEN env stripping."""
    out = render(tmp_path / "repo", {"project_name": "reg", "modules": {"tower_ui": True}})
    _repo(out)
    wt = tmp_path / "wt-77"
    _git(out, "worktree", "add", "-q", "-b", "feat/77", str(wt), "main")

    # Symlink escape in .process-work/plans must be ignored by tower.plans/questions & /api/state
    secret_file = tmp_path / "outside_secret.md"
    secret_file.write_text(
        "# Secret\ntier: 2\nissue: #77\n"
        "DECISION NEEDED 2026-11-29 alice: Should we leak SUPERSECRET_TOKEN_XYZ?\n",
        encoding="utf-8",
    )
    pdir = wt / ".process-work/plans"
    pdir.mkdir(parents=True, exist_ok=True)
    (pdir / "2026-11-29-escape.md").symlink_to(secret_file)

    # Steward-written report via real report.py (branch=main, worker=feat/77, note=...) must bind to feat/77, not main
    rep_run = subprocess.run(
        [sys.executable, str(out / "scripts/process/report.py"), "blocked",
         "--class", "other", "--worker", "feat/77", "--note", "REAL_REPORT_NOTE_77"],
        cwd=out, capture_output=True, text=True, check=True,
    )
    assert rep_run.returncode == 0

    mod = _load_ui(out, "tower_ui_regressions")

    # Unit checks: Windows backslash Spec Kit path normalization, stale-worker, dead-worker, non-ASCII digits
    sdir = wt / "specs/002-win"
    sdir.mkdir(parents=True, exist_ok=True)
    (sdir / "plan.md").write_text("# Win Spec\ntier: 2\nissue: #77\n", encoding="utf-8")
    (sdir / "tasks.md").write_text("- [x] Win done\n- [ ] Win open\n", encoding="utf-8")
    monkeypatch.setattr(mod._tower, "plans", lambda _w: [{"path": r"specs\002-win\plan.md", "tier": 2, "issue": "#77"}])
    plans_norm, tasks_norm, scope_issue = mod._worktree_plans_and_tasks(wt, "feat/77")
    assert scope_issue == 77
    assert plans_norm[0]["path"] == "specs/002-win/plan.md"
    assert [t["text"] for t in tasks_norm] == ["Win done", "Win open"]
    monkeypatch.undo()

    assert mod._issue_int("²") is None
    assert mod._parse_origin("http://127.0.0.1:8765?") is None
    assert mod._parse_origin("http://127.0.0.1:8765#frag") is None
    assert mod._derive_status(None, None, [{"kind": "stale-worker", "because": "idle 90m"}], None) == ("stale", "idle 90m")
    assert mod._derive_status(None, None, [{"kind": "dead-worker", "because": "pid gone"}], None) == ("failed", "pid gone")
    assert mod._derive_status({"alive": True, "last_output": "SECRET_LINE"}, None, [], None, redact_screen=True)[1] != "SECRET_LINE"
    assert mod._derive_status({"prompt": "Allow rm -rf?"}, None, [], None, redact_screen=True)[1] != "Allow rm -rf?"
    assert mod._finding_matches_branch({"kind": "overlap", "what": "a and feat/77 both carry x"}, "feat/77")
    assert mod._finding_matches_branch({"kind": "question", "what": "plan [feat/77]"}, "feat/77")

    # Non-127.0.0.1 loopback bind (127.0.0.2) is in allowlist and accepts its own Host header
    assert ("127.0.0.2", 8765) in mod._build_allowed_hosts("127.0.0.2", 8765, True, False)
    try:
        srv2, _tok2, th2 = _start_server(mod, out, host="127.0.0.2", read_only=True)
    except OSError as exc:
        import errno
        if exc.errno != errno.EADDRNOTAVAIL:
            raise
    else:
        try:
            st2, _, _ = _raw_http(
                "127.0.0.2", srv2.bound_port,
                f"GET /api/state HTTP/1.1\r\nHost: 127.0.0.2:{srv2.bound_port}\r\nConnection: close\r\n\r\n".encode(),
            )
            assert st2 == 200
        finally:
            _stop_server(srv2, th2)

    # Server checks on 127.0.0.1
    token = "regression_valid_token_99"
    srv, _gen, th = _start_server(mod, out, host="127.0.0.1", token=token, cache_seconds=30.0)
    port = srv.bound_port
    try:
        # Symlink secret is never leaked; report binds to feat/77 with REAL_REPORT_NOTE_77, not main
        code, _, body = _req(port, "GET", "/api/state")
        assert code == 200
        raw = body.decode("utf-8")
        assert "SUPERSECRET_TOKEN_XYZ" not in raw
        st = json.loads(raw)
        assert not any(i["branch"] == "main" for i in st["items"])
        it77 = next(i for i in st["items"] if i["branch"] == "feat/77")
        assert it77["status"] == "blocked" and "REAL_REPORT_NOTE_77" in it77["note"]

        # Cache hit: second call does not invoke build_ui_state again
        calls = []
        orig_build = mod.build_ui_state
        monkeypatch.setattr(mod, "build_ui_state", lambda *a, **k: (calls.append(1), orig_build(*a, **k))[1])
        assert _req(port, "GET", "/api/state")[0] == 200
        assert calls == []
        monkeypatch.undo()

        # Non-ASCII superscript ² returns 400 (never 500)
        assert _req(port, "GET", "/api/log?branch=feat/77&lines=%C2%B2")[0] == 400
        st_cl2, _, _ = _raw_http(
            "127.0.0.1", port,
            (f"POST /api/auth/check HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\n"
             f"Authorization: Bearer {token}\r\nContent-Length: \xb2\r\nConnection: close\r\n\r\n").encode("latin-1"),
        )
        assert st_cl2 == 400

        # Duplicate Sec-Fetch-Site rejected (403)
        st_sfs, _, _ = _raw_http(
            "127.0.0.1", port,
            (f"POST /api/auth/check HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\n"
             f"Authorization: Bearer {token}\r\nSec-Fetch-Site: same-origin\r\n"
             f"Sec-Fetch-Site: cross-site\r\nContent-Length: 0\r\nConnection: close\r\n\r\n").encode(),
        )
        assert st_sfs == 403

        # HEAD error returns empty body; TRACE returns 405 with Allow
        st_hd, _, body_hd = _raw_http(
            "127.0.0.1", port,
            f"HEAD /api/state HTTP/1.1\r\nHost: evil.test:{port}\r\nConnection: close\r\n\r\n".encode(),
        )
        assert st_hd == 403 and body_hd == b""
        st_tr, hdr_tr, _ = _raw_http(
            "127.0.0.1", port,
            f"TRACE / HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nConnection: close\r\n\r\n".encode(),
        )
        assert st_tr == 405 and "GET" in hdr_tr.get("allow", "")

        # Live authenticated drain succeeds (200 ok=True) and strips TOWER_UI_TOKEN from child env
        monkeypatch.setenv("TOWER_UI_TOKEN", token)
        seen_envs: list[dict[str, str]] = []
        orig_popen = mod.subprocess.Popen

        def spy_popen(*a, **k):
            # the action's own child only: the background build runs commands too (v2.117)
            if "drain" in (a[0] if a else k.get("args") or []):
                seen_envs.append(dict(k.get("env") or {}))
            return orig_popen(*a, **k)

        monkeypatch.setattr(mod.subprocess, "Popen", spy_popen)
        auth_h = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
        c_dr, _, b_dr = _req(port, "POST", "/api/action", body=b'{"action":"drain"}', headers=auth_h)
        assert c_dr == 200 and json.loads(b_dr)["ok"] is True
        assert seen_envs and "TOWER_UI_TOKEN" not in seen_envs[0]
        monkeypatch.setattr(mod.subprocess, "Popen", orig_popen)

        # Remote cooldown preservation keeps previously fetched elsewhere & remote reports
        tbl = {"elsewhere": [], "remote_fetched": None, "reports": [], "questions": []}
        mod._apply_remote_preserve(tbl, {
            "remote_fetched": True,
            "elsewhere": [{"branch": "other/b"}],
            "remote_reports": [{"worker": "other/b", "state": "pushed", "host": "h2"}],
            "remote_questions": [{"plan": "p.md", "date": "2026-11-29", "question": "q", "remote": True}],
        })
        assert tbl["remote_fetched"] is True and tbl["elsewhere"] == [{"branch": "other/b"}]
        assert len(tbl["reports"]) == 1 and len(tbl["questions"]) == 1

        # 409 conflict when action lock is held
        assert srv._action_lock.acquire(blocking=False)
        try:
            c_409, _, _ = _req(port, "POST", "/api/action", body=b'{"action":"drain"}', headers=auth_h)
            assert c_409 == 409
        finally:
            srv._action_lock.release()

        # 504 timeout JSON includes "error" and terminates process group
        killed_pgs: list[int] = []
        monkeypatch.setattr(mod, "LONG_ACTION_TIMEOUT", 0.01)
        if hasattr(mod.os, "killpg"):
            monkeypatch.setattr(mod.os, "killpg", lambda pid, sig: killed_pgs.append(pid))
        monkeypatch.setattr(mod.subprocess, "Popen", lambda *a, **k: type("P", (), {
            "pid": 424242,
            "communicate": lambda self, timeout=None: (_ for _ in ()).throw(subprocess.TimeoutExpired("x", 0.01)),
            "kill": lambda self: None,
            "wait": lambda self, timeout=None: 0,
        })())
        c_504, _, b_504 = _req(port, "POST", "/api/action", body=b'{"action":"drain"}', headers=auth_h)
        assert c_504 == 504 and "timed out" in json.loads(b_504)["error"]
        if hasattr(mod.os, "killpg"):
            assert 424242 in killed_pgs
        monkeypatch.undo()
    finally:
        _stop_server(srv, th)

    # Headerless polling under --auth-all never causes 429 lockout for valid token
    srv_aa, gen_aa, th_aa = _start_server(mod, out, host="127.0.0.1", auth_all=True)
    try:
        assert gen_aa is not None
        for _ in range(mod.AUTH_MAX_FAILURES + 4):
            assert _req(srv_aa.bound_port, "GET", "/api/state")[0] == 401
        assert _req(srv_aa.bound_port, "POST", "/api/auth/check", body=b"{}",
                    headers={"Authorization": f"Bearer {gen_aa}", "Content-Type": "application/json"})[0] == 200
    finally:
        _stop_server(srv_aa, th_aa)


def test_embedded_javascript_parses_cleanly(render, tmp_path):
    """Regression: `_HTML_PAGE` must be a raw string so JS escapes like `split("\\n")`
    stay escaped instead of turning into literal newlines that break the page in browsers."""
    import re
    import shutil
    out = render(tmp_path, {"project_name": "d", "modules": {"tower_ui": True}})
    mod = _load_ui(out)
    scripts = re.findall(r"<script[^>]*>(.*?)</script>", mod._HTML_PAGE, re.S)
    assert scripts, "expected embedded <script> block in _HTML_PAGE"
    assert r'split("\n")' in scripts[0]
    node = shutil.which("node")
    if node:
        for idx, script in enumerate(scripts):
            js = tmp_path / f"tower_ui_{idx}.js"
            js.write_text(script, encoding="utf-8")
            r = subprocess.run([node, "--check", str(js)], capture_output=True, text=True)
            assert r.returncode == 0, f"embedded JS syntax error:\n{r.stderr}"


@pytest.fixture
def attribution_state(render, tmp_path, monkeypatch):
    out = render(tmp_path / "repo", {"project_name": "attribution", "modules": {"tower_ui": True}})
    mod = _load_ui(out, "tower_ui_attribution")
    table = {"worktrees": [{"path": str(out), "branch": "feat/9-x"}]}
    monkeypatch.setattr(mod._tower, "build", lambda *a, **k: table)
    monkeypatch.setattr(mod._dispatch, "records", lambda _r: [])
    monkeypatch.setattr(mod._dispatch, "queue_load", lambda *a, **k: [])
    return out, mod, table


def test_tower_ui_review_findings_v2108_to_v2114(render, tmp_path, monkeypatch):
    """Review of v2.108–v2.114: a worker's free-text note names no other branch, the
    remote slices survive the fetch cooldown, a non-ASCII bearer is a wrong token (not a
    500), a client cannot hold every slot, and a request that never finishes its headers
    loses its connection."""
    out = render(tmp_path / "repo", {"project_name": "rv", "modules": {"tower_ui": True}})
    _repo(out)
    mod = _load_ui(out, "tower_ui_review")

    failed = {"kind": "failed", "what": "feat-a failed 3 min ago: rebase conflict on feat-b"}
    assert mod._finding_matches_branch(failed, "feat-a")
    assert not mod._finding_matches_branch(failed, "feat-b")
    assert mod._finding_matches_branch(
        {"kind": "plan-without-issue", "what": "plans/x.md on feat-b has no issue"}, "feat-b")

    fetched = {"host": "me", "elsewhere": [{"branch": "far"}], "questions": [],
               "reports": [{"host": "other", "worker": "w-far", "state": "failed"}],
               "overlaps": [{"a": "near", "b": "far", "kind": "file", "paths": ["x"]}],
               "findings": [{"kind": "overlap", "what": "near and far both carry file(s): x"},
                            {"kind": "stale-worker", "what": "far (another host): no commit for 90 min"},
                            {"kind": "far-behind", "what": "near is 9 commits behind"},
                            {"kind": "far-behind", "what": "far is 40 commits behind the integration branch"},
                            {"kind": "question", "what": "w asks on p.md [far, another host]: which?"},
                            {"kind": "failed", "what": "w-far failed 3 min ago: oom"}]}
    kept = mod._extract_remote_preserve(fetched)
    local = {"host": "me", "elsewhere": [], "reports": [], "questions": [], "overlaps": [],
             "findings": [{"kind": "far-behind", "what": "near is 9 commits behind"}]}
    mod._apply_remote_preserve(local, kept)
    assert local["overlaps"] == fetched["overlaps"]
    assert sorted(f["kind"] for f in local["findings"]) == [
        "failed", "far-behind", "far-behind", "overlap", "question", "stale-worker"]
    # a remote `blocked` a build without fetch reads as a train hold stands once; a local
    # worker's note that says "(another host)" stays a local finding
    fetched = {"host": "me", "elsewhere": [], "questions": [], "overlaps": [],
               "reports": [{"host": "other", "worker": "w-b", "state": "blocked"}],
               "findings": [{"kind": "blocked", "what": "w-b blocked for 5 min: waits"},
                            {"kind": "failed", "what": "w-l failed 2 min ago: copy (another host) broke"}]}
    kept = mod._extract_remote_preserve(fetched)
    assert [f["kind"] for f in kept["remote_findings"]] == ["blocked"]
    local = {"host": "me", "elsewhere": [], "reports": [], "questions": [], "overlaps": [],
             "findings": [{"kind": "train-hold", "what": "w-b: the train holds it — `blocked` 5 min ago "
                                                         "on other (waits); latest report here: none"}]}
    mod._apply_remote_preserve(local, kept)
    assert [f["kind"] for f in local["findings"]] == ["train-hold"]

    monkeypatch.setattr(mod, "REQUEST_READ_DEADLINE_SECONDS", 1.0)
    monkeypatch.setattr(mod, "MAX_CONNECTIONS_PER_CLIENT", 2)
    srv, tok, th = _start_server(mod, out, host="127.0.0.1", auth_all=True)
    try:
        assert srv.check_bearer("Bearer äbc", "127.0.0.1") == (False, 401)
        assert srv.is_valid_bearer("Bearer äbc") is False
        slow = [socket.create_connection(("127.0.0.1", srv.bound_port), timeout=5.0) for _ in range(2)]
        try:
            for s in slow:
                s.sendall(b"GET / HTTP/1.1\r\n")
            time.sleep(0.3)
            code, _h, _b = _req(srv.bound_port, "GET", "/")
            assert code == 503  # this client holds its two slots
            time.sleep(1.5)     # the read deadline drops the unfinished requests
            for s in slow:
                assert s.recv(1024) == b""
        finally:
            for s in slow:
                s.close()
        time.sleep(0.2)
        code, _h, _b = _req(srv.bound_port, "GET", "/")
        assert code == 200
        # the body has a deadline of its own: a trickle after the headers is dropped too
        drip = socket.create_connection(("127.0.0.1", srv.bound_port), timeout=5.0)
        try:
            drip.sendall(f"POST /api/auth/check HTTP/1.1\r\nHost: 127.0.0.1:{srv.bound_port}\r\n"
                         f"Content-Type: application/json\r\nContent-Length: 64\r\n\r\n{{".encode())
            time.sleep(1.6)
            assert drip.recv(1024) == b""
        finally:
            drip.close()
    finally:
        _stop_server(srv, th)


def _attribution_plan(out, name, issue, *, tier=3, tasks="- [ ] Foreign task\n"):
    path = out / ".process-work/plans" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"# Plan\nissue: #{issue}\ntier: {tier}\n{tasks}", encoding="utf-8")
    return path.relative_to(out).as_posix()


def test_attribution_foreign_plans(attribution_state):
    out, mod, _table = attribution_state
    # Fifty foreign plans in the 1..50 range, replacing this branch's #9 with #51.
    for issue in [*range(1, 9), *range(10, 52)]:
        _attribution_plan(out, f"2026-11-01-{issue:02}.md", issue)
    item, = mod.build_ui_state(out)["items"]
    assert (item["issue"], item["tier"], item["tasks_total"], item["plan_paths"]) == (None, None, 0, [])


@pytest.mark.parametrize("declaration, first_issue", [("7", 7), ("1\nissue: #7", 7)])
def test_attribution_own_active_plan(attribution_state, declaration, first_issue):
    out, mod, table = attribution_state
    table["worktrees"][0]["branch"] = "feat/7-y"
    _attribution_plan(out, "2026-11-01-foreign.md", 1)
    own = _attribution_plan(out, "2026-11-30-own.md", declaration, tier=2,
                            tasks="- [x] Own done\n- [ ] Own open\n")
    _attribution_plan(out, "design-own.md", 7)
    item, = mod.build_ui_state(out)["items"]
    assert (item["issue"], item["tier"], item["plan_paths"]) == (first_issue, 2, [own])
    assert item["tasks"] == [{"text": "Own done", "done": True}, {"text": "Own open", "done": False}]
    assert (item["tasks_done"], item["tasks_total"]) == (1, 2)


def test_attribution_spec_leaf_before_branch_number(attribution_state):
    out, mod, table = attribution_state
    table["worktrees"][0]["branch"] = "feat/003-chat"
    _attribution_plan(out, "2026-11-01-foreign.md", 3)
    own = _attribution_plan(out, "2026-11-30-own.md", 42, tier=2,
                            tasks="- [ ] Active own\n")
    for leaf in ("003-chat", "004-related", "005-foreign"):
        spec = out / "specs" / leaf
        spec.mkdir(parents=True)
        issue = 42 if leaf != "005-foreign" else 3
        (spec / "spec.md").write_text(f"issue: #{issue}\n", encoding="utf-8")
        (spec / "plan.md").write_text(f"issue: #{issue}\ntier: 2\n", encoding="utf-8")
        (spec / "tasks.md").write_text(f"- [ ] Task {leaf}\n", encoding="utf-8")
    item, = mod.build_ui_state(out)["items"]
    assert item["issue"] == 42 and item["tier"] == 2
    assert item["plan_paths"] == [own, "specs/003-chat/plan.md", "specs/004-related/plan.md"]
    assert [t["text"] for t in item["tasks"]] == ["Active own", "Task 003-chat", "Task 004-related"]


def test_attribution_spec_symlink_outside_worktree(attribution_state, tmp_path):
    out, mod, table = attribution_state
    table["worktrees"][0]["branch"] = "feat/77-z"
    outside = tmp_path / "outside-spec.md"
    outside.write_text("issue: #77\n", encoding="utf-8")
    spec = out / "specs/x"
    spec.mkdir(parents=True)
    (spec / "spec.md").symlink_to(outside)
    (spec / "plan.md").write_text("tier: 2\n", encoding="utf-8")
    (spec / "tasks.md").write_text("- [ ] Unowned task\n", encoding="utf-8")
    item, = mod.build_ui_state(out)["items"]
    assert (item["issue"], item["plan_paths"], item["tasks"]) == (None, [], [])


@pytest.mark.parametrize("error", [PermissionError, FileNotFoundError])
def test_attribution_specs_iteration_error(attribution_state, monkeypatch, error):
    out, mod, _table = attribution_state
    specs = out / "specs"
    specs.mkdir(exist_ok=True)
    own = _attribution_plan(out, "2026-11-30-own.md", 9)
    original = Path.iterdir

    def iterdir(path):
        if path == specs:
            raise error("specs unavailable")
        return original(path)

    monkeypatch.setattr(Path, "iterdir", iterdir)
    item, = mod.build_ui_state(out)["items"]
    assert (item["issue"], item["plan_paths"]) == (9, [own])


@pytest.mark.parametrize("spec_text, plan_issue, owned", [
    ("issue: none\nissue: #9\n", 9, False),
    ("issue: GH-9\n", 9, False),
    ("# No declaration\n", 9, True),
    ("issue: #9\nissue: #1\n", 1, True),
    (" " * (256 * 1024) + "\nissue: #9\n", None, False),
], ids=["none-first", "invalid-first", "plan-fallback", "spec-first", "bounded"])
def test_attribution_spec_metadata_rules(attribution_state, spec_text, plan_issue, owned):
    out, mod, _table = attribution_state
    spec = out / "specs/x"
    spec.mkdir(parents=True)
    (spec / "spec.md").write_text(spec_text, encoding="utf-8")
    (spec / "plan.md").write_text(
        "tier: 2\n" + (f"issue: #{plan_issue}\n" if plan_issue else ""), encoding="utf-8")
    item, = mod.build_ui_state(out)["items"]
    assert item["plan_paths"] == (["specs/x/plan.md"] if owned else [])


@pytest.mark.parametrize("branch", ["", "detached", "?", "feature/no-issue"])
def test_attribution_unresolvable_branch(attribution_state, branch):
    out, mod, table = attribution_state
    table["worktrees"][0]["branch"] = branch
    _attribution_plan(out, "2026-11-01-foreign.md", 1)
    item, = mod.build_ui_state(out)["items"]
    assert (item["issue"], item["tier"], item["tasks_total"], item["plan_paths"]) == (None, None, 0, [])


def test_attribution_integration_branch_omitted(attribution_state):
    out, mod, table = attribution_state
    table["integration_ref"] = "origin/main"
    table["worktrees"][0]["branch"] = "main"
    _attribution_plan(out, "2026-11-01-foreign.md", 1)
    assert mod.build_ui_state(out)["items"] == []
    # A spec named like the branch can still give main its own plan.
    spec = out / "specs/main"
    spec.mkdir(parents=True)
    (spec / "plan.md").write_text("issue: #42\ntier: 2\n- [ ] Own main\n", encoding="utf-8")
    item, = mod.build_ui_state(out)["items"]
    assert (item["branch"], item["issue"], item["plan_paths"]) == ("main", 42, ["specs/main/plan.md"])


@pytest.mark.parametrize("kind", ["alive", "remote", "dead", "record", "idle", "leftover", "ended",
                                 "prompt", "failed", "blocked", "review-pass", "running", "stale"])
def test_attribution_groups(attribution_state, monkeypatch, kind):
    out, mod, table = attribution_state
    branch = table["worktrees"][0]["branch"]
    if kind == "leftover":  # v2.117: idle, no session, quiet 7 h
        table["worktrees"][0]["minutes_since_commit"] = 7 * 60
        item, = mod.build_ui_state(out)["items"]
        assert item["group"] == "leftover"
        return
    if kind in {"alive", "remote", "dead"}:
        table["sessions"] = [{"branch": branch, "alive": kind == "alive",
                              "state": "remote" if kind == "remote" else "local"}]
    elif kind == "record":
        monkeypatch.setattr(mod._dispatch, "records", lambda _r: [{"branch": branch, "pid": 999999}])
    elif kind != "idle":
        monkeypatch.setattr(mod, "_derive_status", lambda *a, **k: (kind, ""))
    item, = mod.build_ui_state(out)["items"]
    assert item["group"] == ("worktree" if kind == "idle" else "worker")


@pytest.mark.parametrize("session", [{"alive": True}, {"state": "remote"}, {"alive": False}])
def test_attribution_sessions_without_worktrees(attribution_state, session):
    out, mod, table = attribution_state
    table["worktrees"] = []
    table["sessions"] = [{"branch": "feat/7-y", **session}]
    item, = mod.build_ui_state(out)["items"]
    assert item["group"] == "worker"


def test_attribution_html_sections(attribution_state):
    import re

    _out, mod, _table = attribution_state
    html = mod._HTML_PAGE
    assert not re.search(r'<h2[^>]*id="items-heading"[^>]*>Active', html)
    assert '"Active ("' not in html
    # v2.117 (#492): the page groups by section; #472's `group` field stays in the state
    assert all(f'"{h} ("' in html for h in ("Waiting", "Working", "Idle worktrees", "Leftovers"))
    assert '<details id="leftover-details">' in html  # collapsed: no `open`
    assert "No active worktrees or sessions." not in html
    assert "innerHTML" not in html


# --- screens (v2.118): the visible pairs, images by allow-listed blob ID ---------------

def _png(colour, w=48, h=24):
    import struct
    import zlib
    row = b"\0" + bytes(colour) * w

    def chunk(t, d):
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(row * h)) + chunk(b"IEND", b""))


@pytest.fixture
def screens_repo(render, tmp_path):
    out = render(tmp_path / "repo", {"project_name": "scr", "modules": {"tower_ui": True}})
    ev = out / ".process-work/reviews/send-button"
    ev.mkdir(parents=True)
    (ev / "before-btn-375-light.png").write_bytes(_png((0, 150, 0)))
    (ev / "after-btn-375-light.png").write_bytes(_png((200, 0, 0)))
    (ev / "before-same-375-light.png").write_bytes(_png((9, 9, 9)))
    (ev / "after-same-375-light.png").write_bytes(_png((9, 9, 9)))
    (ev / "before-big-375-light.png").write_bytes(b"\x89PNG\r\n\x1a\n" + b"\0" * 64)
    (ev / "after-big-375-light.png").write_bytes(b"\x89PNG\r\n\x1a\n" + b"\1" * 64)
    _repo(out)
    return out


def _screens(port, headers=None):
    for _ in range(300):
        code, _h, body = _req(port, "GET", "/api/state", headers=headers)
        if code == 200:
            s = json.loads(body).get("screens") or {}
            if s.get("merged") or s.get("in_progress"):
                return s
        time.sleep(0.05)
    raise AssertionError("no screens in /api/state")


def _blob(out, rel):
    return _git(out, "rev-parse", f"HEAD:{rel}").stdout.strip()


def test_screens_list_visible_pairs_only(screens_repo):
    mod = _load_ui(screens_repo, "tower_ui_screens_list")
    srv, _tok, th = _start_server(mod, screens_repo, host="127.0.0.1")
    try:
        s = _screens(srv.bound_port)
        rests = sorted(p["rest"] for p in s["merged"])
        assert rests == ["big-375-light", "btn-375-light"], rests  # "same": no pixel changed
        btn = next(p for p in s["merged"] if p["rest"] == "btn-375-light")
        assert btn["after"] == _blob(screens_repo, ".process-work/reviews/send-button/after-btn-375-light.png")
        assert btn["measured"] and btn["thumb"] and btn["bbox"] == [0, 0, 47, 23]
        big = next(p for p in s["merged"] if p["rest"] == "big-375-light")
        assert not big["measured"] and not big["thumb"]
        assert s["in_progress"] == [] and s["rev"]
    finally:
        _stop_server(srv, th)


def test_ui_image_unknown_id_404(screens_repo):
    mod = _load_ui(screens_repo, "tower_ui_img_404")
    srv, _tok, th = _start_server(mod, screens_repo, host="127.0.0.1")
    try:
        _screens(srv.bound_port)
        for q in ("id=" + "0" * 40, "id=../../etc/passwd", "id=HEAD", "id=.process-work%2Freviews",
                  "size=full", "id=" + "a" * 40 + "&id=" + "b" * 40):
            code, hdrs, _ = _req(srv.bound_port, "GET", "/api/ui-image?" + q)
            assert code == 404, q
            assert hdrs["cache-control"] == "no-store"
    finally:
        _stop_server(srv, th)


def test_ui_image_rejects_blob_not_in_pairs(screens_repo):
    mod = _load_ui(screens_repo, "tower_ui_img_foreign")
    srv, _tok, th = _start_server(mod, screens_repo, host="127.0.0.1")
    try:
        _screens(srv.bound_port)
        for rel in ("scripts/process/tower_ui.py",
                    ".process-work/reviews/send-button/after-same-375-light.png"):  # invisible: not listed
            code, _h, _b = _req(srv.bound_port, "GET", f"/api/ui-image?id={_blob(screens_repo, rel)}&size=full")
            assert code == 404, rel
    finally:
        _stop_server(srv, th)


def test_ui_image_open_on_lan_without_token(screens_repo):
    mod = _load_ui(screens_repo, "tower_ui_img_lan")
    srv, _tok, th = _start_server(mod, screens_repo, host="127.0.0.1", token="valid_test_token_123456")
    srv.is_loopback = False  # as a LAN bind sees it: /api/log needs the token, the images do not
    try:
        _screens(srv.bound_port)
        after = _blob(screens_repo, ".process-work/reviews/send-button/after-btn-375-light.png")
        code, hdrs, body = _req(srv.bound_port, "GET", f"/api/ui-image?id={after}&size=full")
        assert code == 200 and body.startswith(b"\x89PNG")
        assert hdrs["cache-control"] == "private, max-age=86400, immutable"
        assert hdrs["x-content-type-options"] == "nosniff"
        c_log, _h, _b = _req(srv.bound_port, "GET", "/api/log?branch=main")
        assert c_log == 401
    finally:
        _stop_server(srv, th)


def test_ui_image_needs_token_with_auth_all(screens_repo):
    token = "valid_test_token_123456"
    mod = _load_ui(screens_repo, "tower_ui_img_authall")
    srv, _tok, th = _start_server(mod, screens_repo, host="127.0.0.1", token=token, auth_all=True)
    auth = {"Authorization": f"Bearer {token}"}
    try:
        _screens(srv.bound_port, headers=auth)
        after = _blob(screens_repo, ".process-work/reviews/send-button/after-btn-375-light.png")
        code, _h, _b = _req(srv.bound_port, "GET", f"/api/ui-image?id={after}&size=full")
        assert code == 401
        code, hdrs, body = _req(srv.bound_port, "GET", f"/api/ui-image?id={after}&size=full", headers=auth)
        assert code == 200 and body.startswith(b"\x89PNG")
        assert hdrs["cache-control"] == "no-store"  # a gated image stays out of every cache
        for _ in range(200):  # the thumbnail is made on demand: 503 until it is ready
            code, hdrs, body = _req(srv.bound_port, "GET", f"/api/ui-image?id={after}&size=thumb", headers=auth)
            if code == 200:
                break
            time.sleep(0.05)
        assert code == 200 and body.startswith(b"\x89PNG")
        assert hdrs["cache-control"] == "no-store"
    finally:
        _stop_server(srv, th)


def test_ui_image_thumb_not_ready_503_at_once(screens_repo):
    mod = _load_ui(screens_repo, "tower_ui_img_thumb")
    srv, _tok, th = _start_server(mod, screens_repo, host="127.0.0.1")
    try:
        _screens(srv.bound_port)
        after = _blob(screens_repo, ".process-work/reviews/send-button/after-btn-375-light.png")
        with srv._thumb_lock:  # as if evicted, with the worker busy elsewhere
            srv._thumbs.pop(after, None)
            srv._thumb_running = True
        t0 = time.monotonic()
        code, hdrs, _b = _req(srv.bound_port, "GET", f"/api/ui-image?id={after}&size=thumb")
        assert code == 503 and hdrs["retry-after"] == "2" and time.monotonic() - t0 < 0.5
        with srv._thumb_lock:
            srv._thumb_running = False  # the worker is free: the next ask starts it on the queued blob
        for _ in range(200):
            code, hdrs, body = _req(srv.bound_port, "GET", f"/api/ui-image?id={after}&size=thumb")
            if code == 200:
                break
            time.sleep(0.05)
        assert code == 200 and body.startswith(b"\x89PNG") and hdrs["content-type"] == "image/png"
        big = _blob(screens_repo, ".process-work/reviews/send-button/after-big-375-light.png")
        code, _h, _b = _req(srv.bound_port, "GET", f"/api/ui-image?id={big}&size=thumb")
        assert code == 404  # unmeasured: no thumbnail, the page asks for the full image
    finally:
        _stop_server(srv, th)


def test_ui_image_content_type_from_signature(screens_repo):
    mod = _load_ui(screens_repo, "tower_ui_img_ctype")
    srv, _tok, th = _start_server(mod, screens_repo, host="127.0.0.1")
    try:
        _screens(srv.bound_port)
        jpeg = b"\xff\xd8\xff\xe0" + b"\0" * 32 + b"\xff\xd9"
        sha = subprocess.run(["git", "hash-object", "-w", "--stdin"], cwd=screens_repo, input=jpeg,
                             capture_output=True, check=True).stdout.decode().strip()
        with srv._cond:
            srv._allow[sha] = False  # listed under a .png name; the bytes say JPEG
        code, hdrs, _b = _req(srv.bound_port, "GET", f"/api/ui-image?id={sha}&size=full")
        assert code == 200 and hdrs["content-type"] == "image/jpeg"
        text = subprocess.run(["git", "hash-object", "-w", "--stdin"], cwd=screens_repo, input=b"<html>",
                              capture_output=True, check=True).stdout.decode().strip()
        with srv._cond:
            srv._allow[text] = False
        code, _h, _b = _req(srv.bound_port, "GET", f"/api/ui-image?id={text}&size=full")
        assert code == 415
    finally:
        _stop_server(srv, th)


def test_ui_image_full_size_cap_413(screens_repo):
    mod = _load_ui(screens_repo, "tower_ui_img_cap")
    srv, _tok, th = _start_server(mod, screens_repo, host="127.0.0.1")
    try:
        _screens(srv.bound_port)
        after = _blob(screens_repo, ".process-work/reviews/send-button/after-btn-375-light.png")
        mod.MAX_FULL_IMAGE_BYTES = 10
        code, _h, _b = _req(srv.bound_port, "GET", f"/api/ui-image?id={after}&size=full")
        assert code == 413
    finally:
        _stop_server(srv, th)


def test_screens_in_progress_from_branch_tips(screens_repo, tmp_path):
    wt = tmp_path / "wt"
    _git(screens_repo, "worktree", "add", "-q", "-b", "feat/9-card", str(wt))
    ev = wt / ".process-work/reviews/card"
    ev.mkdir(parents=True)
    (ev / "before-card-375-light.png").write_bytes(_png((1, 1, 200)))
    (ev / "after-card-375-light.png").write_bytes(_png((250, 250, 0)))
    _git(wt, "add", "-A")
    _git(wt, "commit", "-q", "-m", "feat: card")
    (ev / "after-uncommitted-375-light.png").write_bytes(_png((0, 0, 0)))  # never listed
    mod = _load_ui(screens_repo, "tower_ui_wip")
    srv, _tok, th = _start_server(mod, screens_repo, host="127.0.0.1")
    try:
        for _ in range(300):
            s = _screens(srv.bound_port)
            if s["in_progress"]:
                break
            time.sleep(0.05)
        assert [(p["branch"], p["story"], p["rest"]) for p in s["in_progress"]] == [
            ("feat/9-card", "card", "card-375-light")]
        assert all(p["branch"] is None for p in s["merged"])
    finally:
        _stop_server(srv, th)


def test_page_screens_section_csp_and_loader(render, tmp_path):
    out = render(tmp_path, {"project_name": "d", "modules": {"tower_ui": True}})
    mod = _load_ui(out, "tower_ui_page_screens")
    assert mod._CSP_HTML.endswith("img-src blob:")
    page = mod._HTML_PAGE
    assert 'id="screens-sec"' in page and "In progress (" in page
    assert "MAX_IMG_FETCHES = 2" in page and "MAX_IMG_TRIES = 3" in page
    assert "URL.revokeObjectURL" in page and "dropImages();" in page
    assert "/api/ui-image?id=" in page and "IntersectionObserver" in page


def test_thumb_queue_dedup_bounded(render, tmp_path):
    out = render(tmp_path, {"project_name": "d", "modules": {"tower_ui": True}})
    _repo(out)
    mod = _load_ui(out, "tower_ui_thumbq")
    srv, _tok, th = _start_server(mod, out, host="127.0.0.1")
    try:
        with srv._thumb_lock:
            srv._thumb_running = True  # hold the worker: only the queue is under test
        srv.queue_thumbs(["a" * 40, "a" * 40, "b" * 40])
        assert list(srv._thumb_q) == ["a" * 40, "b" * 40]
        srv.queue_thumbs([f"{i:040x}" for i in range(mod.THUMB_QUEUE_MAX + 50)])
        assert len(srv._thumb_q) == mod.THUMB_QUEUE_MAX
    finally:
        with srv._thumb_lock:
            srv._thumb_q.clear()
            srv._thumb_running = False
        _stop_server(srv, th)


def test_screens_job_failure_is_shown_not_fatal(screens_repo, monkeypatch):
    mod = _load_ui(screens_repo, "tower_ui_screens_fail")

    def boom(*_a, **_k):
        raise RuntimeError("cannot list")
    monkeypatch.setattr(mod._ui, "changes", boom)
    srv, _tok, th = _start_server(mod, screens_repo, host="127.0.0.1")
    try:
        for _ in range(300):
            code, _h, body = _req(srv.bound_port, "GET", "/api/state")
            s = json.loads(body).get("screens") or {} if code == 200 else {}
            if s.get("error"):
                break
            time.sleep(0.05)
        assert "RuntimeError: cannot list" in s["error"] and s["merged"] == []
    finally:
        _stop_server(srv, th)


@pytest.fixture
def flow_ui(render, tmp_path, monkeypatch):
    root = render(tmp_path / "repo", {"project_name": "flow", "modules": {"tower_ui": True}})
    _repo(root)
    ui = _load_ui(root)

    # Exercise HTTP parsing and dispatch without binding a network socket.
    def init_transport(server, address, handler):
        server.server_address = (address[0], address[1] or 8765)
        server.RequestHandlerClass = handler

    monkeypatch.setattr(ui.http.server.ThreadingHTTPServer, "__init__", init_transport)
    monkeypatch.setattr(ui.http.server.ThreadingHTTPServer, "server_close", lambda server: None)
    return root, ui


def _flow_http(srv, path, *, headers=None):
    from io import BytesIO

    request = [f"GET {path} HTTP/1.1", f"Host: 127.0.0.1:{srv.bound_port}",
               *(f"{name}: {value}" for name, value in (headers or {}).items())]

    class Transport:
        def __init__(self):
            self.incoming = BytesIO(("\r\n".join(request) + "\r\n\r\n").encode())
            self.outgoing = bytearray()

        def settimeout(self, timeout):
            pass

        def makefile(self, mode, buffering):
            assert mode == "rb"
            return self.incoming

        def sendall(self, data):
            self.outgoing.extend(data)

    for _ in range(200):
        transport = Transport()
        srv.RequestHandlerClass(transport, ("127.0.0.1", 43121), srv)
        head, _, body = transport.outgoing.partition(b"\r\n\r\n")
        code = int(head.split(b" ", 2)[1])
        if not _cold(code, body):
            return code, body
        time.sleep(0.05)
    pytest.fail("state build did not finish")



def _child_flow(now):
    def row(estimated, unknown, na, reasons):
        return {"median_h": 2 if estimated else None, "p90_h": 3 if estimated else None, "measured": 0,
                "estimated": estimated, "unknown": unknown, "na": na, "reasons": reasons}

    return {
        "v": 1, "days": 28, "now": now.isoformat().replace("+00:00", "Z"), "integration": "a" * 40,
        "cohort": {"identified": 2, "eligible": 2, "multi_or_side": 0, "closure_unknown": 0,
                   "other": 0, "unclaimed_events": 0, "mixed_events": 0},
        "deploy": {"ok": None, "failed": None, "matched": 0, "why": "no_deploy_configured"},
        "rows": {
            "start_main": row(2, 0, 0, {"git_time_estimate": 2}),
            "start_prod": row(0, 0, 2, {"no_deploy_configured": 2}),
            "main_prod": row(0, 0, 2, {"no_deploy_configured": 2}),
            "plan_wait": row(1, 1, 0, {"stage_gap_estimate": 1, "stage_evidence_missing": 1}),
            "review_wait": row(0, 2, 0, {"stage_evidence_missing": 2}),
        },
        "guards": {
            "rework": {"affected": 0, "open": 0, "closed": 0, "unknown": 2, "rate": None,
                       "why": "no_deploy_configured"},
            "revert": {"commits": 1, "works": 2, "per_work": 0.5, "why": None},
            "owner": {"total": 0, "known": 1, "unknown": 1, "median": 0, "why": "partial_coverage"},
            "cost": {"known": 0, "partial": 1, "unknown": 1, "median_tokens": None, "p90_tokens": None,
                     "why": "evidence_missing"},
        },
        "shadow": {
            "sc_b": {"observed": 1, "blocked": 1, "unknown": 1, "na": 0, "why": "partial_coverage"},
            "sc_c": {"observed": 0, "blocked": 0, "unknown": 2, "na": 0, "why": "evidence_missing"},
        },
    }


def _write_flow_child(root, payload):
    if not isinstance(payload, bytes):
        payload = json.dumps(payload).encode()
    (root / "scripts/process/process_kpis.py").write_text(
        f"import sys\nsys.stderr.write('private /secret/path\\n')\nsys.stdout.buffer.write({payload!r})\n"
    )


def _read_flow_http(srv, *, authorized=False):
    headers = {"Authorization": f"Bearer {srv.token}"} if authorized else None
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        status, raw = _flow_http(srv, "/api/state?flow=1", headers=headers)
        assert status == 200
        data = json.loads(raw)
        if data.get("flow") is not None and not data.get("flow_loading"):
            return data["flow"]
        time.sleep(0.02)
    pytest.fail("flow request did not publish a result")


@pytest.mark.parametrize("kind", ["raw", "extra", "duplicate", "nan", "bool", "counts", "time", "large",
                                  "wrong_days", "bad_rate", "enum", "not_utf8", "missing",
                                  "rework_without_anchor", "code_review_na"])
def test_flow_child_payload_validation_at_cli_and_http_boundaries(flow_ui, kind):
    """AC-23."""
    from datetime import datetime, timezone

    root, ui = flow_ui
    payload = _child_flow(datetime.now(timezone.utc))
    raw = json.dumps(payload).encode()
    if kind == "raw":
        raw += b"\nprivate /secret/path"
    elif kind == "extra":
        payload["extra"] = "/secret/path"
    elif kind == "duplicate":
        raw = raw[:-1] + b', "days": 28}'
    elif kind == "nan":
        payload["rows"]["start_main"]["median_h"] = float("nan")
    elif kind == "bool":
        payload["cohort"]["eligible"] = True
    elif kind == "counts":
        payload["rows"]["plan_wait"]["estimated"] += 1
    elif kind == "time":
        payload["now"] = "2026-02-31T12:00:00Z"
    elif kind == "large":
        raw = b" " * (16 * 1024) + raw
    elif kind == "wrong_days":
        payload["days"] = 29
    elif kind == "bad_rate":
        payload["guards"]["revert"]["per_work"] = 0.6
    elif kind == "enum":
        payload["shadow"]["sc_c"]["why"] = "/secret/path"
    elif kind == "not_utf8":
        raw = b"\xff" + raw
    elif kind == "missing":
        del payload["shadow"]["sc_c"]["why"]
    elif kind == "rework_without_anchor":
        payload["guards"]["rework"].update(closed=1, unknown=1, rate=0, why="partial_coverage")
    elif kind == "code_review_na":
        payload["shadow"]["sc_c"].update(na=2, unknown=0, why="empty_subset")
    _write_flow_child(root, raw if kind in {"raw", "duplicate", "large", "not_utf8"} else payload)
    cli = [sys.executable, "scripts/process/tower.py", "--flow"]
    failure = {"v": 1, "days": 28, "why": "invalid_payload"}
    result = subprocess.run([*cli, "--json"], cwd=root, capture_output=True, text=True)
    assert result.returncode == 0 and json.loads(result.stdout) == failure
    human = subprocess.run(cli, cwd=root, capture_output=True, text=True)
    assert human.returncode == 0 and "Invalid telemetry payload" in human.stdout
    assert "/secret/path" not in human.stdout
    srv, _ = ui.create_server(root, token="flow-boundary-token")
    try:
        srv.is_loopback = False  # exercise both redacted and bearer-authorized views on loopback
        assert _read_flow_http(srv) == _read_flow_http(srv, authorized=True) == failure
    finally:
        srv.server_close()


def test_opted_in_flow_runs_on_its_own_clock_once(flow_ui, monkeypatch):
    """AC-24."""
    root, ui = flow_ui
    started, release = threading.Event(), threading.Event()
    calls = []
    tick = [1000.0]
    monkeypatch.setattr(ui, "_flow_clock", lambda: tick[0])

    def compute(path):
        assert path == root
        calls.append(tick[0])
        started.set()
        assert release.wait(5)
        why = "module_unavailable" if len(calls) == 1 else "timeout"
        return {"v": 1, "days": 28, "why": why}

    monkeypatch.setattr(ui._tower, "flow_panel", compute)
    srv, _ = ui.create_server(root, read_only=True)
    try:
        code, raw = _flow_http(srv, "/api/state?flow=1")
        assert started.wait(1)
        assert code == 200 and json.loads(raw)["flow_loading"] and len(calls) == 1
        assert "flow" not in json.loads(_flow_http(srv, "/api/state?refresh=1")[1])
        for _ in range(3):
            assert json.loads(_flow_http(srv, "/api/state?flow=1")[1])["flow_loading"]
        release.set()
        assert _read_flow_http(srv)["why"] == "module_unavailable"
        tick[0] += 899
        assert _read_flow_http(srv)["why"] == "module_unavailable"
        assert len(calls) == 1
        tick[0] += 1
        assert "flow" not in json.loads(_flow_http(srv, "/api/state")[1])
        assert len(calls) == 1
        assert _read_flow_http(srv)["why"] == "timeout"
        assert calls == [1000, 1900]
    finally:
        release.set()
        srv.server_close()


def test_auth_all_checks_bearer_before_scheduling_flow(flow_ui, monkeypatch):
    """AC-24/40. Unauthenticated opt-in has no effect on flow work."""
    root, ui = flow_ui
    srv, _ = ui.create_server(root, token="flow-auth-token", auth_all=True)

    def unexpected_flow():
        pytest.fail("unauthenticated request scheduled flow work")

    monkeypatch.setattr(srv, "flow_state", unexpected_flow)
    try:
        status, raw = _flow_http(srv, "/api/state?flow=1")
        assert status == 401
        assert "flow" not in json.loads(raw)
    finally:
        srv.server_close()


def test_flow_quality_agrees_in_cli_json_cli_text_and_http(flow_ui):
    """AC-29."""
    from datetime import datetime, timezone

    root, ui = flow_ui
    payload = _child_flow(datetime.now(timezone.utc))
    _write_flow_child(root, payload)
    cli = [sys.executable, "scripts/process/tower.py", "--flow"]
    result = subprocess.run([*cli, "--json"], cwd=root, capture_output=True, text=True)
    assert result.returncode == 0 and json.loads(result.stdout) == payload
    human = subprocess.run(cli, cwd=root, capture_output=True, text=True).stdout
    assert "estimated 1" in human and "unknown 1" in human and "inapplicable 2" in human
    assert "merge commit time" in human and "n=1<5" in human
    srv, _ = ui.create_server(root, read_only=True, remote=True)
    try:
        assert _read_flow_http(srv) == payload
        page = _flow_http(srv, "/")[1].decode()
        assert 'id="flow-panel"' in page and "merge commit time" in page and "stage_gap_estimate" in page
    finally:
        srv.server_close()


@pytest.mark.parametrize("remote", [False, True])
def test_default_browser_poll_spawns_no_flow_process_local_or_remote(flow_ui, remote):
    """AC-40."""
    root, ui = flow_ui
    marker = root / "ran-flow"
    (root / "scripts/process/process_kpis.py").write_text(f"from pathlib import Path\nPath({str(marker)!r}).touch()")
    srv, _ = ui.create_server(root, read_only=True, remote=remote)
    try:
        for query in ("", "?refresh=1", "?flow=0", "?refresh=1"):
            code, body = _flow_http(srv, "/api/state" + query)
            assert code == 200 and "flow" not in json.loads(body)
            assert not marker.exists()
    finally:
        srv.server_close()


def test_vetoable_rendered_and_sanitized(render, tmp_path):
    """Q (T6): the decisions taken on the recommendation reach the UI with repo paths and
    owner-facing text only, and the page has a section for them."""
    out = render(tmp_path / "repo", {"project_name": "ui", "modules": {"tower_ui": True}})
    mod = _load_ui(out, "tower_ui_vetoable")
    row = {"id": "0123456789", "plan": ".process-work/plans/p.md", "branch": "7-x", "question": "Order?",
           "frame": "the list", "options": [{"key": "A", "label": "newest", "effect": "fresh", "path": "/abs"}],
           "recommendation": "A fresh", "chosen": "A", "until": "2026-12-10T1200Z", "merged": False,
           "state": "open", "commands": ['veto 0123456789 --text "…"'], "worktree": "/home/x/wt",
           "flags": [{"kind": "owner-veto-held", "because": "/home/x/wt"}]}
    clean = mod._sanitize_tower_table({"vetoable": [row, {**row, "state": "weird", "merged": "yes"}]})
    first, second = clean["vetoable"]
    assert set(first) == {"id", "plan", "branch", "question", "frame", "options", "recommendation", "chosen",
                          "until", "merged", "state", "commands"}
    assert first["options"] == [{"key": "A", "label": "newest", "effect": "fresh"}]
    assert second["state"] == "unknown" and second["merged"] is None
    assert "/home/x" not in json.dumps(clean)
    html = mod.INDEX_HTML if hasattr(mod, "INDEX_HTML") else ""
    page = html or next(v for k, v in vars(mod).items() if isinstance(v, str) and "attention-box" in v)
    assert 'id="vetoable-box"' in page and "Decided on the recommendation" in page


def test_stale_blocked_finding_survives_remote_cooldown(render, tmp_path):
    out = render(tmp_path, {"project_name": "d", "modules": {"tower_ui": True}})
    ui = _load_ui(out, "tower_stale_blocked")
    finding = {"kind": "stale-blocked", "severity": "medium", "branch": "7-work",
               "what": "7-work: stale blocked, 48 h [class wait]",
               "because": "48 h; later idle; 7-work@other yesterday; the steward decides"}
    snapshot = {"host": "here", "reports": [{"worker": "7-work", "host": "other", "state": "blocked"}],
                "findings": [finding]}
    preserved = ui._extract_remote_preserve(snapshot)
    local = {"host": "here", "findings": []}
    ui._apply_remote_preserve(local, preserved)
    assert local["findings"] == [finding]
    assert ui._sanitize_tower_table(local, redact_screen=True)["findings"] == [finding]
