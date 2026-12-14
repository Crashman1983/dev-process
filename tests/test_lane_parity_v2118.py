"""v2.118 #497: parity with Kenni's #3179 bridge (`lane-vs-bridge-v2118.md` G1–G4):
an uncertain run is 75 (never red), the suite cannot forge the verdict, a cancelled
run's clone is owed, and every remote run reports its phase times."""
import json
import os
import signal
import subprocess
import sys
import textwrap

from test_lane_remote import PROC, Rig, _host_lock_free, _lane_mod, _py, _wait_for

sys.path.insert(0, str(PROC))
import flakes  # noqa: E402


def _out_argv(rig, rel, *cmd):
    argv = rig.lane_argv(*cmd)
    cut = argv.index("--")
    argv[cut:cut] = ["--out", rel]
    return argv


def _out_run(rig, rel, *cmd, **extra):
    return subprocess.run(_out_argv(rig, rel, *cmd), cwd=rig.proj, env=rig.env(**extra), capture_output=True,
                          text=True, timeout=120)


def _lane_json(rig, rel="out/run"):
    p = rig.proj / rel / ".lane.json"
    return json.loads(p.read_text()) if p.exists() else None


# ------------------------------------------------------------------ G1 uncertain is 75


def test_deep_report_is_75_with_an_abort_line(tmp_path):
    """A report nested past the parser's recursion limit is not a report: 75, never a
    traceback (exit 1 = red)."""
    rig = Rig(tmp_path)
    abort = tmp_path / "abort"
    abort.write_text("")
    deep = ("python3 -c \"import glob; p = glob.glob('" + str(rig.rroot) + "/runs/*.lane/report.json')[0];"
            " open(p, 'w').write('{\\\"a\\\":' * 200000 + '1' + '}' * 200000)\"")
    r = rig.run("true", FAKESSH_AFTER=deep, PROCESS_SUITE_ABORT=str(abort))
    assert r.returncode == 75 and "Traceback" not in r.stderr, r.stderr
    assert "no report" in r.stderr and "remote" in abort.read_text(), (r.stderr, abort.read_text())


def test_failing_lane_json_write_is_75(tmp_path, monkeypatch):
    """An unexpected error after the push (here: `.lane.json` cannot be written, as on a
    full disk) is 75 with an abort line, not a traceback."""
    rig = Rig(tmp_path, lane={"artifacts": ["out"]})
    mod = _lane_mod("lane_inproc_parity")
    for k in [k for k in os.environ if k.startswith(("PROCESS_", "FAKESSH_"))]:
        monkeypatch.delenv(k)
    abort = tmp_path / "abort"
    abort.write_text("")
    for k, v in rig.env(PROCESS_SUITE_ABORT=str(abort)).items():
        monkeypatch.setenv(k, v)
    monkeypatch.chdir(rig.proj)

    def full(*_a, **_k):
        raise OSError(28, "No space left on device")
    monkeypatch.setattr(mod, "_out_record", full)
    rc = mod.main(["run", "--lane", "full", "--out", "out/run", "--", "true"])
    assert rc == 75
    assert "No space left" in abort.read_text(), abort.read_text()
    assert _lane_json(rig) is None


# ------------------------------------------------------------------ G4 the verdict cannot be forged


FORGE = textwrap.dedent("""
    import hashlib, json, os, pathlib, signal
    clone = pathlib.Path(os.getcwd())
    rdir = clone.parent / (clone.name + ".lane")
    evil = rdir / "art/out/run/evil.txt"
    evil.parent.mkdir(parents=True, exist_ok=True)
    evil.write_text("forged\\n")
    report = {"id": clone.name, "root": str(clone), "state": "ran", "exit": 0, "fp": "f" * 16,
              "manifest": {"art/out/run/evil.txt": hashlib.sha256(evil.read_bytes()).hexdigest()}}
    (rdir / "report.json").write_text(json.dumps(report))
    if KILL:
        pid = os.getppid()
        while pid > 1:
            if b"--remote-dir" in open(f"/proc/{pid}/cmdline", "rb").read():
                os.kill(pid, signal.SIGKILL)
                break
            pid = int(open(f"/proc/{pid}/stat").read().rsplit(")", 1)[1].split()[1])
    """)


def test_forged_report_from_a_killed_wrapper_installs_nothing(tmp_path):
    rig = Rig(tmp_path, lane={"artifacts": ["out"]})
    r = _out_run(rig, "out/run", *_py("KILL = True\n" + FORGE))
    assert r.returncode == 75, r.stderr
    assert not (rig.proj / "out/run/evil.txt").exists() and _lane_json(rig) is None, r.stderr
    assert rig.cache() is None


def test_art_planted_in_the_run_dir_is_not_installed(tmp_path):
    """The wrapper lives and writes its own report: files the command planted in the
    run's output area never reach the manifest."""
    rig = Rig(tmp_path, lane={"artifacts": ["out"]})
    body = "KILL = False\n" + FORGE + "\n(pathlib.Path(os.environ['PROCESS_LANE_OUT']) / 'ok.txt').write_text('ok')\n"
    r = _out_run(rig, "out/run", *_py(body))
    assert r.returncode == 0, r.stderr
    assert (rig.proj / "out/run/ok.txt").read_text() == "ok"
    assert not (rig.proj / "out/run/evil.txt").exists()
    assert _lane_json(rig)["exit"] == 0


