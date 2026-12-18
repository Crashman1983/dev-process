"""Committed selection policy, local arming and the full-run safety net."""
import base64
import json
import os
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from test_select_shadow_policy import (
    _branch, _cfg, _git, _main, _write, testing_config, ts,
)
from test_select_shadow_policy import repo as repo

certificate = ts.certificate
SEL = ts.__file__
CHILD = [sys.executable, "-c", "import pathlib, sys; pathlib.Path(sys.argv[1]).write_text(' '.join(sys.argv[2:]))"]


def _opt_in(**kwargs):
    raw = _cfg(merge_scope=[sys.executable, "scope.py"])
    raw["train_select"] = {
        "select_stacks": ["app", "web"], "full_paths": [], "full_stages": ["unit"], **kwargs,
    }
    return raw


def test_no_train_select_keeps_the_parsed_dict():
    raw = _opt_in()
    del raw["train_select"]
    assert testing_config.parse(raw) == testing_config.parse({k: v for k, v in raw.items() if k != "select_shadow"})
    assert "train_select" not in testing_config.parse(raw)
    assert testing_config.selection_inputs(testing_config.parse(raw)) == (frozenset(), ())


@pytest.mark.parametrize(("field", "value"), [
    ("select_stacks", None), ("select_stacks", ["missing"]),
    ("full_paths", None), ("full_stages", None), ("full_stages", ["a", "a"]),
    ("full_stages", ["-a"]), ("max_age_hours", float("inf")), ("max_age_hours", True),
    ("max_age_hours", 169), ("config_files", {"app": ["../settings.ini"]}),
    ("config_files", {"unknown": ["settings.ini"]}), ("bogus", True),
    ("merge_scope", None), ("merge_suite", None),
])
def test_malformed_train_select_is_a_config_error(field, value):
    raw = _opt_in()
    if field in ("merge_scope", "merge_suite"):
        del raw[field]
    elif value is None:
        del raw["train_select"][field]
    else:
        raw["train_select"][field] = value
    with pytest.raises(testing_config.ConfigError, match=field):
        testing_config.parse(raw)


@pytest.mark.parametrize("pattern", [
    ts.quiet.BOOKKEEPING + "**", "**/NOTICE.md", "{area}/**", "*/NOTICE.md", "[ab]/**",
    "./docs/**", "../docs/**", "/docs/**", "docs/../**", "docs/hi\\bye",
])
def test_full_paths_cannot_cover_bookkeeping(pattern):
    with pytest.raises(testing_config.ConfigError, match=r"train_select\.full_paths"):
        testing_config.parse(_opt_in(full_paths=[pattern]))


def test_canonical_train_select_keeps_the_stack_hash():
    raw = _opt_in(full_paths=["docs/**", "README.md"], full_stages=["unit", "lint"],
                  config_files={"app": ["pytest.ini"]})
    parsed = testing_config.parse(raw)
    assert parsed["train_select"] == {
        "full_paths": ["docs/**", "README.md"], "full_stages": ["lint", "unit"],
        "select_stacks": ["app", "web"], "config_files": {"app": ["pytest.ini"]}, "max_age_hours": 26,
    }
    assert parsed["stacks"] == testing_config.parse(_cfg())["stacks"]


@pytest.fixture
def opted(repo, tmp_path):
    _write(repo, testing_config.CONFIG, json.dumps(_opt_in()))
    _write(repo, "scope.py", 'print("unit")\n')
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "opt in")
    _git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
    wt = _branch(repo, tmp_path, "topic", "app/pay/x.py")
    return repo, wt


def _arm_path(repo):
    return repo / ".git/process-train/select-arm.json"


def _blind(repo, cfg):
    _write(repo, ".git/process-train/select-arm.json", json.dumps({
        "v": 1, "mode": "blind", "t": datetime.now(timezone.utc).isoformat(),
        "digest": ts.policy_digest(cfg), "why": "operator consent",
    }))


@pytest.mark.parametrize("problem", ["missing", "symlink", "oversize", "bad-json", "version",
                                     "mode", "evidence", "off", "digest"])
def test_no_valid_arm_record_means_full(opted, problem):
    repo, wt = opted
    cfg = testing_config.load(repo)
    path = _arm_path(repo)
    if problem != "missing":
        _blind(repo, cfg)
        row = json.loads(path.read_text())
        if problem == "symlink":
            target = path.rename(path.with_suffix(".target"))
            path.symlink_to(target)
        elif problem in ("oversize", "bad-json"):
            path.write_text("x" * (65537 if problem == "oversize" else 1))
        else:
            field, value = {
                "version": ("v", 2), "mode": ("mode", "unknown"), "evidence": ("mode", "evidence"),
                "off": ("mode", "off"), "digest": ("digest", "0" * 64),
            }[problem]
            path.write_text(json.dumps({**row, field: value}))
    messages = []
    assert ts.train_selection(repo, wt, _main(repo), cfg, log=messages.append) is None
    assert messages and messages[-1].startswith("selection: off")


