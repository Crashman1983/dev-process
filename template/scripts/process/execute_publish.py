#!/usr/bin/env python3
"""execute_publish — the controller publishes a finished supervised execute run (v2.135 U2,
#556; flag `autopilot.execute_publish`, invariants I3 and I4).

At launch (`launch_plan`) one publisher is fixed per invocation: `controller` only with the
flag armed, a local supervised Codex execute (not quick, warm or remote), a clone whose
effective pre-push hook is the standalone guard or none, no scoped test lane, and a
git-ignored completion path inside the worktree. The worker then commits, writes a
completion result to that path (`rec.result`) and exits; it does not push.

One tick step per record (`tick`), rows in `<queue_dir>/publish.jsonl`:

  1. preconditions: the terminal receipt is completed/0 and names this invocation; the
     completion result's digest, the exit head and a clean exit match; the head is ahead of
     the start head; origin is one absolute remote URL (`endpoint`), its tip read exactly
     there (`remote_read`: absent | oid | unread);
  2. under the branch lock (`_review_slot_lock`, the lock `stop` and an armed veto take):
     `publish_guard.revoked` and the steward-hold check, then `intent {nonce, url}` — a nonce
     chosen after the worker's process group ended, so the worker cannot forge a proof;
  3. the push of exactly the OID with `-c core.hooksPath=<tmp>` whose `pre-push` runs the
     controller home's `pre_push.py` and gate runner (`--root`, `--no-cache`) — never the
     branch's own. After its run the frame calls `hook_verdict`: the final authorization
     under the branch lock (same invocation, newest intent, bound URL, no revocation, no
     steward hold) writes the proof `<queue_dir>/publish-proof/<invocation>-<nonce>.json`.
     `green` only for a frame exit 0 without a skip, one exact ref line and a reusable green
     (I4: `receipts`, the `healed` signal, no owed lane, no refused evidence); else
     `red | unknown | busy | revoked`, and the push is refused;
  4. `outcome {rc, cleaned}` after git exits — the only record of a transport;
  5. outcome rc 0, a green proof and an exact remote read equal to the OID, revocation
     checked before and after that read under the branch lock → the `report` row carrying the
     whole `pushed` line (verified branch and OID), then that line in the report stream, then
     `reported` once the stream shows it (until then the publication stays open).

A proof never reuses evidence: the frame reads no stamp and looks up no certificate. The
final authorization refreshes the published reports and rechecks the launch's hook chain.

Recovery reads the journal, the proof and the remote tip again; a state it cannot
positively establish holds (`deliver_hold`, source `publish`). One fresh attempt follows
only a recorded failed transport whose process group is gone; a timeout or a dead tick
without an outcome holds. A claimed line the stream no longer shows is appended again from
the journal, once per invocation, after the same checks as the first append.
"""
from __future__ import annotations

import json
import os
import re
import shlex
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))

CONTEXT_ENV = "PROCESS_PUBLISH_CONTEXT"
COMPLETION_ENV = "PROCESS_COMPLETION"
JOURNAL = "publish.jsonl"
PROOF_DIR = "publish-proof"
ZERO = "0" * 40
MAX_ATTEMPTS = 2  # the first transport and one fresh guarded attempt
BUSY = 75  # the frame's "lane busy" exit: retried without counting
PROMPT = (" Publication (this overrides every push and `pushed` duty above): the controller "
          "publishes this run. Do not push and do not run `report.py pushed`. When the last task is "
          "committed, `gate_runner.py` is green and the tree is clean, write "
          "`{\"head\": \"<git rev-parse HEAD>\"}` to the file named by $" + COMPLETION_ENV
          + " and stop (docs/process/autopilot.md, \"Controller publication\").")
# the frame's green routes `pre_push._run` names (`ran["green"]`); anything else is unknown
REUSE_ROUTES = ("sha-stamp", "tree-stamp", "delta-stamp", "certificate")
FRESH_ROUTES = ("run", "no-tests")


# --- reads -------------------------------------------------------------------------------------

def _git(cwd: Path, *args: str) -> subprocess.CompletedProcess:
    from process_git import git_environment  # noqa: PLC0415
    try:
        return subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, timeout=120,
                              env=git_environment())
    except (OSError, subprocess.TimeoutExpired) as exc:
        return subprocess.CompletedProcess(args, 127, "", str(exc))


_REMOTE_URL = re.compile(r"(?:ssh|git|https?)://[^/@\s]*@?[^/:\s]+(?::\d+)?/\S+\Z")
_SCP_URL = re.compile(r"(?:[^@/:\s]+@)?[^@/:\s]{2,}:(?!/)\S+\Z")


def remote_url(url: str) -> bool:
    """An absolute remote URL (`ssh://`, `git://`, `http(s)://` with a host, or scp-like
    `[user@]host:path`): the same repository from every checkout. A local path, a relative
    path, `file://` or a transport helper (`<transport>::…`) resolves per checkout — unsupported."""
    return "::" not in url and bool(_REMOTE_URL.fullmatch(url) or _SCP_URL.fullmatch(url))


