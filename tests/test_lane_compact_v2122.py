"""Round-cap R-m: read-only host repo diagnostics through the fake SSH host."""
import json
import os
import re
import shlex

import pytest
from test_lane_delta_push import Src, _git, _no_autogc, _packs, _repo, _shim
from test_lane_remote import Rig, _lane_mod


def test_doctor_warns_above_the_compaction_threshold(tmp_path):
    """AC-1, L-R1 and refute note 3: count only eligible packs and quote host paths."""
    rig = Rig(tmp_path)
    target = tmp_path / "host's pack store" / "repo.git"
    target.parent.mkdir()
    _repo(rig).rename(target)
    _repo(rig).symlink_to(target, target_is_directory=True)
    _git(_no_autogc(target), "config", "receive.unpackLimit", "1")
    src = Src(tmp_path, target)
    for _ in range(17):
        src.pack(1)
    keep = target / "objects/pack" / next(iter(_packs(target))).replace(".pack", ".keep")
    keep.touch()
    result = rig.doctor()
    assert result.returncode == 0, result.stdout + result.stderr
    assert "host repo above threshold" not in result.stdout

    keep.unlink()
    before = _packs(target)
    result = rig.doctor()
    command = shlex.join(["flock", str((rig.rroot / "repo.maintain.lock").resolve()),
                          "git", "-C", str(target.resolve()),
                          "repack", "-a", "-d", "--keep-unreachable", "--write-bitmap-index"])
    assert result.returncode == 0, result.stdout + result.stderr
    assert "⚠ host repo above threshold (17 packs," in result.stdout
    advice, = [line for line in result.stdout.splitlines() if f"`{command}`" in line]
    assert "quiet window on the host" in advice
    assert "as the lane user who owns the remote root" in advice
    assert _packs(target) == before
    assert not (rig.rroot / "repo.maintain.lock").exists()


@pytest.mark.parametrize("fail_count", [False, True])
def test_doctor_names_free_disk_and_the_last_compaction(tmp_path, fail_count):
    """L-R1, L-R4 and AC-20: read existing facts even when count-objects fails."""
    shim = _shim(tmp_path, '[ "$4" = count-objects ] && exit 17') if fail_count else None
    rig = Rig(tmp_path, lane={"host_env": {"PATH": f"{shim}:{os.environ['PATH']}"}} if shim else None)
    record = rig.rroot / "repo.compact.json"
    record.write_text(json.dumps({"start": 1700000000, "duration": 3, "result": "died",
                                  "packs": 19, "bytes": 4096, "died_in_row": 2}))
    skip = rig.rroot / "repo.compact.skip"
    skip.write_text(json.dumps({"time": 1700000300, "why": "lock held"}))
    result = rig.doctor()
    assert result.returncode == 0, result.stdout + result.stderr
    assert "host repo disk: free " in result.stdout and " at objects/pack" in result.stdout
    assert "host repo compacted:" in result.stdout and "3 s died 19 packs 4.0 KiB" in result.stdout
    assert "host repo skipped:" in result.stdout and "lock held" in result.stdout
    assert "KillUserProcesses" in result.stdout and "loginctl enable-linger" in result.stdout
    assert ("host repo threshold: unknown" in result.stdout) == fail_count
    assert "repack -a" not in result.stdout
    assert json.loads(record.read_text())["died_in_row"] == 2
    assert json.loads(skip.read_text())["why"] == "lock held"