def test_plain_arm_requires_explicit_blind_consent(opted, monkeypatch, capsys):
    repo, _ = opted
    monkeypatch.chdir(repo)
    _blind(repo, testing_config.load(repo))
    before = _arm_path(repo).read_bytes()
    assert ts.main(["arm"]) == 1
    assert "--without-evidence --why" in capsys.readouterr().err
    assert _arm_path(repo).read_bytes() == before


def test_arm_without_evidence_says_the_risk(opted, monkeypatch, capsys):
    repo, _ = opted
    monkeypatch.chdir(repo)
    assert ts.main(["arm", "--without-evidence"]) == 2
    assert not _arm_path(repo).exists()
    assert ts.main(["arm", "--without-evidence", "--why", "accepted"]) == 0
    assert json.loads(_arm_path(repo).read_text())["mode"] == "blind"
    out = capsys.readouterr().out
    assert all(word in out for word in ("after the merge", "suspect", "Deploy only"))


@pytest.mark.parametrize("dirty", [False, True])
def test_arm_needs_a_committed_key(repo, monkeypatch, dirty):
    monkeypatch.chdir(repo)
    if dirty:
        _write(repo, testing_config.CONFIG, json.dumps(_opt_in()))
        _git(repo, "commit", "-qam", "opt in")
        _write(repo, testing_config.CONFIG, json.dumps(_opt_in()) + "\n")
    assert ts.main(["arm", "--without-evidence", "--why", "consent"]) == 2
    assert not _arm_path(repo).exists()


@pytest.mark.parametrize("rewrite_fails", [False, True])
def test_disarm_switches_off_even_when_the_write_fails(opted, monkeypatch, rewrite_fails):
    repo, wt = opted
    monkeypatch.chdir(repo)
    cfg = testing_config.load(repo)
    _blind(repo, cfg)
    if rewrite_fails:
        def fail(*args):
            raise OSError("read-only")
        monkeypatch.setattr(ts.os, "replace", fail)
    assert ts.main(["disarm"]) == 0
    assert ts.train_selection(repo, wt, _main(repo), cfg) is None
    if rewrite_fails:
        assert not _arm_path(repo).exists()


def test_a_failed_disarm_is_loud(opted, monkeypatch, capsys):
    repo, _ = opted
    monkeypatch.chdir(repo)
    _arm_path(repo).mkdir(parents=True)
    assert ts.main(["disarm"]) == 1
    assert str(_arm_path(repo)) in capsys.readouterr().err


def _record_path(repo):
    return repo / ".git/process-nightly/full.json"


def _record(repo, *, result="green", **changes):
    import time

    cfg = testing_config.load(repo)
    head = _main(repo)
    now = time.time()
    row = {
        "v": 1, "result": result, "head": head, "green_head": head, "started": now,
        "ended": now, "tree": ts.certificate.evidence_tree(repo), "writer": "test_select nightly",
        "evidence": ts.merge_certificate_evidence(repo, cfg), "stages": ["unit"], "proved_stages": ["unit"],
        **changes,
    }
    _write(repo, ".git/process-nightly/full.json", json.dumps(row))
    return row


@pytest.mark.parametrize("problem", ["missing", "unreadable", "red", "unjudged", "running", "stale",
                                     "future", "foreign", "suite", "lane", "unproved", "subset"])
def test_an_unhealthy_record_means_full(opted, monkeypatch, problem):
    import time

    repo, wt = opted
    cfg = testing_config.load(repo)
    _blind(repo, cfg)
    now = time.time()
    monkeypatch.setattr(ts.time, "time", lambda: now)
    if problem not in ("missing", "unreadable"):
        evidence = ts.merge_certificate_evidence(repo, cfg)
        changes = {
            "stale": {"ended": now - 26 * 3600 - 1}, "future": {"ended": now + 301},
            "foreign": {"head": "1" * 40, "green_head": "1" * 40},
            "suite": {"evidence": "other\nscope=unit"},
            "lane": {"evidence": evidence + "\nlanes=other"},
            "unproved": {"proved_stages": None}, "subset": {"proved_stages": ["other"]},
            "red": {"result": "red"}, "unjudged": {"result": "unjudged"}, "running": {"result": "running"},
        }[problem]
        _record(repo, **changes)
    if problem == "unreadable":
        _write(repo, ".git/process-nightly/full.json", "not json")
    notes = []
    assert ts.train_selection(repo, wt, _main(repo), cfg, log=notes.append) is None
    assert "fresh" in notes[-1]