def endpoint(root: Path, wt: Path) -> tuple[str | None, str | None]:
    """(url, None): the one absolute remote URL origin names for both fetch and push, the same
    from the controller checkout and the worker's — the URL an intent binds, the hook checks
    and every remote read uses. (None, why): a configuration this release does not publish to
    (a local or relative URL, `file://`, a `pushurl`, a `pushInsteadOf`, several push URLs, or
    URLs that differ between checkouts)."""
    urls = []
    for cwd in (root, wt):
        fetch = _git(cwd, "remote", "get-url", "origin")
        push = _git(cwd, "remote", "get-url", "--push", "--all", "origin")
        if fetch.returncode or push.returncode:
            return None, "origin's URL cannot be read"
        pushes = [u for u in push.stdout.splitlines() if u.strip()]
        if len(pushes) != 1 or pushes[0].strip() != fetch.stdout.strip():
            return None, "origin pushes elsewhere than it fetches (pushurl or pushInsteadOf)"
        urls.append(fetch.stdout.strip())
    if len(set(urls)) != 1 or not urls[0]:
        return None, "the controller and the worktree name different origins"
    if not remote_url(urls[0]):
        return None, "origin is a local, relative or file URL (it resolves per checkout)"
    return urls[0], None


def remote_read(root: Path, branch: str, url: str) -> tuple[str, str | None]:
    """("ok", sha) | ("ok", None) absent — `ls-remote` exit 0 without the exact line |
    ("unread", None), always of the bound endpoint `url`. `publish_guard.remote_tip` says None
    for both; this one tells them apart."""
    ref = f"refs/heads/{branch}"
    r = _git(root, "ls-remote", url, ref)
    if r.returncode != 0:
        return "unread", None
    for line in r.stdout.splitlines():
        sha, _, name = line.partition("\t")
        if name.strip() == ref:
            return "ok", sha.strip()
    return "ok", None


def hook_state(wt: Path) -> str:
    """The clone's effective pre-push hook: `guard` (the standalone installer's exact bytes,
    `test_select.standalone_guard`), `none` (no hook file), or `other` — a chain the pinned hook
    would replace (pre-commit's pre-push stage, a wrapper), or one git cannot name."""
    r = _git(wt, "rev-parse", "--git-path", "hooks/pre-push")
    if r.returncode != 0 or not r.stdout.strip():
        return "other"
    path = (wt / r.stdout.strip()) if not os.path.isabs(r.stdout.strip()) else Path(r.stdout.strip())
    if not path.exists() and not path.is_symlink():
        return "none"
    import test_select  # noqa: PLC0415
    return "guard" if test_select.standalone_guard(wt) is not None else "other"


def _journal_path(d, root: Path) -> Path:
    return d._queue_dir(root) / JOURNAL


def journal_rows(d, root: Path) -> list[dict]:
    """Every row; an unreadable row raises (the caller holds, never guesses)."""
    p = _journal_path(d, root)
    rows = []
    if p.exists():
        for line in p.read_text(encoding="utf-8").splitlines():
            try:
                row = json.loads(line)
            except ValueError:
                raise ValueError(f"{p} has an unreadable row") from None
            if not isinstance(row, dict):
                raise ValueError(f"{p} has a row that is not an object")
            rows.append(row)
    return rows


def journal(d, root: Path, invocation: str) -> list[dict]:
    return [r for r in journal_rows(d, root) if r.get("invocation") == invocation]


def _append(d, root: Path, row: dict) -> None:
    p = _journal_path(d, root)
    with d._FileLock(p.with_suffix(".lock")), p.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(row, sort_keys=True) + "\n")
        fh.flush()
        os.fsync(fh.fileno())


def proof_path(d, root: Path, invocation: str, nonce: str) -> Path:
    return d._queue_dir(root) / PROOF_DIR / f"{invocation}-{nonce}.json"


def read_proof(d, root: Path, intent: dict) -> dict | None:
    try:
        proof = json.loads(proof_path(d, root, intent["invocation"], intent["nonce"]).read_text())
    except (OSError, ValueError, KeyError, TypeError):
        return None
    keys = ("invocation", "nonce", "ref", "old", "new")
    return proof if isinstance(proof, dict) and all(proof.get(k) == intent.get(k) for k in keys) else None