@pytest.mark.parametrize("suffix", [".pack", ".idx"])
def test_doctor_names_an_unpaired_pack(tmp_path, suffix):
    """AC-15, L-R3 and L-R4: preserve a real pack with a unique, now unindexed object."""
    rig = Rig(tmp_path)
    repo = _repo(rig)
    _git(_no_autogc(repo), "config", "receive.unpackLimit", "1")
    src = Src(tmp_path, repo)
    oid = src.pack(1, keep_ref=False)
    assert _git(repo, "cat-file", "-t", oid).stdout.strip() == "commit"
    pack, = (repo / "objects/pack").glob("pack-*.pack")
    idx = pack.with_suffix(".idx")
    unpaired, missing = (pack, idx) if suffix == ".pack" else (idx, pack)
    missing.unlink()
    if suffix == ".pack":
        assert _git(repo, "cat-file", "-t", oid, check=False).returncode != 0
    before = unpaired.read_bytes()
    (rig.rroot / "repo.compact.json").write_text(json.dumps(
        {"start": 1700000000, "duration": 2, "result": "ok", "packs": 1, "bytes": 1024}))

    result = rig.doctor()
    assert result.returncode == 0, result.stdout + result.stderr
    assert "host repo disk: free " in result.stdout
    assert "2 s ok 1 packs 1.0 KiB" in result.stdout
    assert "host repo threshold: unknown" in result.stdout
    assert "⚠ unpaired" in result.stdout and unpaired.name in result.stdout
    assert "keep the file" in result.stdout and "ask before any removal" in result.stdout
    assert ("git index-pack" if suffix == ".pack" else "git fsck") in result.stdout
    assert "quiet window" in result.stdout and "repack -a" not in result.stdout
    assert unpaired.read_bytes() == before and not missing.exists()


def test_doctor_names_leftover_temp_files(tmp_path):
    """AC-19: count and size only, including files old enough for the struck advice."""
    rig = Rig(tmp_path)
    pack_dir = _repo(rig) / "objects/pack"
    old = pack_dir / ".tmp-old"
    old.write_bytes(b"old")
    os.utime(old, (1700000000, 1700000000))
    (pack_dir / "tmp_pack_new").write_bytes(b"new")
    (pack_dir / "unrelated").write_bytes(b"unrelated")

    result = rig.doctor()
    assert result.returncode == 0, result.stdout + result.stderr
    line, = [line for line in result.stdout.splitlines() if "leftover temp files" in line]
    assert line == "⚠ 2 leftover temp files (6 B)"
    assert "-delete" not in result.stdout and "tmp_pack_" not in result.stdout
    assert not re.search(r"\b(?:rm|rmdir|unlink)\s", result.stdout)
    assert old.read_bytes() == b"old"
    assert (pack_dir / "tmp_pack_new").read_bytes() == b"new"


def test_doctor_drops_only_malformed_facts():
    peek = {"inventory": {"packs": [], "apart": []}, "loose": 0, "loose_bytes": 0,
            "pairs": [], "backoff_age": 1e100, "free": True, "fs_bytes": 512,
            "record": {"start": 1e100, "result": "ok", "packs": 1, "bytes": 128, "duration": 2},
            "skip": {"time": 1700000300, "why": "lock held"}, "unpaired": "bad",
            "leftover": {"count": 2, "bytes": 32}}
    lines = _lane_mod()._repo_lines(0, json.dumps(peek), "/r/repo.git", None)
    assert any("host repo skipped:" in line for line in lines)
    assert "⚠ 2 leftover temp files (32 B)" in lines
    assert all("host repo disk:" not in line and "host repo compacted:" not in line for line in lines)


@pytest.mark.parametrize("why", ["", "   "])
def test_doctor_ignores_blank_skip_reasons(why):
    """AC-20: malformed skip reasons produce no status line."""
    peek = {"skip": {"time": 1700000300, "why": why}}
    lines = _lane_mod()._repo_lines(0, json.dumps(peek), "/r/repo.git", None)
    assert all("host repo skipped:" not in line for line in lines)


def test_doctor_ignores_skip_older_than_compaction():
    """AC-20: the newer compaction supersedes an earlier skip."""
    peek = {"record": {"start": 1700000300, "result": "ok", "packs": 1, "bytes": 128, "duration": 2},
            "skip": {"time": 1700000000, "why": "lock held"}}
    lines = _lane_mod()._repo_lines(0, json.dumps(peek), "/r/repo.git", None)
    assert any("host repo compacted:" in line for line in lines)
    assert all("host repo skipped:" not in line for line in lines)