def test_an_armed_healthy_selection_narrows(opted):
    repo, wt = opted
    cfg = testing_config.load(repo)
    _blind(repo, cfg)
    _record(repo)
    sel = ts.train_selection(repo, wt, _main(repo), cfg)
    assert sel.selected == {"app": ["tests/app/pay"], "web": []}
    assert sel.evidence.splitlines()[-1].startswith("select=")
    assert ts.decode_selection(sel.env["PROCESS_TEST_SELECT"])["stacks"] == sel.selected
    assert sel.rebind(repo, cfg).tree == ts.certificate.evidence_tree(repo)


def test_a_selected_run_never_records_green(opted):
    repo, _ = opted
    evidence = ts.merge_certificate_evidence(repo, testing_config.load(repo)) + "\nselect=selected"
    tree = ts.certificate.evidence_tree(repo)
    assert ts.certificate.write(repo, "merge", evidence, before_tree=tree, writer="test_select nightly")[0]
    assert not ts.record_full_run(repo, tree, evidence, "green", proved_stages=["unit"])
    assert not _record_path(repo).exists()


def _exec(root, out, *opts, cwd=None, value=None, cmd=None):
    env = {**os.environ}
    env.pop(ts.flakes.SELECT_ENV, None)
    if value is not None:
        env[ts.flakes.SELECT_ENV] = value
    argv = [sys.executable, str(SEL), "exec", *opts, "--", *(cmd or [*CHILD, str(out), "{paths}"])]
    return subprocess.run(argv, cwd=cwd or root, capture_output=True, text=True, env=env)


def test_exec_runs_full_on_any_doubt(repo, tmp_path):
    out = tmp_path / "out"
    r = _exec(repo, out, "--stack", "app", "--all", "tests/")
    assert r.returncode == 0 and out.read_text() == "tests/", r.stderr
    r = _exec(repo, out, "--stack", "app")
    assert r.returncode == 0 and out.read_text() == ""


def test_exec_narrows_on_a_valid_selection(repo, tmp_path):
    out = tmp_path / "out"
    tree = certificate.evidence_tree(repo)
    value = ts.encode_selection(tree, {"app": ["tests/app/pay", "-odd/test_x.py"], "web": "full"})
    r = _exec(repo, out, "--stack", "app", "--all", "ALL", cwd=repo / "app", value=value)
    assert r.returncode == 0 and out.read_text() == "../tests/app/pay ../-odd/test_x.py", r.stderr
    r = _exec(repo, out, "--stack", "app", value=ts.encode_selection(tree, {"app": ["-x"]}))
    assert out.read_text() == "./-x"


def test_empty_list_runs_nothing_and_exits_0(repo, tmp_path):
    out = tmp_path / "out"
    value = ts.encode_selection(certificate.evidence_tree(repo), {"app": []})
    r = _exec(repo, out, "--stack", "app", "--all", "ALL", value=value)
    assert r.returncode == 0 and not out.exists() and "skipped" in r.stdout


def test_full_or_missing_stack_runs_all(repo, tmp_path):
    out = tmp_path / "out"
    tree = certificate.evidence_tree(repo)
    for stacks in ({"app": "full"}, {"web": []}):
        r = _exec(repo, out, "--stack", "app", "--all", "ALL", value=ts.encode_selection(tree, stacks))
        assert r.returncode == 0 and out.read_text() == "ALL"


@pytest.mark.parametrize("value", [
    '{"v":1,"tree":"x","stacks":{}}', "v1.%%%", "v1." + base64.urlsafe_b64encode(b'{"v":true,"tree":"t","stacks":{}}').decode(),
    "v1." + base64.urlsafe_b64encode(b'{"v":2,"tree":"t","stacks":{}}').decode(),
    "v1." + base64.urlsafe_b64encode(b'{"v":1,"tree":null,"stacks":{"app":["a"]}}').decode(),
])
def test_malformed_runs_all_and_warns(repo, tmp_path, value):
    out = tmp_path / "out"
    r = _exec(repo, out, "--stack", "app", "--all", "ALL", value=value)
    assert r.returncode == 0 and out.read_text() == "ALL" and "warning" in r.stderr