def steward_held(root: Path, rec: dict) -> str | None:
    """Why the branch is held, or None. The branch's reports since this run started (local and
    published — the caller refreshed the published refs — read strictly: a damaged stream
    holds). A `blocked` line the worker did not positively write (`owner_questions.worker_wrote`:
    a steward's `blocked --worker <branch>` from its own checkout, or `--by steward`) is a
    steward hold, judged per source (the local stream or one published report ref, never the
    rows' `host` field): each source's newest steward block must be followed by
    a strictly later steward-side line of that source that is not `blocked` (never the controller's
    own `pushed`, never a worker's line); a block without an epoch holds. The worker's own
    newest `blocked` holds too."""
    import owner_questions as oq  # noqa: PLC0415
    import report  # noqa: PLC0415
    started = int(rec.get("started") or 0)
    try:
        sources = report.strict_report_sources(root, remote=True)
    except report.ReportReadError as exc:
        return f"the reports cannot be read ({exc})"
    mine = [(src, r) for src, rows in sources.items() for r in rows if r.get("worker") == rec.get("branch")
            and (not r.get("epoch") or int(r["epoch"]) >= started)]
    steward = [(src, r) for src, r in mine
               if not oq.worker_wrote(rec, r) and r.get("publisher") != "controller"]
    for src in {src for src, r in steward if r.get("state") == "blocked"}:  # per report ref, not `host`
        lines = [r for s, r in steward if s == src]
        blocks = [r for r in lines if r.get("state") == "blocked"]
        if any(not r.get("epoch") for r in blocks):
            return f"a steward hold is open ({src}, no epoch)"
        last = max(int(r["epoch"]) for r in blocks)
        if not any(r.get("state") != "blocked" and int(r.get("epoch") or 0) > last for r in lines):
            return f"a steward hold is open ({src})"
    # the worker's own part (v2.142): another run's line (another `run_id`) is skipped, and of
    # the newest second any `blocked` holds — a same-second line never masks the block
    rid = rec.get("run_id")
    own = [r for _, r in mine if oq.worker_wrote(rec, r) and not (rid and r.get("run_id") and r["run_id"] != rid)]
    if own:
        newest = max(int(r.get("epoch") or 0) for r in own)
        if any(r.get("state") == "blocked" for r in own if int(r.get("epoch") or 0) == newest):
            return "the worker reported blocked"
    return None


def _stopped(root: Path, rec: dict, oid: str, d) -> str | None:
    """The full revocation check; the caller holds the branch lock."""
    import publish_guard  # noqa: PLC0415
    return publish_guard.revoked(root, rec, oid, d) or steward_held(root, rec)


# --- the hook side (runs inside `pre_push.run` of the controller's home) -----------------------

def proof_verdict(root: Path, ctx: dict, lines: list, rc: int, skips: set, ran: dict) -> tuple[str, str | None]:
    """The frame's verdict before the final authorization. A publication proof never reuses
    evidence (no stamp, no certificate, no earlier proof): green only for a frame exit 0 on a
    fresh route this frame ran (`run`, or `no-tests` where nothing is testable), no skip,
    exactly the context's one ref line, no owed lane, no heal (`test_select.Outcome.healed`)
    and no refused evidence."""
    exact = [(ln.remote_ref, ln.remote_sha, ln.local_sha) for ln in lines] == [(ctx["ref"], ctx["old"], ctx["new"])]
    if rc == BUSY:
        return "busy", "the test lane is busy"
    if rc != 0:
        return ("red" if rc == 1 else "unknown"), f"the frame exited {rc}"
    if skips:
        return "red", f"PROCESS_SKIP {', '.join(sorted(skips))}"
    if not exact:
        return "red", "the ref lines are not the attempt's one exact update"
    route = ran.get("green")
    if route in REUSE_ROUTES:
        return "unknown", f"a publication proof never reuses evidence ({route})"
    if route not in FRESH_ROUTES:
        return "unknown", f"the frame named no fresh green route ({route or 'none'})"
    if ran.get("owed"):
        return "unknown", f"owed on the gate host: {', '.join(ran['owed'])}"
    if ran.get("healed"):
        return "red", "the tests were green only through a heal"
    if ran.get("refusal"):  # the frame would write no stamp for this run: no proof either
        return "unknown", f"the frame refused its evidence: {ran['refusal']}"
    if ran.get("hits"):
        return "unknown", f"a certificate spared the run ({', '.join(ran['hits'])})"
    return "green", None