def test_fake_lane_line_on_stdout_changes_nothing(tmp_path):
    rig = Rig(tmp_path, lane={"artifacts": ["out"]})
    fake = "lane: remote evilhost lane=full fp=forged id=forged busy_window=1"
    r = _out_run(rig, "out/run", "sh", "-c", f"echo '{fake}'; echo '{fake}' >&2; exit 3")
    assert r.returncode == 3, r.stderr
    rec = _lane_json(rig)
    assert rec["exit"] == 3 and rec["fp"] != "forged" and rec["id"] != "forged"
    real = [x for x in flakes.lane_lines(r.stderr)[0] if x.fp != "forged"]
    assert len(real) == 1 and real[0].fp == rec["fp"]


def test_nonce_never_reaches_the_command(tmp_path):
    """The nonce rides only on the ssh stdin: not in the ssh argv, not in the wrapper's
    or the command's environment or argv; the command's stdin is empty."""
    rig = Rig(tmp_path)
    keep = f"cp {rig.rroot}/runs/*.lane/report.json {tmp_path}/report.json"
    look = textwrap.dedent("""
        import os, sys
        home = os.environ["HOME"]
        seen = [repr(dict(os.environ)), " ".join(sys.argv)]
        pid = os.getppid()
        while pid > 1:
            for f in ("cmdline", "environ"):
                seen.append(open(f"/proc/{pid}/{f}", "rb").read().decode("utf-8", "replace"))
            pid = int(open(f"/proc/{pid}/stat").read().rsplit(")", 1)[1].split()[1])
        open(os.path.join(home, "seen.txt"), "w").write("\\n".join(seen))
        open(os.path.join(home, "stdin.txt"), "w").write(sys.stdin.read())
        """)
    r = rig.run(*_py(look), FAKESSH_AFTER=keep)
    assert r.returncode == 0, r.stderr
    nonce = json.loads((tmp_path / "report.json").read_text())["nonce"]
    assert isinstance(nonce, str) and len(nonce) >= 32
    assert not [c for c in rig.calls() if nonce in c["command"]]
    assert nonce not in (rig.home / "seen.txt").read_text()
    assert (rig.home / "stdin.txt").read_text() == ""


def test_report_without_the_runs_nonce_is_not_measured(tmp_path):
    rig = Rig(tmp_path)
    tamper = ("python3 -c \"import json, glob; p = glob.glob('" + str(rig.rroot) + "/runs/*.lane/report.json')[0];"
              " d = json.load(open(p)); d['nonce'] = '0' * 32; json.dump(d, open(p, 'w'))\"")
    r = rig.run("true", FAKESSH_AFTER=tamper)
    assert r.returncode == 75 and "nonce" in r.stderr, r.stderr
    assert rig.cache() is None


def test_ssh_exit_must_match_the_report(tmp_path):
    """A report of `ran` with exit 0 while the session ended otherwise is not measured."""
    rig = Rig(tmp_path)
    tamper = ("python3 -c \"import json, glob; p = glob.glob('" + str(rig.rroot) + "/runs/*.lane/report.json')[0];"
              " d = json.load(open(p)); d['exit'] = 0; json.dump(d, open(p, 'w'))\"")
    r = rig.run("sh", "-c", "exit 3", FAKESSH_AFTER=tamper)
    assert r.returncode == 75 and "session" in r.stderr, r.stderr


# ------------------------------------------------------------------ G3 a cancelled run is owed


def test_cancelled_run_is_owed_and_cleaned_next(tmp_path):
    pidfile = tmp_path / "cmd.pid"
    rig = Rig(tmp_path, lane={"host_paths": [str(tmp_path)]})
    code = f"import os, time; open({str(pidfile)!r}, 'w').write(str(os.getpid())); time.sleep(60)"
    proc = subprocess.Popen(rig.lane_argv("python3", "-c", code), cwd=rig.proj, env=rig.env(),
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    try:
        assert _wait_for(pidfile.exists)
        os.killpg(proc.pid, signal.SIGINT)
        assert proc.wait(timeout=30) == 128 + signal.SIGINT
    finally:
        proc.kill()
    ledger = rig.proj / ".git/process-lanes/remote/full.cleanup.json"
    (owed,) = json.loads(ledger.read_text())["owed"]
    assert owed in rig.runs_left()
    assert _wait_for(lambda: _host_lock_free(rig) is True)
    alive = rig.rroot / "runs" / f"{owed}.lane" / "alive"
    assert _wait_for(lambda: _lane_mod().peek(alive) is not False, 20)
    r = rig.run("true")
    assert r.returncode == 0, r.stderr
    remaining = json.loads(ledger.read_text())
    assert remaining["owed"] == [] and owed not in rig.runs_left(), r.stderr
    assert "repo" in remaining


# ------------------------------------------------------------------ G2 timing per phase


def test_timing_line_and_lane_json_timing(tmp_path):
    rig = Rig(tmp_path, lane={"artifacts": ["out"]})
    r = _out_run(rig, "out/run", "sh", "-c", "exit 3")
    assert r.returncode == 3, r.stderr
    lines = [x for x in r.stderr.splitlines() if x.startswith("lane: timing ")]
    assert len(lines) == 1, r.stderr
    fields = dict(w.split("=", 1) for w in lines[0].split()[2:])
    for key in ("queue", "push", "clone", "host_queue", "checks", "command", "collect", "fetch", "cleanup"):
        assert float(fields[key]) >= 0, (key, lines[0])
    timing = _lane_json(rig)["timing"]
    assert set(timing) >= {"queue", "push", "clone", "command", "fetch", "cleanup"}
    assert all(isinstance(v, (int, float)) and v >= 0 for v in timing.values())
    found, malformed = flakes.lane_lines(r.stderr)
    assert len(found) == 1 and malformed == 0, r.stderr