@pytest.mark.parametrize("target", ["/etc/x", "../x"])
def test_a_target_leaving_the_checkout_runs_all(repo, tmp_path, target):
    out = tmp_path / "out"
    value = ts.encode_selection(certificate.evidence_tree(repo), {"app": [target]})
    r = _exec(repo, out, "--stack", "app", "--all", "ALL", value=value)
    assert out.read_text() == "ALL" and "warning" in r.stderr


def test_tree_mismatch_runs_all(repo, tmp_path):
    out = tmp_path / "out"
    r = _exec(repo, out, "--stack", "app", "--all", "ALL", value=ts.encode_selection("0" * 40, {"app": ["a"]}))
    assert out.read_text() == "ALL" and "another tree" in r.stderr


def test_paths_placeholder_required_once(repo, tmp_path):
    out = tmp_path / "out"
    r = _exec(repo, out, "--stack", "app", cmd=[*CHILD, str(out)])
    assert r.returncode == 2
    r = _exec(repo, out, "--stack", "app", cmd=[*CHILD, str(out), "{paths}", "{paths}"])
    assert r.returncode == 2 and not out.exists()


def test_empty_command_exits_2(repo, tmp_path):
    assert _exec(repo, tmp_path / "o", "--stack", "app", cmd=["{paths}"]).returncode == 2


def test_runs_without_a_config_file_and_splits_at_first_dashes(repo, tmp_path):
    _git(repo, "rm", "-q", "docs/process/testing.local.json")
    _git(repo, "commit", "-qm", "no config")
    out = tmp_path / "out"
    r = _exec(repo, out, "--stack", "app", "--all", "A", cmd=[*CHILD, str(out), "--", "{paths}"])
    assert r.returncode == 0 and out.read_text() == "-- A", r.stderr


def test_exit_code_passes_through(repo, tmp_path):
    r = _exec(repo, tmp_path / "o", "--stack", "app", cmd=[sys.executable, "-c", "raise SystemExit(3)", "{paths}"])
    assert r.returncode == 3


def test_escape_regex_option(repo, tmp_path):
    out = tmp_path / "out"
    value = ts.encode_selection(certificate.evidence_tree(repo), {"web": ["web/src/users/[id]/page.test.ts"]})
    _exec(repo, out, "--stack", "web", "--escape", "regex", value=value)
    assert out.read_text() == r"web/src/users/\[id\]/page\.test\.ts"
    _exec(repo, out, "--stack", "web", value=value)
    assert out.read_text() == "web/src/users/[id]/page.test.ts"


# --- T5: nightly, the record, and the whole cycle --------------------------------------------------

NIGHT_SUITE = """\
import os
import subprocess
import time
from pathlib import Path

git = lambda *a: subprocess.check_output(["git", *a], text=True).strip()
folder = Path(git("rev-parse", "--absolute-git-dir")) / "merge-suite"
folder.mkdir(exist_ok=True)
with open(os.environ["NIGHT_LOG"], "a") as out:
    print(git("rev-parse", "HEAD"), bool(os.environ.get("PROCESS_TEST_SELECT")), file=out)
mode = os.environ.get("NIGHT_MODE")
if mode == "timeout":
    time.sleep(30)
stages = ["unit"] if mode == "subset" else ["unit", "lint"]
(folder / "stages").write_text(" ".join(stages))
for stage in stages:
    if mode == "missing" and stage == "lint":
        continue
    now = time.time()
    marker = folder / f"{stage}.time"
    marker.write_text(f"{now} {now} 0\\n")
    if mode == "stale" and stage == "lint":
        os.utime(marker, (now - 3600, now - 3600))
raise SystemExit(1 if mode == "red" else 0)
"""