def hook_verdict(raw: str, root: Path, lines: list, rc: int, skips: set, ran: dict,
                 url: str | None = None) -> int:
    """The pinned frame's proof for this invocation and nonce, written after the final
    authorization under the branch lock — the last cancellation boundary before git sends."""
    try:
        ctx = json.loads(raw)
        home, inv, nonce = Path(ctx["home"]), ctx["invocation"], ctx["nonce"]
        branch = ctx["branch"]
        for k in ("ref", "old", "new"):
            if not isinstance(ctx[k], str):
                raise TypeError(k)
    except (ValueError, KeyError, TypeError) as exc:
        print(f"publish: unreadable context ({exc}) — refused", file=sys.stderr)
        return 1
    if home.resolve() / "scripts" / "process" != Path(__file__).resolve().parent:
        print("publish: the context names another home than this frame's — refused", file=sys.stderr)
        return 1
    import dispatch as d  # noqa: PLC0415  (the controller home's: this frame runs from there)
    if not d.autopilot_flag(home, "execute_publish"):
        print("publish: autopilot.execute_publish is not armed — refused", file=sys.stderr)
        return 1
    try:
        verdict, reason = proof_verdict(root, ctx, lines, rc, skips, ran)
        if verdict == "green" and (not url or url != ctx.get("url")):
            verdict, reason = "red", "the hook's remote URL is not the intent's bound endpoint"
    except Exception as exc:  # noqa: BLE001 — an unjudgeable green is no green
        verdict, reason = "unknown", f"{type(exc).__name__}: {exc}"
    with d._review_slot_lock(home, branch):
        if verdict == "green":
            import report  # noqa: PLC0415
            found = d._load_record(home, branch)
            last = [r for r in journal(d, home, inv) if r.get("kind") == "intent"]
            # refreshed under the lock: a steward hold published while the hook waited counts
            if not report.fetch_reports(home, ctx["url"]):
                reason = "the published reports cannot be refreshed"
            elif found is None or found[1].get("invocation") != inv:
                reason = "the session was stopped or replaced"
            elif not last or last[-1].get("nonce") != nonce:
                reason = "this attempt is not the invocation's newest intent"
            elif hook_state(root) != found[1].get("publish_hook"):
                reason = "the clone's pre-push hook chain is not the one the launch approved"
            else:
                reason = _stopped(home, found[1], ctx["new"], d)
            if reason:
                verdict = "revoked"
        p = proof_path(d, home, inv, nonce)
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps({"invocation": inv, "nonce": nonce, "ref": ctx["ref"], "old": ctx["old"],
                                   "new": ctx["new"], "verdict": verdict, "frame_rc": int(rc),
                                   "route": ran.get("green"), "reason": reason}), encoding="utf-8")
        os.replace(tmp, p)
    if verdict != "green":
        print(f"publish: {verdict}{' — ' + reason if reason else ''} — refused", file=sys.stderr)
        return int(rc) or 1
    return 0


# --- the controller side ------------------------------------------------------------------------

HOOK = """#!/bin/sh
# the pinned process hook of one controller publication (execute_publish.py)
exec {python} {frame} "$@"
"""


def hook_script(home: Path) -> str:
    return HOOK.format(python=shlex.quote(sys.executable),
                       frame=shlex.quote(str(home / "scripts/process/pre_push.py")))


MARGIN_S = 300
CLEANUP_S = 30
TIMEOUT_RC = 124  # the outcome of a transport killed on its deadline: held, never retried


def transport_deadline(wt: Path) -> float:
    """Seconds the transport may take: the frame's gate budget, every configured stack's own
    `timeout` (they run one after another; the default when there is no configuration), the
    longest remote lane `run_timeout`, and a margin — a valid suite never loses its push to the
    deadline."""
    import pre_push  # noqa: PLC0415
    import testing_config  # noqa: PLC0415
    suite = testing_config.DEFAULT_TIMEOUT
    try:
        cfg = testing_config.load(wt) or {}
        stacks = sum(float(st.get("timeout") or testing_config.DEFAULT_TIMEOUT) for st in cfg.get("stacks") or ())
        lanes = [float(ln["run_timeout"]) for ln in (cfg.get("lanes") or {}).values()
                 if isinstance(ln, dict) and ln.get("run_timeout")]
        suite = max([suite, stacks, *lanes])
    except (testing_config.ConfigError, OSError, TypeError, ValueError):
        pass
    return pre_push.GATES_TIMEOUT_S + suite + MARGIN_S


def _group_gone(pgid: int) -> bool:
    try:
        os.killpg(pgid, 0)
    except ProcessLookupError:
        return True
    except OSError:
        return False
    return False


def _transport(root: Path, wt: Path, ctx: dict) -> tuple[int, bool]:
    """(git's exit code, whether the push's process group — the hook and its children — is
    positively gone). On the deadline the whole group is killed; a group that does not end
    is reported as not cleaned, and the controller holds instead of retrying."""
    import signal  # noqa: PLC0415

    import publish_guard  # noqa: PLC0415
    env = publish_guard.push_environment()
    env[CONTEXT_ENV] = json.dumps(ctx)
    with tempfile.TemporaryDirectory(prefix="publish-hooks-") as hooks:
        hook = Path(hooks) / "pre-push"
        hook.write_text(hook_script(root), encoding="utf-8")
        hook.chmod(0o700)
        argv = ["git", "-C", str(wt), "-c", f"core.hooksPath={hooks}", "push", "--porcelain",
                "--no-follow-tags", "--recurse-submodules=no", "origin", f"{ctx['new']}:{ctx['ref']}"]
        proc = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                stdin=subprocess.DEVNULL, env=env, start_new_session=True)
        try:
            out, err = proc.communicate(timeout=transport_deadline(wt))
            rc = proc.returncode
        except subprocess.TimeoutExpired:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except OSError:
                pass
            try:
                out, err = proc.communicate(timeout=CLEANUP_S)
            except subprocess.TimeoutExpired:
                out, err = "", ""
            rc = TIMEOUT_RC
        until = time.monotonic() + CLEANUP_S
        while not _group_gone(proc.pid) and time.monotonic() < until:
            time.sleep(0.1)
        cleaned = _group_gone(proc.pid)
    if rc:
        print(f"publish: push exited {rc}: {((err or out) or '').strip()[-400:]}", file=sys.stderr)
    return rc, cleaned