@pytest.fixture
def nightly_repo(repo, tmp_path, monkeypatch):
    import shlex

    raw = _opt_in(full_stages=["unit", "lint"])
    raw["merge_suite"] = f"{shlex.quote(sys.executable)} suite.py"
    raw["merge_scope"] = ["printf", "unit lint"]
    _write(repo, testing_config.CONFIG, json.dumps(raw))
    _write(repo, "suite.py", NIGHT_SUITE)
    _write(repo, ".gitignore", "collision.md\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "nightly recipe")
    origin = tmp_path / "origin.git"
    _git(repo, "clone", "-q", "--bare", str(repo), str(origin))
    _git(repo, "remote", "add", "origin", str(origin))
    _git(repo, "fetch", "-q", "origin")
    monkeypatch.chdir(repo)
    monkeypatch.setenv("NIGHT_LOG", str(tmp_path / "night.log"))
    monkeypatch.setenv("PROCESS_LANE_DIR", str(tmp_path / "lanes"))
    return repo


def _night_log():
    path = Path(os.environ["NIGHT_LOG"])
    return path.read_text().splitlines() if path.exists() else []


def _advance_origin(repo, tmp_path, rel="docs/advance.md"):
    clone = tmp_path / "advance"
    _git(repo, "clone", "-q", _git(repo, "remote", "get-url", "origin"), str(clone))
    _git(clone, "config", "user.name", "test")
    _git(clone, "config", "user.email", "test@example.com")
    _git(clone, "config", "commit.gpgsign", "false")
    _write(clone, rel, "origin content\n")
    _git(clone, "add", "-f", rel)
    _git(clone, "commit", "-qm", "advance origin")
    _git(clone, "push", "-q", "origin", "main")
    return _main(clone)


def test_a_green_nightly_sets_the_green_head(nightly_repo, monkeypatch):
    import train

    repo = nightly_repo
    real = ts.run
    timeouts = []

    def observe(*args, **kwargs):
        timeouts.append(kwargs["timeout"])
        return real(*args, **kwargs)

    monkeypatch.setattr(ts, "run", observe)
    assert ts.main(["nightly"]) == 0
    row = ts.read_record(repo)
    assert row["result"] == "green"
    assert row["head"] == row["green_head"] == _main(repo)
    assert row["proved_stages"] == ["lint", "unit"]
    assert timeouts == [train.DEFAULT_SUITE_TIMEOUT]
    assert ts.main(["nightly", "--status"]) == 0


def test_a_red_nightly_switches_off_and_keeps_the_green_head(nightly_repo, tmp_path, monkeypatch):
    repo = nightly_repo
    assert ts.main(["nightly"]) == 0
    green = _main(repo)
    tip = _advance_origin(repo, tmp_path)
    monkeypatch.setenv("NIGHT_MODE", "red")
    assert ts.main(["nightly"]) == 1
    row = ts.read_record(repo)
    assert (row["result"], row["head"], row["green_head"]) == ("red", tip, green)


def test_nightly_yields_to_a_train(nightly_repo, tmp_path):
    import train

    repo = nightly_repo
    before = _main(repo)
    _advance_origin(repo, tmp_path)
    with train._TrainLock(repo):
        run = subprocess.run([sys.executable, SEL, "nightly"], cwd=repo, capture_output=True, text=True)
    assert run.returncode == 75, run.stdout + run.stderr
    assert _main(repo) == _git(repo, "rev-parse", "origin/main") == before
    assert not _git(repo, "status", "--porcelain") and not _record_path(repo).exists()
    assert not _night_log()


@pytest.mark.parametrize("reason", ["dirty", "location", "branch", "fetch", "collision"])
def test_nightly_refuses_an_unusable_checkout_or_tip(nightly_repo, tmp_path, monkeypatch, reason):
    import train

    repo = nightly_repo
    if reason == "dirty":
        _write(repo, "app/pay/x.py", "dirty\n")
    elif reason == "location":
        monkeypatch.setattr(train, "_train_location", lambda root: "wrong location")
    elif reason == "branch":
        _git(repo, "switch", "-qc", "topic")
    elif reason == "fetch":
        _git(repo, "remote", "set-url", "origin", str(tmp_path / "missing"))
    else:
        _advance_origin(repo, tmp_path, "collision.md")
        _write(repo, "collision.md", "local ignored content\n")
    before = _git(repo, "rev-parse", "HEAD")
    status = _git(repo, "status", "--porcelain")
    path = _record_path(repo)
    _write(repo, ".git/process-nightly/full.json", "prior record")
    assert ts.main(["nightly"]) == 2
    assert _git(repo, "rev-parse", "HEAD") == before
    assert _git(repo, "status", "--porcelain") == status
    assert path.read_text() == "prior record"
    assert not _night_log()
    if reason == "collision":
        assert (repo / "collision.md").read_text() == "local ignored content\n"


def test_nightly_never_runs_a_selection(nightly_repo, monkeypatch):
    monkeypatch.setenv("PROCESS_TEST_SELECT", "leaked")
    assert ts.main(["nightly"]) == 0
    assert _night_log() == [f"{_main(nightly_repo)} False"]


@pytest.mark.parametrize("mode", ["subset", "missing", "stale"])
def test_a_subset_cannot_record_a_green_nightly(nightly_repo, monkeypatch, mode):
    repo = nightly_repo
    assert ts.main(["nightly"]) == 0
    green = _main(repo)
    _git(repo, "commit", "--allow-empty", "-qm", "move head")
    _git(repo, "push", "-q", "origin", "main")
    monkeypatch.setenv("NIGHT_MODE", mode)
    assert ts.main(["nightly"]) == 2
    row = ts.read_record(repo)
    assert (row["result"], row["head"], row["green_head"]) == ("unjudged", _main(repo), green)


def test_nightly_fast_forwards_and_runs_fresh_on_the_pinned_tip(nightly_repo, tmp_path):
    repo = nightly_repo
    tip = _advance_origin(repo, tmp_path)
    clone = tmp_path / "advance"
    old = certificate.evidence_tree(clone)
    evidence = ts.merge_certificate_evidence(clone, testing_config.load(clone))
    written, source = certificate.write(clone, "merge", evidence, before_tree=old, writer="earlier nightly")
    assert written
    destination = repo / ".git/process-certificates/merge" / Path(source).name
    destination.parent.mkdir(parents=True)
    destination.write_bytes(Path(source).read_bytes())
    run = subprocess.run([sys.executable, SEL, "nightly"], cwd=repo, capture_output=True, text=True)
    assert run.returncode == 0, run.stdout + run.stderr
    assert _main(repo) == _git(repo, "rev-parse", "origin/main") == tip
    assert _night_log() == [f"{tip} False"]


def test_a_red_nightly_flags_every_departure_since_the_last_green(opted):
    repo, _ = opted
    _blind(repo, testing_config.load(repo))
    green = _record(repo)["head"]
    for _ in range(22):
        _git(repo, "commit", "--allow-empty", "-qm", "land")
    tip = _main(repo)
    _git(repo, "update-ref", "refs/remotes/origin/main", tip)
    _record(repo, result="red", green_head=green)
    finding, = ts.selection_findings(repo)
    assert finding["kind"] == "selection-suspect" and finding["severity"] == "high"
    displayed = " ".join((finding["what"], finding["because"]))
    assert all(needle in displayed for needle in (green, tip, "22 first-parent commits are suspect"))


@pytest.mark.parametrize("head", [None, "1" * 40, "not a sha"])
def test_unknown_suspect_range_stays_high(opted, head):
    repo, _ = opted
    _blind(repo, testing_config.load(repo))
    _record(repo, result="red", green_head=head)
    finding, = ts.selection_findings(repo)
    assert finding["severity"] == "high"
    assert "suspect range unknown" in finding["because"]


def test_integration_commits_after_the_last_green_are_unverified(opted):
    repo, _ = opted
    cfg = testing_config.load(repo)
    _blind(repo, cfg)
    _record(repo)
    _git(repo, "commit", "--allow-empty", "-qm", "landing")
    _git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
    finding, = ts.selection_findings(repo)
    assert finding["kind"] == "selection-unverified" and finding["severity"] == "low"


@pytest.mark.parametrize("configured", [None, 123])
def test_tower_uses_the_nightly_timeout_default(opted, monkeypatch, configured):
    import time
    import train

    repo, _ = opted
    if configured is not None:
        raw = _opt_in()
        raw["merge_suite_timeout"] = configured
        _write(repo, testing_config.CONFIG, json.dumps(raw))
        _git(repo, "commit", "-qam", "timeout override")
        _git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
    now = time.time()
    started = now - (configured or train.DEFAULT_SUITE_TIMEOUT) - 3600
    _record(repo, result="running", started=started, ended=None)
    monkeypatch.setattr(ts.time, "time", lambda: now - 1)
    assert not any(f["kind"] == "selection-suspect" for f in ts.selection_findings(repo))
    monkeypatch.setattr(ts.time, "time", lambda: now + 1)
    assert any(f["kind"] == "selection-suspect" for f in ts.selection_findings(repo))


@pytest.mark.parametrize("case", ["imported-test", "inert-full-path", "test-outside-paths"])
def test_the_v2120_miss_paths_hold_when_armed(repo, tmp_path, case):
    from test_select_shadow_policy import APP, _commit_files

    raw = _opt_in()
    files = {"scope.py": 'print("unit")\n'}
    if case == "inert-full-path":
        raw["areas"] = {"inert": ["docs/**"]}
        raw["train_select"]["full_paths"] = ["docs/guide.md"]
        changed = ("app/pay/x.py", "docs/guide.md")
        expected = None
    elif case == "imported-test":
        files["tests/app/core/test_core.py"] = "from tests.app.pay.test_pay import value\n"
        changed = ("tests/app/pay/test_pay.py",)
        expected = {"app": "full", "web": []}
    else:
        raw["stacks"]["app"] = {**APP, "paths": ["app/"]}
        changed = ("tests/app/pay/test_pay.py",)
        expected = {"app": ["tests/app/pay/test_pay.py"], "web": []}
    raw["select_shadow"]["full_paths"] = raw["train_select"]["full_paths"]
    _commit_files(repo, {**files, testing_config.CONFIG: json.dumps(raw)})
    cfg = testing_config.load(repo)
    _blind(repo, cfg)
    _record(repo)
    wt = _branch(repo, tmp_path, "topic", *changed)
    shadow, _, _ = ts.shadow_selection(repo, _git(wt, "rev-parse", "HEAD"), _main(repo), cfg,
                                       testing_config.shadow_settings(raw))
    selection = ts.train_selection(repo, wt, _main(repo), cfg)
    assert (selection.selected if selection is not None else None) == shadow == expected


def test_a_selector_stack_is_full_when_armed(repo, tmp_path):
    from test_select_shadow_policy import APP, _commit_files

    raw = _opt_in()
    raw["stacks"]["app"] = {**APP, "select": [sys.executable, "never.py"]}
    marker = tmp_path / "selector-ran"
    _commit_files(repo, {
        testing_config.CONFIG: json.dumps(raw), "scope.py": 'print("unit")\n',
        "never.py": f"from pathlib import Path\nPath({str(marker)!r}).touch()\n",
    })
    cfg = testing_config.load(repo)
    _blind(repo, cfg)
    _record(repo)
    wt = _branch(repo, tmp_path, "topic", "app/pay/x.py", "web/src/a/a.ts")
    selection = ts.train_selection(repo, wt, _main(repo), cfg)
    assert selection.selected == {"app": "full", "web": ["web/tests/a"]}
    assert not marker.exists()


def test_a_passing_old_shadow_window_cannot_arm_a_new_policy(opted, monkeypatch, capsys):
    repo, _ = opted
    monkeypatch.chdir(repo)
    cfg = testing_config.load(repo)
    _blind(repo, cfg)
    previous = _arm_path(repo).read_bytes()

    now = datetime.now(timezone.utc)
    rows, phases = [], []
    for index in range(51):
        at = (now - timedelta(days=31 if index == 0 else 28 - index / 2)).isoformat()
        departure = f"old-policy-{index}"
        red_path = "dropped:topic" if index <= 25 else "green"
        rows.append({"v": 1, "id": departure, "kind": "result", "t": at, "round": 1,
                     "departure_id": departure, "selection": "on", "red_path": red_path,
                     "red": {"known": True, "n_narrowed": 1}, "saved_s_est": 30, "suite_s": 100})
        phases.append({"shadow": True, "departure_id": departure, "ended": at,
                       "rounds": [{"red_path": red_path, "runs": {"first": {}}}]})
    _write(repo, f".git/process-train/{ts.SHADOW_STORE}", "\n".join(map(json.dumps, rows)) + "\n")
    _write(repo, ".git/process-train/phases.jsonl", "\n".join(map(json.dumps, phases)) + "\n")
    assert ts.main(["shadow-report", "--json"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert all(item["met"] for item in report["arming"][:6])

    _write(repo, testing_config.CONFIG, json.dumps(_opt_in(full_paths=["docs/**"])))
    _git(repo, "commit", "-qam", "new policy")
    assert ts.policy_digest(testing_config.load(repo)) != ts.policy_digest(cfg)
    assert ts.main(["arm"]) == 1
    assert _arm_path(repo).read_bytes() == previous


@pytest.mark.parametrize(("mode", "kind"), [
    ("missing_record", "selection-net-missing"), ("stale", "selection-net-stale"),
    ("arm_invalid", "selection-arm-unreadable"), ("arm_absent", "selection-not-armed-here"),
    ("incompatible", "selection-net-incompatible"),
])
def test_missing_state_is_a_finding(opted, mode, kind):
    import time

    repo, _ = opted
    if mode != "arm_absent":
        _blind(repo, testing_config.load(repo))
    if mode == "arm_invalid":
        _arm_path(repo).write_text("corrupt")
    elif mode == "stale":
        _record(repo, ended=time.time() - 48 * 3600)
    elif mode == "incompatible":
        _record(repo, proved_stages=["elsewhere"])
    assert [f["kind"] for f in ts.selection_findings(repo)] == [kind]


def test_the_tower_reads_the_integration_config(opted):
    repo, _ = opted
    _blind(repo, testing_config.load(repo))
    _record(repo, result="red")
    before = ts.selection_findings(repo)
    _git(repo, "switch", "-qc", "conflicting-config")
    _write(repo, testing_config.CONFIG, json.dumps(_cfg()))
    _git(repo, "commit", "-qam", "remove opt-in at HEAD")
    assert ts.selection_findings(repo) == before
    assert [f["kind"] for f in before] == ["selection-suspect"]


def test_a_green_full_run_clears_the_suspects(nightly_repo, tmp_path, monkeypatch):
    repo = nightly_repo
    _blind(repo, testing_config.load(repo))
    assert ts.main(["nightly"]) == 0
    tip = _advance_origin(repo, tmp_path)
    monkeypatch.setenv("NIGHT_MODE", "red")
    assert ts.main(["nightly"]) == 1
    assert any(tip in f["because"] for f in ts.selection_findings(repo) if f["kind"] == "selection-suspect")
    monkeypatch.delenv("NIGHT_MODE")
    assert ts.main(["nightly"]) == 0
    assert ts.selection_findings(repo) == []


@pytest.mark.parametrize("target", ["a\0b", "a\\b"])
def test_decode_rejects_nul_and_backslash(target):
    with pytest.raises(ValueError, match="no repository path"):
        ts.decode_selection(ts.encode_selection("tree", {"app": [target]}))


def test_certificate_and_exec_share_the_selection_variable():
    assert ts.certificate.SELECT_ENV == ts.flakes.SELECT_ENV



def test_a_nightly_timeout_records_unjudged(nightly_repo, monkeypatch):
    repo = nightly_repo
    raw = json.loads((repo / testing_config.CONFIG).read_text())
    raw["merge_suite_timeout"] = 0.1
    _write(repo, testing_config.CONFIG, json.dumps(raw))
    _git(repo, "commit", "-qam", "short nightly timeout")
    _git(repo, "push", "-q", "origin", "main")
    monkeypatch.setenv("NIGHT_MODE", "timeout")
    assert ts.main(["nightly"]) == 2
    assert ts.read_record(repo)["result"] == "unjudged"


# --- v2.135 I4 (review B4-r1 #1): the full-run record is a reusable green -----------------

def test_a_bound_reader_takes_the_full_run_record_only_through_the_predicate(opted, monkeypatch):
    """Armed binding, a full-run record without the certificate's attribution (written
    before binding was armed), with another `env` or an old `heal_policy` owes a fresh full
    run; one carrying a matching attribution narrows. Flags off: the base."""
    import receipts
    repo, wt = opted
    base_cfg = testing_config.load(repo)
    bound_cfg = {**base_cfg, "checks": {"receipt_binding": True}}
    _blind(repo, base_cfg)
    monkeypatch.setattr(receipts, "env_digest", lambda root, suite=None: "e1")
    good = {"heal_policy": receipts.HEAL_POLICY, "touched": None, "base": None, "healed": [], "env": "e1"}
    _record(repo)  # written unbound
    assert ts.train_selection(repo, wt, _main(repo), base_cfg) is not None  # flags off: the base
    notes = []
    assert ts.train_selection(repo, wt, _main(repo), bound_cfg, log=notes.append) is None
    assert "fresh" in notes[-1] and "heal_policy" in notes[-1], notes
    for att in ({**good, "env": "e0"}, {**good, "heal_policy": 0}):
        _record(repo, attribution=att)
        notes = []
        assert ts.train_selection(repo, wt, _main(repo), bound_cfg, log=notes.append) is None, att
        assert "fresh" in notes[-1]
    _record(repo, attribution=good)
    assert ts.train_selection(repo, wt, _main(repo), bound_cfg) is not None


def test_a_bound_nightly_record_carries_its_certificates_attribution(nightly_repo):
    """The writer: armed binding, the green full-run record carries the certificate's
    attribution (with its `env`) in the same atomic write."""
    import receipts
    repo = nightly_repo
    raw = json.loads((repo / testing_config.CONFIG).read_text())
    raw["checks"] = {"receipt_binding": True}
    _write(repo, testing_config.CONFIG, json.dumps(raw))
    _git(repo, "commit", "-qam", "arm the binding")
    _git(repo, "push", "-q", "origin", "HEAD:main")
    assert ts.main(["nightly"]) == 0
    row = ts.read_record(repo)
    assert row["result"] == "green", row
    att = row["attribution"]
    assert att["heal_policy"] == receipts.HEAL_POLICY and att["healed"] == [], att
    assert att["env"] == receipts.env_digest(repo, receipts.suite_of("merge", row["evidence"])), att