def _completion(rec: dict, row: dict) -> str | None:
    """The worker's completion result (a path unique to this launch): its digest is the one the
    supervisor recorded at exit, and it names the exit head of a clean exit."""
    import hashlib  # noqa: PLC0415
    try:
        raw = Path(rec["result"]).read_bytes()
        data = json.loads(raw)
    except (OSError, ValueError, KeyError, TypeError):
        return None
    head = row.get("head_at_exit")
    ok = (isinstance(data, dict) and isinstance(head, str) and data.get("head") == head
          and row.get("result_sha256") == hashlib.sha256(raw).hexdigest())
    return head if ok and row.get("dirty_at_exit") == [] else None


def _claimed(rows: list[dict]) -> bool:
    return any(r.get("kind") == "report" for r in rows)


def _reported(rows: list[dict]) -> bool:
    """The claimed line was seen in the report stream (`reported` row): the publication is closed."""
    return any(r.get("kind") == "reported" for r in rows)


def _ancestor(root: Path, a: str, b: str) -> bool:
    return _git(root, "merge-base", "--is-ancestor", a, b).returncode == 0


def publish_one(root: Path, rec: dict, d, codex_run, *, dry_run: bool = False) -> str:
    """One tick's disposition for one controller-published execute record."""
    branch, inv = rec["branch"], rec.get("invocation")
    scope = f"publish:{branch}"

    def hold(reason: str, detail: object = None) -> str:
        d.deliver_hold(root, scope, reason, {"invocation": inv, "why": reason, "detail": detail},
                       stamp=[inv, reason, detail], source="publish", dry_run=dry_run)
        return f"hold:{reason}"

    try:
        row = codex_run.terminal(rec)
    except (OSError, ValueError, KeyError, TypeError):
        return "running"  # not ended: liveness and the chain judge it
    if not isinstance(row, dict) or row.get("outcome") != "completed" or row.get("exit_code") != 0:
        return "not-completed"  # the chain's failed/interrupted routes stand
    if row.get("invocation") not in (None, inv):
        return hold("receipt-names-another-run", row.get("invocation"))
    oid = _completion(rec, row)
    if oid is None:
        return hold("no-completion-result", row.get("head_at_exit"))  # U2.4 holds it too
    rows = journal(d, root, inv)
    ref = f"refs/heads/{branch}"
    intents = [r for r in rows if r.get("kind") == "intent"]
    wt = Path(rec["worktree"])
    url, why = endpoint(root, wt)
    if url is None:
        return hold("endpoint-unsupported", why)  # before any transport
    if any(r.get("url") != url for r in intents):
        return hold("endpoint-changed", url)
    if _claimed(rows):
        return _confirm_report(root, rec, rows, d, hold, url, dry_run=dry_run)
    state, tip = remote_read(root, branch, url)
    if state != "ok":
        return hold("remote-unread")
    outcomes = {r.get("nonce"): r for r in rows if r.get("kind") == "outcome"}
    landed = [r for r in intents if (outcomes.get(r["nonce"]) or {}).get("rc") == 0]
    if landed:
        # a recorded successful transport is final: only an exact read of that commit recovers
        # the report; any other remote state holds and nothing is pushed again
        last = landed[-1]
        if tip == last["new"] == oid and (read_proof(d, root, last) or {}).get("verdict") == "green":
            return _report(root, rec, oid, last, d, hold, url, dry_run=dry_run)
        return hold("remote-changed-after-publication", {"nonce": last["nonce"], "tip": tip})
    if intents:
        last = intents[-1]
        outcome = outcomes.get(last["nonce"])
        proof = read_proof(d, root, last)
        green = bool(proof) and proof.get("verdict") == "green"
        if outcome is None:
            # a tick died between the intent and the outcome: whatever git or the hook did is
            # unknown (a push that landed, a hook still running) — hold, never retry
            if tip == oid and green:
                return hold("transport-unrecorded", last["nonce"])
            if tip == oid:
                return hold("remote-equals-oid-without-green-proof", last["nonce"])  # a foreign publisher
            return hold("transport-outcome-missing", last["nonce"])
        if tip == oid:
            return hold("remote-equals-oid-after-failed-transport", last["nonce"])
        if (tip or ZERO) != last["old"]:
            return hold("remote-moved", tip)
        if outcome.get("rc") == TIMEOUT_RC:
            return hold("transport-timeout", last["nonce"])  # descendants may outlive git: no retry
        if outcome.get("cleaned") is not True:
            return hold("transport-cleanup-unconfirmed", last["nonce"])
        if proof and proof.get("verdict") not in ("green", "busy"):
            # red, unknown (owed, unattributed) or revoked: never re-run
            return hold(f"frame-{proof['verdict']}", {"nonce": last["nonce"], "reason": proof.get("reason")})
        # a recorded failed transport against the unchanged old ref, its process group gone: a
        # rejecting remote, or a hook that died before its proof — the one fresh attempt; a busy
        # lane waits without counting
        counted = [r for r in intents if (read_proof(d, root, r) or {}).get("verdict") != "busy"]
        if len(counted) >= MAX_ATTEMPTS:
            return hold("transport-failed", [r.get("nonce") for r in counted])
    elif tip == oid:
        return hold("already-current")
    if tip is not None and _git(root, "merge-base", "--is-ancestor", tip, oid).returncode != 0:
        return hold("remote-diverged", tip)
    # the bound execute base (origin's branch commit when the phase started, `""` when it was
    # not there): the commit must lie strictly ahead of it — not of the launch HEAD, so a
    # restarted execute whose work was already committed still publishes — and keep the
    # launch HEAD (no commits dropped)
    base, start = rec.get("publish_base"), rec.get("start_head")
    if not isinstance(base, str) or (base and (base == oid or not _ancestor(root, base, oid))):
        return hold("not-ahead-of-base", base)
    if not start or not _ancestor(root, start, oid):
        return hold("launch-head-dropped", start)
    if dry_run:
        return "would-publish"
    nonce = uuid.uuid4().hex
    intent = {"kind": "intent", "invocation": inv, "nonce": nonce, "branch": branch, "ref": ref,
              "old": tip or ZERO, "new": oid, "url": url, "at": int(time.time())}
    import report  # noqa: PLC0415
    if not report.fetch_reports(root, url):
        return hold("reports-unrefreshed")
    with d._review_slot_lock(root, branch):
        found = d._load_record(root, branch)
        if found is None or found[1].get("invocation") != inv:
            return "stopped"
        if hook_state(wt) != found[1].get("publish_hook"):
            return hold("hook-changed", hook_state(wt))  # the pinned hook would replace another chain
        reason = _stopped(root, found[1], oid, d)
        if reason:
            return hold("revoked-before-transport", reason)
        _append(d, root, intent)
    ctx = {"v": 1, "home": str(root),
           **{k: intent[k] for k in ("invocation", "nonce", "branch", "ref", "old", "new", "url")}}
    rc, cleaned = _transport(root, wt, ctx)
    _append(d, root, {"kind": "outcome", "invocation": inv, "nonce": nonce, "rc": rc, "cleaned": cleaned})
    proof = read_proof(d, root, intent)
    if rc != 0:
        if proof and proof.get("verdict") not in ("green", "busy"):
            return hold(f"frame-{proof['verdict']}", {"nonce": nonce, "reason": proof.get("reason")})
        if rc == TIMEOUT_RC:
            return hold("transport-timeout", nonce)
        if not cleaned:
            return hold("transport-cleanup-unconfirmed", nonce)
        return "transport-refused"  # the next tick: one fresh guarded attempt, then a hold
    state, tip = remote_read(root, branch, url)
    if state != "ok":
        return hold("remote-unread")
    if tip != oid or not proof or proof.get("verdict") != "green":
        return hold("transport-not-proven", {"rc": rc, "tip": tip, "proof": (proof or {}).get("verdict")})
    return _report(root, rec, oid, intent, d, hold, url, dry_run=dry_run)


def _verified(root: Path, rec: dict, oid: str, intent: dict, d, hold, url: str) -> str | None:
    """Under the branch lock: the checks every append of the `pushed` line runs (the first and
    any replay) — the same invocation, a recorded outcome rc 0 and a green proof for this
    attempt, origin exactly at the commit (read, then revocation checked again). None: append;
    else the hold's disposition."""
    branch, inv = rec["branch"], rec["invocation"]
    found = d._load_record(root, branch)
    if found is None or found[1].get("invocation") != inv:
        return hold("stopped-after-transport", intent["nonce"])
    rows = journal(d, root, inv)
    if not any(r.get("kind") == "outcome" and r.get("nonce") == intent["nonce"] and r.get("rc") == 0 for r in rows):
        return hold("report-without-transport", intent["nonce"])
    proof = read_proof(d, root, intent) or {}
    if proof.get("verdict") != "green" or proof.get("new") != oid or intent.get("new") != oid:
        return hold("report-without-proof", intent["nonce"])
    reason = _stopped(root, found[1], oid, d)
    if reason:
        return hold("revoked-after-transport", reason)
    state, tip = remote_read(root, branch, url)
    if state != "ok" or tip != oid:
        return hold("remote-changed-before-report", tip)
    reason = _stopped(root, found[1], oid, d)  # again: nothing changed during the read
    if reason:
        return hold("revoked-after-transport", reason)
    return None


def _close(root: Path, rec: dict, nonce: str, d, *, dry_run: bool) -> str:
    """The line is visible: the journal closes the publication and the hold settles."""
    if not dry_run:
        if not _reported(journal(d, root, rec["invocation"])):
            _append(d, root, {"kind": "reported", "invocation": rec["invocation"], "nonce": nonce})
    d.settle(root, "publish", f"publish:{rec['branch']}", "completed", dry_run=dry_run)
    return "reported"


def _visible(root: Path, inv: str) -> bool:
    import report  # noqa: PLC0415
    return any(r.get("state") == "pushed" and r.get("invocation") == inv for r in report.read_reports(root))


def _report(root: Path, rec: dict, oid: str, intent: dict, d, hold, url: str, *, dry_run: bool) -> str:
    import report  # noqa: PLC0415
    branch, inv = rec["branch"], rec["invocation"]
    if dry_run:
        return "would-report"
    with d._review_slot_lock(root, branch):
        held = _verified(root, rec, oid, intent, d, hold, url)
        if held:
            return held
        if _claimed(journal(d, root, inv)):
            return "reported"
        # the verified identity (branch, oid), never the worktree's live HEAD
        line = report.make_report(Path(rec["worktree"]), "pushed", issue=rec.get("issue"), worker=branch,
                                  note=f"published by the controller ({intent['nonce'][:12]})",
                                  model=rec.get("model"), effort=rec.get("effort"), _checkout=(branch, oid),
                                  run_id=rec.get("run_id"),
                                  extra={"invocation": inv, "nonce": intent["nonce"], "phase": "execute",
                                         "publisher": "controller", "branch": branch, "head": oid})
        # the once-only key and the durable source of the line: claimed in the journal with the
        # whole line before the stream has it; the claim stays pending (on the board) until the
        # line is seen, and a replay runs these same checks (`_confirm_report`)
        _append(d, root, {"kind": "report", "invocation": inv, "nonce": intent["nonce"], "head": oid,
                          "line": line})
        report.append_report(Path(rec["worktree"]), line)
    if not _visible(root, inv):
        return hold("report-claimed-not-visible", intent["nonce"])
    return _close(root, rec, intent["nonce"], d, dry_run=dry_run)


def _confirm_report(root: Path, rec: dict, rows: list[dict], d, hold, url: str, *, dry_run: bool) -> str:
    """A claimed report: the line is in the report stream (closed), or it is not — a crash
    between the claim and the line, or a trimmed stream: the journal's own line is appended
    again (idempotent by invocation) only after the same checks as the first append; any
    mismatch holds. A claim without its line holds."""
    import report  # noqa: PLC0415
    inv = rec.get("invocation")
    claim = next(r for r in rows if r.get("kind") == "report")
    if _visible(root, inv):
        return _close(root, rec, claim.get("nonce"), d, dry_run=dry_run)
    line = claim.get("line")
    intent = next((r for r in rows if r.get("kind") == "intent" and r.get("nonce") == claim.get("nonce")), None)
    if (not isinstance(line, dict) or intent is None or line.get("invocation") != inv
            or line.get("state") != "pushed" or line.get("head") != claim.get("head")):
        return hold("report-claimed-not-visible", claim.get("nonce"))
    if dry_run:
        return "would-report"
    with d._review_slot_lock(root, rec["branch"]):
        held = _verified(root, rec, claim["head"], intent, d, hold, url)
        if held:
            return held
        if not _visible(root, inv):
            report.append_report(Path(rec["worktree"]), line)
    if not _visible(root, inv):
        return hold("report-claimed-not-visible", claim.get("nonce"))
    return _close(root, rec, claim.get("nonce"), d, dry_run=dry_run)


def open_publications(root: Path, d) -> list[dict]:
    """The newest invocation per branch in the journal that has an intent and whose report line
    was not yet seen (`reported`): an open publication, whatever its record became — a pending
    claim included. No journal: none (flags off)."""
    p = _journal_path(d, root)
    if not p.exists():
        return []
    newest: dict[str, str] = {}
    by_inv: dict[str, list[dict]] = {}
    for row in journal_rows(d, root):
        inv = row.get("invocation")
        by_inv.setdefault(inv, []).append(row)
        if row.get("kind") == "intent":
            newest[row.get("branch")] = inv
    out = []
    for branch, inv in newest.items():
        rows = by_inv[inv]
        if _reported(rows):  # a claim stays open until its line was seen in the stream
            continue
        last = rows[-1]
        out.append({"branch": branch, "invocation": inv, "last": last.get("kind"),
                    "rc": last.get("rc"), "new": next(r["new"] for r in rows if r.get("kind") == "intent")})
    return out


def tick(root: Path, d, *, dry_run: bool = False) -> dict[str, str]:
    """The `execute_publish` tick step. Only records the flag chose at launch carry
    `publisher=controller`: flags off, no record does, and no journal exists."""
    import _dispatch_codex as codex_run  # noqa: PLC0415
    out: dict[str, str] = {}
    try:
        snapshot = list(d.records(root))
    except Exception:  # noqa: BLE001 — as `_autopilot_exit_holds`: the chain holds a damaged scan
        return out
    ours = [r for r in snapshot if r.get("publisher") == "controller"]
    live = {(r.get("branch"), r.get("invocation")) for r in ours}
    try:
        orphans = [o for o in open_publications(root, d) if (o["branch"], o["invocation"]) not in live]
    except (OSError, ValueError) as exc:
        d.deliver_hold(root, "publish:journal", "journal-unreadable", str(exc), stamp=[str(exc)],
                       source="publish", dry_run=dry_run)
        return {"journal": "hold:journal-unreadable"}
    for o in orphans:  # stopped or retired with a publication open: visible, never published
        d.deliver_hold(root, f"publish:{o['branch']}", "publication-without-session",
                       {"invocation": o["invocation"], "why": f"last row {o['last']}", "new": o["new"]},
                       stamp=[o["invocation"], o["last"]], source="publish", dry_run=dry_run)
        out[o["branch"]] = "hold:publication-without-session"
    if not ours:
        return out
    armed = d.autopilot_flag(root, "execute_publish")
    for rec in ours:
        if not armed:
            d.deliver_hold(root, f"publish:{rec.get('branch')}", "flag-disarmed",
                           {"invocation": rec.get("invocation"), "why": "autopilot.execute_publish is off"},
                           stamp=[rec.get("invocation")], source="publish", dry_run=dry_run)
            out[rec["branch"]] = "hold:flag-disarmed"
            continue
        try:
            out[rec["branch"]] = publish_one(root, rec, d, codex_run, dry_run=dry_run)
        except Exception as exc:  # noqa: BLE001 — fail closed: a hold, never a push
            d.deliver_hold(root, f"publish:{rec.get('branch')}", "publish-unknown",
                           {"invocation": rec.get("invocation"), "why": f"{type(exc).__name__}: {exc}"},
                           stamp=[rec.get("invocation"), str(exc)], source="publish", dry_run=dry_run)
            out[rec["branch"]] = "hold:publish-unknown"
    return out


COMPLETION_DIR = ".process-work/publish"  # git-ignored (`.process-work/.gitignore`), inside the worktree


def completion_path(wt: Path) -> Path | None:
    """A launch-unique completion path inside the worker's worktree (the one place a sandboxed
    `workspace-write` worker may write), verified git-ignored there — so the result never
    dirties the exit receipt. None when git does not ignore it (a project without the
    template's ignore line): no controller publication."""
    folder = wt / COMPLETION_DIR
    try:
        folder.mkdir(parents=True, exist_ok=True)
    except OSError:
        return None
    path = folder / f"completion-{uuid.uuid4().hex}.json"
    rel = path.relative_to(wt).as_posix()
    return path if _git(wt, "check-ignore", "-q", "--no-index", rel).returncode == 0 else None


def launch_plan(root: Path, d, wt: Path, *, harness: str | None, phase: str, quick: bool, warm: bool,
                remote: bool, base: str | None = "") -> tuple[dict | None, str | None]:
    """At launch: (the record's fields, None) when the controller publishes this run — the
    publisher, the completion path (`result`), the approved hook chain (`publish_hook`,
    rechecked before transport and at the final authorization) and the bound execute base
    (`publish_base`: `base`, origin's branch commit at the phase start; None = origin could not
    be read at launch, which keeps the worker route) — else (None, why):
    why is None when the flag is off or the run is no candidate (the base), and names the
    reason when the flag is armed but this run keeps the worker route.
    `publisher=controller` needs: the flag armed, a local supervised Codex execute (not quick,
    warm or remote), the controller home's frame, a clone whose effective pre-push hook is the
    standalone guard or none (the pinned hook would replace any other chain), no scoped test
    lane (its remote run names no bound green yet), and a verified ignored completion path."""
    if not (harness == "codex" and phase == "execute" and not (quick or warm or remote)
            and d.autopilot_flag(root, "execute_publish")):
        return None, None
    if not (root / "scripts/process/pre_push.py").is_file():
        return None, "the controller checkout has no pre_push.py"
    state = hook_state(wt)
    if state not in ("guard", "none"):
        return None, "the clone runs another pre-push hook chain than the standalone guard"
    import testing_config  # noqa: PLC0415
    try:
        cfg = testing_config.load(wt) or {}
    except testing_config.ConfigError as exc:
        return None, f"the testing configuration cannot be read ({exc})"
    if cfg.get("scoped_lane"):
        return None, "a scoped test lane is configured"
    if not isinstance(base, str):  # an unread base is no "not on origin": never republish a tip
        return None, "origin's branch commit could not be read at launch"
    path = completion_path(wt)
    if path is None:
        return None, f"{COMPLETION_DIR}/ completion files are not git-ignored in the worktree"
    return {"publisher": "controller", "result": str(path), "publish_hook": state, "publish_base": base}, None
