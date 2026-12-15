"""v2.118 plan U (#495): UI evidence — visibility, the owner's list, the D8 gate.

The owner sees every visible UI change; a change with no visible difference shows
nothing. A merge that changes UI without a fresh before/after pair is blocked."""
from __future__ import annotations

import importlib.util
from datetime import date
import json
import os
import subprocess
import sys
import zlib
from pathlib import Path

import pytest

from _helpers import TEMPLATE_SCRIPTS

_spec = importlib.util.spec_from_file_location("_test_ui_evidence", TEMPLATE_SCRIPTS / "ui_evidence.py")
ue = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = ue  # Dataclasses resolve postponed annotations through their module.
_spec.loader.exec_module(ue)


# --- fixtures: images from the stdlib writer -----------------------------------------

def img(w=40, h=30, colour=(0, 160, 0, 255), block=None, noise=()):
    """An RGBA PNG; `block` = (x, y, size, colour) paints a square, `noise` = [(x, y, delta)]."""
    px = [[list(colour) for _ in range(w)] for _ in range(h)]
    if block:
        bx, by, n, c = block
        for y in range(by, by + n):
            for x in range(bx, bx + n):
                px[y][x] = list(c)
    for x, y, d in noise:
        px[y][x][0] = (px[y][x][0] + d) % 256
    rows = [bytes(v for p in row for v in p) for row in px]
    return ue.encode_png(w, h, rows)


def _filtered_png(w, h, rows, ctype, bpp, filters, extra=b""):
    import struct

    def chunk(t, b):
        return struct.pack(">I", len(b)) + t + b + struct.pack(">I", zlib.crc32(t + b) & 0xFFFFFFFF)
    raw = b""
    prev = bytes(w * bpp)
    for y, row in enumerate(rows):
        f = filters[y % len(filters)]
        out = bytearray()
        for x in range(len(row)):
            a = row[x - bpp] if x >= bpp else 0
            b = prev[x]
            c = prev[x - bpp] if x >= bpp else 0
            if f == 0:
                pred = 0
            elif f == 1:
                pred = a
            elif f == 2:
                pred = b
            elif f == 3:
                pred = (a + b) >> 1
            else:
                p = a + b - c
                pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                pred = a if pa <= pb and pa <= pc else b if pb <= pc else c
            out.append((row[x] - pred) & 255)
        raw += bytes([f]) + bytes(out)
        prev = row
    ihdr = struct.pack(">IIBBBBB", w, h, 8, ctype, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + extra + chunk(b"IDAT", zlib.compress(raw))
            + chunk(b"IEND", b""))


# --- T1: decoding and visibility -------------------------------------------------------

def test_decode_all_filters_and_color_types():
    import struct
    w, h = 7, 5
    rgb = [bytes((x * 30 + y) % 256 for x in range(w * 3)) for y in range(h)]
    png = _filtered_png(w, h, rgb, 2, 3, [0, 1, 2, 3, 4])
    _w, _h, rows = ue.decode_png(png)
    assert rows[2][0:4] == bytes([rgb[2][0], rgb[2][1], rgb[2][2], 255])
    grey_a = [bytes((x * 7 + y) % 256 for x in range(w * 2)) for y in range(h)]
    _w, _h, rows = ue.decode_png(_filtered_png(w, h, grey_a, 4, 2, [4, 3]))
    assert rows[1][0:4] == bytes([grey_a[1][0]] * 3 + [grey_a[1][1]])
    pal = [bytes((x + y) % 3 for x in range(w)) for y in range(h)]

    def chunk(t, b):
        return struct.pack(">I", len(b)) + t + b + struct.pack(">I", zlib.crc32(t + b) & 0xFFFFFFFF)
    extra = chunk(b"PLTE", bytes([255, 0, 0, 0, 255, 0, 0, 0, 255])) + chunk(b"tRNS", bytes([0]))
    _w, _h, rows = ue.decode_png(_filtered_png(w, h, pal, 3, 1, [1, 2], extra=extra))
    assert rows[0][0:4] == bytes([255, 0, 0, 0])  # index 0, transparent
    assert rows[0][4:8] == bytes([0, 255, 0, 255])


def test_identical_bytes_invisible():
    a = img()
    v = ue.verdict(a, a)
    assert v["visible"] is False and v["measured"] is True


def test_sixteen_pixel_block_visible():
    v = ue.verdict(img(), img(block=(5, 5, 4, (200, 0, 0, 255))))
    assert v["visible"] is True and v["changed_px"] == 16 and v["bbox"] == [5, 5, 8, 8]


def test_fifteen_noise_pixels_invisible():
    noise = [(i, 3, 10) for i in range(15)]
    v = ue.verdict(img(), img(noise=noise))
    assert v["measured"] and v["visible"] is False


def test_small_label_change_visible():
    # about 40 changed pixels in a large page: a page fraction would hide it
    a = img(w=1440, h=60)
    b = img(w=1440, h=60, block=(700, 20, 7, (0, 0, 0, 255)))
    v = ue.verdict(a, b)
    assert v["visible"] is True and v["changed_px"] == 49


def test_size_mismatch_visible_unmeasured():
    v = ue.verdict(img(w=40), img(w=41))
    assert v["visible"] and not v["measured"]


def test_jpeg_visible_unmeasured():
    v = ue.verdict(b"\xff\xd8\xff\xe0junk\xff\xd9", b"\xff\xd8\xff\xe0other\xff\xd9")
    assert v["visible"] and not v["measured"]


def test_interlaced_png_unmeasured():
    import struct
    png = bytearray(img())
    # IHDR body starts at 16; the interlace byte is its 13th
    png[16 + 12] = 1
    crc = zlib.crc32(bytes(png[12:16 + 13])) & 0xFFFFFFFF
    png[29:33] = struct.pack(">I", crc)
    with pytest.raises(ue.Unmeasured):
        ue.decode_png(bytes(png))


def test_decompression_bomb_unmeasured():
    import struct

    def chunk(t, b):
        return struct.pack(">I", len(b)) + t + b + struct.pack(">I", zlib.crc32(t + b) & 0xFFFFFFFF)
    ihdr = struct.pack(">IIBBBBB", 2, 2, 8, 2, 0, 0, 0)
    bomb = zlib.compress(b"\x00" * 10_000_000)
    png = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", bomb) + chunk(b"IEND", b"")
    with pytest.raises(ue.Unmeasured):
        ue.decode_png(png)


def test_after_without_before_visible():
    assert ue.verdict(None, img())["visible"] is True
    assert ue.verdict(img(), None)["reason"] == "removed screen"


def test_thumbnail_width_and_valid_png():
    t = ue.thumbnail(img(w=1440, h=90))
    w, h, _rows = ue.decode_png(t)
    assert w <= ue.THUMB_WIDTH and h >= 1
    assert ue.thumbnail(b"\xff\xd8junk") is None


@pytest.mark.parametrize("data,ok", [
    (None, True),
    (b"\x89PNG\r\n\x1a\n" + bytes(range(64)), False),
    (b"", False),
    (b"hello world, not an image", False),
])
def test_structure_check(data, ok):
    data = img() if data is None else data
    assert (ue.structure_problem(data) is None) is ok


def test_bad_crc_png_blocks_structure():
    bad = bytearray(img())
    bad[-20] ^= 0xFF  # inside IDAT
    assert ue.structure_problem(bytes(bad)) is not None


def test_void_findings_identical_pair_invisible_and_shared_blob_void(tmp_path):
    """A pair byte-identical under different names is evidence of nothing: the harness
    rendered the wrong thing (observed: desktop renders under mobile names)."""
    d = tmp_path / ".process-work/reviews/s"
    d.mkdir(parents=True)
    a = img()
    for n in ("before-x-375-light.png", "after-x-375-light.png"):
        (d / n).write_bytes(a)
    out = ue.void_findings(tmp_path, sorted(d.iterdir()))
    assert any(line.startswith("- INVISIBLE: pair `x-375-light`") for line in out), out
    for n in ("before-y-375-dark.png", "after-y-375-dark.png"):
        (d / n).write_bytes(a)
    out = ue.void_findings(tmp_path, sorted(d.iterdir()))
    assert any("VOID: byte-identical under different names" in line for line in out), out


def test_evidence_dirs_returns_every_candidate(tmp_path):
    for n in ("x", "2026-11-01-x"):
        (tmp_path / ".process-work/reviews" / n).mkdir(parents=True)
    got = ue.evidence_dirs(tmp_path, ".process-work/plans/2026-11-01-x.md")
    assert [p.name for p in got] == ["x", "2026-11-01-x"]


# --- git fixtures ----------------------------------------------------------------------

def _env(**extra):
    env = {k: v for k, v in os.environ.items()
           if k not in ("CI", "PRE_COMMIT_TO_REF", "PRE_COMMIT_REMOTE_BRANCH")
           and not k.startswith(("PROCESS_", "GIT_"))}
    return {**env, "PYTHONDONTWRITEBYTECODE": "1", "GIT_CONFIG_COUNT": "1",
            "GIT_CONFIG_KEY_0": "commit.gpgsign", "GIT_CONFIG_VALUE_0": "false", **extra}


def _git(out: Path, *a: str) -> str:
    return subprocess.run(["git", *a], cwd=out, check=True, capture_output=True, text=True,
                          env=_env()).stdout


def _write(out: Path, rel: str, data: str | bytes = "x\n") -> None:
    p = out / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    (p.write_bytes if isinstance(data, bytes) else p.write_text)(data)


def _commit(out: Path, msg: str = "work", **files) -> None:
    for rel, data in files.items():
        _write(out, rel, data)
    _git(out, "add", "-A")
    _git(out, "commit", "-qm", msg)


@pytest.fixture
def project(render, tmp_path):
    out = render(tmp_path / "p", {"project_name": "d"})
    _write(out, "docs/process/testing.local.json", json.dumps({"areas": {"ui": ["app/ui/**"]}}))
    _write(out, "app/ui/button.tsx", "old\n")
    _write(out, "server/api.py")
    _write(out, ".process-work/plans/archive/2026-10-01-old.md",
           "# Old\n\ntier: 2\nissue: #5\n\nui-check: n/a — backend only\n")
    from _helpers import init_repo
    init_repo(out)
    subprocess.run(["git", "init", "-q", "--bare", str(tmp_path / "origin.git")], check=True)
    _git(out, "remote", "add", "origin", str(tmp_path / "origin.git"))
    _git(out, "push", "-q", "-u", "origin", "main")
    _git(out, "checkout", "-q", "-b", "feature")
    return out


def _check(out: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(out / "scripts/process/ui_evidence.py"), "check", *args],
                          cwd=out, capture_output=True, text=True, env=_env())


def _review_gate(out: Path, merge: bool) -> subprocess.CompletedProcess:
    env = _env(**({"PROCESS_PUSH_TARGETS": "refs/heads/main"} if merge else {}))
    return subprocess.run([sys.executable, str(out / "scripts/process/check_review.py"), "."],
                          cwd=out, capture_output=True, text=True, env=env)


PLAN = "# Plan\n\ntier: {tier}\nissue: #1\n\n{body}\n"
UI_BLOCK = "ui-check:\n- board: n/a — none\n"


def _pair(story="x", before=None, after=None, rest="x-375-light"):
    return {f".process-work/reviews/{story}/before-{rest}.png": before if before is not None else img(),
            f".process-work/reviews/{story}/after-{rest}.png": after if after is not None
            else img(block=(1, 1, 5, (255, 0, 0, 255)))}


# --- T3: the gate ----------------------------------------------------------------------

def test_merge_push_ui_path_no_pair_blocks(project):
    _commit(project, **{"app/ui/button.tsx": "new\n"})
    r = _review_gate(project, merge=True)
    assert r.returncode != 0 and "D8" in r.stdout, r.stdout


def test_branch_push_same_is_note(project):
    _commit(project, **{"app/ui/button.tsx": "new\n"})
    r = _review_gate(project, merge=False)
    assert "D8" in r.stdout and "note only" in r.stdout, r.stdout


def test_fresh_pair_passes(project):
    _commit(project, _usable_commit(), **{"app/ui/button.tsx": "new\n", **_pair("button")})
    r = _check(project)
    assert r.returncode == 0, r.stdout


def test_on_main_zero_commits_ahead_passes_clean(project):
    _git(project, "checkout", "-q", "main")
    r = _check(project)
    assert r.returncode == 0 and "FAILED" not in r.stdout, r.stdout


def test_non_ui_suffix_not_armed(project):
    _commit(project, **{"app/ui/README.md": "doc\n"})
    assert _check(project).returncode == 0


def test_undeclared_ui_note_only(project):
    _commit(project, **{"docs/process/testing.local.json": json.dumps({"areas": {}})})
    _git(project, "push", "-q", "origin", "feature:main")
    _git(project, "fetch", "-q", "origin")
    _git(project, "checkout", "-q", "-b", "f2", "origin/main")
    _commit(project, **{"app/ui/button.tsx": "new\n"})
    r = _check(project)
    assert r.returncode == 0 and "unarmed" in r.stdout, r.stdout


def test_config_error_is_finding_not_crash(project):
    _commit(project, **{"app/ui/button.tsx": "new\n", "docs/process/testing.local.json": "{broken",
                        **_pair("button")})
    r = _check(project)
    assert r.returncode == 1 and "cannot read what is UI" in r.stdout, r.stdout


def test_inherited_pair_blocks(project):
    _commit(project, **_pair("button"))
    _git(project, "push", "-q", "origin", "feature:main")
    _git(project, "fetch", "-q", "origin")
    _commit(project, **{"app/ui/button.tsx": "new\n"})
    r = _check(project)
    assert r.returncode == 1 and "not new in this push" in r.stdout, r.stdout


def test_after_copied_from_baseline_blocks(project):
    shot = img(block=(1, 1, 5, (255, 0, 0, 255)))
    _commit(project, **{"tests/visual/home.png": shot})
    _git(project, "push", "-q", "origin", "feature:main")
    _git(project, "fetch", "-q", "origin")
    _commit(project, **{"app/ui/button.tsx": "new\n", **_pair("button", after=shot)})
    r = _check(project)
    assert r.returncode == 1, r.stdout


def test_worktree_only_pair_blocks(project):
    _commit(project, **{"app/ui/button.tsx": "new\n"})
    for rel, data in _pair("button").items():
        _write(project, rel, data)
    assert _check(project).returncode == 1


def test_planless_identical_pair_without_na_blocks(project):
    a = img()
    _commit(project, **{"app/ui/button.tsx": "new\n", **_pair("button", before=a, after=a)})
    r = _check(project)
    assert r.returncode == 1 and "identical" in r.stdout, r.stdout


def test_identical_pair_passes_for_tier2_plan(project):
    a = img()
    _commit(project, **{"app/ui/button.tsx": "new\n",
                        ".process-work/plans/2026-12-01-button.md": PLAN.format(tier=2, body=UI_BLOCK),
                        **_pair("button", before=a, after=a),
                        **_usable_report("button", _pair("button", before=a, after=a))})
    assert _check(project).returncode == 0


def test_two_identical_pairs_sharing_one_blob_blocks(project):
    a, b = img(), img(block=(1, 1, 5, (255, 0, 0, 255)))
    files = {**_pair("button", before=a, after=b, rest="x-375-light"),
             **_pair("button", before=a, after=b, rest="x-1440-dark")}
    _commit(project, **{"app/ui/button.tsx": "new\n", **files})
    r = _check(project)
    assert r.returncode == 1 and "VOID" in r.stdout, r.stdout


def test_void_state_pair_blocks_and_deleted_void_still_blocks(project):
    void = img(colour=(9, 9, 9, 255))
    _commit(project, **{"docs/process/void-evidence/loading.png": void})
    _git(project, "push", "-q", "origin", "feature:main")
    _git(project, "fetch", "-q", "origin")
    _git(project, "rm", "-q", "docs/process/void-evidence/loading.png")
    _commit(project, **{"app/ui/button.tsx": "new\n", **_pair("button", after=void)})
    r = _check(project)
    assert r.returncode == 1 and "void" in r.stdout.lower(), r.stdout


def test_signature_only_png_blocks(project):
    _commit(project, **{"app/ui/button.tsx": "new\n",
                        **_pair("button", after=b"\x89PNG\r\n\x1a\n" + b"garbage" * 10)})
    assert _check(project).returncode == 1


def test_symlink_pair_blocks(project):
    _commit(project, **{"app/ui/button.tsx": "new\n", "shots/real.png": img(block=(2, 2, 6, (1, 2, 3, 255)))})
    d = project / ".process-work/reviews/button"
    d.mkdir(parents=True)
    (d / "before-x.png").write_bytes(img())
    os.symlink("../../../shots/real.png", d / "after-x.png")
    _commit(project)
    assert _check(project).returncode == 1


def test_rename_out_of_ui_glob_arms(project):
    _git(project, "mv", "app/ui/button.tsx", "server/button.tsx")
    _commit(project)
    assert _check(project).returncode == 1


def test_plan_na_with_reason_passes(project):
    _commit(project, **{"app/ui/button.tsx": "new\n",
                        ".process-work/plans/2026-12-01-api.md":
                            PLAN.format(tier=2, body="ui-check: n/a — label only, carried along")})
    assert _check(project).returncode == 0


def test_plan_na_without_reason_blocks(project):
    _commit(project, **{"app/ui/button.tsx": "new\n",
                        ".process-work/plans/2026-12-01-api.md": PLAN.format(tier=2, body="ui-check: n/a")})
    assert _check(project).returncode == 1


def test_plan_na_in_fence_ignored(project):
    body = "```\nui-check: n/a — quoted\n```\n"
    _commit(project, **{"app/ui/button.tsx": "new\n",
                        ".process-work/plans/2026-12-01-api.md": PLAN.format(tier=2, body=body)})
    assert _check(project).returncode == 1


def test_planless_commit_trailer_na_passes(project):
    _commit(project, "fix: spacing\n\nui-check: n/a — whitespace in a comment", **{"app/ui/button.tsx": "new\n"})
    assert _check(project).returncode == 0


def test_tier1_plan_carried_needs_pair(project):
    _commit(project, **{"app/ui/button.tsx": "new\n",
                        ".process-work/plans/2026-12-01-btn.md": PLAN.format(tier=1, body="")})
    r = _check(project)
    assert r.returncode == 1 and "2026-12-01-btn.md" in r.stdout


def test_two_plans_one_pair_blocks_other(project):
    _commit(project, **{"app/ui/button.tsx": "new\n", **_pair("btn"), **_usable_report("btn", _pair("btn")),
                        ".process-work/plans/2026-12-01-btn.md": PLAN.format(tier=2, body=UI_BLOCK),
                        ".process-work/plans/2026-12-01-api.md": PLAN.format(tier=2, body="")})
    r = _check(project)
    assert r.returncode == 1 and "2026-12-01-api.md" in r.stdout and "btn.md" not in r.stdout, r.stdout


def test_archived_plan_typo_fix_not_carried(project):
    _commit(project, **{".process-work/plans/archive/2026-10-01-old.md":
                        "# Old\n\ntier: 2\nissue: #5\n\nui-check: n/a — backend only (typo)\n",
                        "app/ui/button.tsx": "new\n"})
    r = _check(project)
    assert r.returncode == 1, r.stdout  # the old n/a covers nothing: the planless rule asks for a pair


def test_preexisting_na_plan_does_not_cover_planless_ui(project):
    _commit(project, **{".process-work/plans/2026-11-01-road.md":
                        PLAN.format(tier=2, body="ui-check: n/a — backend only\n- [ ] T1")})
    _git(project, "push", "-q", "origin", "feature:main")
    _git(project, "fetch", "-q", "origin")
    _commit(project, **{".process-work/plans/2026-11-01-road.md":
                        PLAN.format(tier=2, body="ui-check: n/a — backend only\n- [x] T1"),
                        "app/ui/button.tsx": "new\n"})
    assert _check(project).returncode == 1


def test_archive_move_with_edit_keeps_old_na_not_fresh(project):
    _commit(project, **{".process-work/plans/2026-11-01-road.md":
                        PLAN.format(tier=2, body="ui-check: n/a — backend only\n- [ ] T1")})
    _git(project, "push", "-q", "origin", "feature:main")
    _git(project, "fetch", "-q", "origin")
    _git(project, "mv", ".process-work/plans/2026-11-01-road.md",
         ".process-work/plans/archive/2026-11-01-road.md")
    _commit(project, **{".process-work/plans/archive/2026-11-01-road.md":
                        PLAN.format(tier=2, body="ui-check: n/a — backend only\n- [x] T1\n\nmerged"),
                        "app/ui/button.tsx": "new\n"})
    r = _check(project)
    assert r.returncode == 1, r.stdout


def test_archive_move_on_merge_is_carried(project):
    _commit(project, **{".process-work/plans/2026-12-01-btn.md": PLAN.format(tier=2, body=UI_BLOCK),
                        "app/ui/button.tsx": "new\n"})
    _git(project, "mv", ".process-work/plans/2026-12-01-btn.md", ".process-work/plans/archive/2026-12-01-btn.md")
    _commit(project)
    r = _check(project)
    assert r.returncode == 1 and "2026-12-01-btn.md" in r.stdout, r.stdout


def _train(project, branches):
    """Merge each branch into a staging branch off main, as train.py does."""
    _git(project, "checkout", "-q", "-b", "staging", "origin/main")
    for b in branches:
        _git(project, "merge", "-q", "--no-ff", "-m", f"train: merge {b}", b)


def test_train_batch_ui_and_backend_passenger_passes(project):
    _commit(project, **{"app/ui/button.tsx": "new\n", **_pair("btn"), **_usable_report("btn", _pair("btn")),
                        ".process-work/plans/2026-12-01-btn.md": PLAN.format(tier=2, body=UI_BLOCK)})
    _git(project, "checkout", "-q", "-b", "backend", "origin/main")
    _commit(project, **{"server/api.py": "v2\n", ".process-work/plans/2026-12-01-api.md": PLAN.format(tier=2, body="")})
    _train(project, ["feature", "backend"])
    r = _check(project)
    assert r.returncode == 0, r.stdout


def test_train_forked_passenger_judged_on_merge_delta(project):
    _git(project, "checkout", "-q", "-b", "backend", "origin/main")  # forked before feature merges
    _commit(project, **{"server/api.py": "v2\n", ".process-work/plans/2026-12-01-api.md": PLAN.format(tier=2, body="")})
    _git(project, "checkout", "-q", "feature")
    _commit(project, **{"app/ui/button.tsx": "new\n", **_pair("btn"), **_usable_report("btn", _pair("btn")),
                        ".process-work/plans/2026-12-01-btn.md": PLAN.format(tier=2, body=UI_BLOCK)})
    _train(project, ["feature", "backend"])
    assert _check(project).returncode == 0


def test_train_batch_ui_passenger_missing_pair_blocks(project):
    _commit(project, **{"app/ui/button.tsx": "new\n",
                        ".process-work/plans/2026-12-01-btn.md": PLAN.format(tier=2, body=UI_BLOCK)})
    _git(project, "checkout", "-q", "-b", "backend", "origin/main")
    _commit(project, **{"server/api.py": "v2\n", **_pair("api")})
    _train(project, ["feature", "backend"])
    r = _check(project)
    assert r.returncode == 1 and "btn.md" in r.stdout, r.stdout


def test_forged_train_merge_evil_content_arms(project):
    _git(project, "checkout", "-q", "-b", "side", "origin/main")
    _commit(project, **{"server/api.py": "v2\n"})
    _git(project, "checkout", "-q", "feature")
    _git(project, "merge", "-q", "--no-ff", "--no-commit", "side")
    _write(project, "app/ui/button.tsx", "evil\n")
    _git(project, "add", "-A")
    _git(project, "commit", "-qm", "train: merge side")
    assert _check(project).returncode == 1


def test_non_merge_train_subject_is_no_leg(project):
    # were the subject alone a train leg, commit 1 would be judged without its pair
    _commit(project, "fix: button", **{"app/ui/button.tsx": "new\n"})
    _commit(project, "train: merge x\n\n" + _usable_commit().split("\n\n", 1)[1], **_pair("btn"))
    r = _check(project)
    assert r.returncode == 0, r.stdout


def test_check_review_wiring_phase(project):
    src = (TEMPLATE_SCRIPTS / "check_review.py").read_text(encoding="utf-8")
    assert 'phases.enter("ui_evidence")' in src


def test_import_order():
    for mod in ("check_review", "ui_evidence"):
        r = subprocess.run([sys.executable, "-c", f"import {mod}"], cwd=TEMPLATE_SCRIPTS,
                           capture_output=True, text=True, env=_env())
        assert r.returncode == 0, r.stderr


# --- T1: the owner's list and the cache -----------------------------------------------

def test_changes_reads_ref_not_worktree_and_hides_invisible(project):
    a = img()
    _commit(project, **{**_pair("btn"), **_pair("same", before=a, after=a)})
    _write(project, ".process-work/reviews/wt/after-y.png", img())
    rows = ue.changes(project, "HEAD", 7)
    assert [(r["story"], r["rest"]) for r in rows] == [("btn", "x-375-light")]


def test_before_without_after_visible(project):
    _commit(project, **{".process-work/reviews/gone/before-old.png": img()})
    rows = ue.changes(project, "HEAD", 7)
    assert rows and rows[0]["after"] is None and rows[0]["verdict"]["reason"] == "removed screen"


def test_changes_non_ascii_path(project):
    _commit(project, **_pair("größe"))
    assert [r["story"] for r in ue.changes(project, "HEAD", 7)] == ["größe"]


def test_changes_skips_deleted_at_ref(project):
    _commit(project, **_pair("btn"))
    _git(project, "rm", "-rq", ".process-work/reviews/btn")
    _commit(project)
    assert ue.changes(project, "HEAD", 7) == []


def test_first_run_seeds_from_commit_dates(project):
    env = {"GIT_COMMITTER_DATE": "2020-01-02T10:00:00+00:00", "GIT_AUTHOR_DATE": "2020-01-02T10:00:00+00:00"}
    for rel, data in _pair("old").items():
        _write(project, rel, data)
    _git(project, "add", "-A")
    subprocess.run(["git", "commit", "-qm", "old"], cwd=project, check=True, env=_env(**env))
    assert ue.changes(project, "HEAD", 7) == []  # not flooded into "today"
    assert ue.changes(project, "HEAD", 10000)[0]["day"] == "2020-01-02"


def test_ff_merge_of_old_commit_dated_first_seen(project):
    ue.changes(project, "main", 7)  # the tower has looked at main before
    env = {"GIT_COMMITTER_DATE": "2020-01-02T10:00:00+00:00", "GIT_AUTHOR_DATE": "2020-01-02T10:00:00+00:00"}
    for rel, data in _pair("old").items():
        _write(project, rel, data)
    _git(project, "add", "-A")
    subprocess.run(["git", "commit", "-qm", "old"], cwd=project, check=True, env=_env(**env))
    _git(project, "checkout", "-q", "main")
    _git(project, "merge", "-q", "--ff-only", "feature")
    rows = ue.changes(project, "main", 7)
    assert rows and rows[0]["day"] == ue._now()[:10]


def test_in_progress_then_merged_dated_on_merge_day(project):
    ue.changes(project, "main", 7)
    _commit(project, **_pair("btn"))
    cache = ue.Cache(project)
    assert [r["story"] for r in ue.in_progress(project, "main", ["feature"], cache)] == ["btn"]
    sha = cache.data["seen"]
    blob = next(iter(b for b, rec in sha.items() if "branch" in rec))
    cache.data["seen"][blob]["branch"] = "2020-01-01T00:00:00+00:00"
    cache.save()
    _git(project, "checkout", "-q", "main")
    _git(project, "merge", "-q", "--ff-only", "feature")
    rows = ue.changes(project, "main", 7)
    assert rows and rows[0]["day"] == ue._now()[:10]
    assert ue.in_progress(project, "main", ["feature"]) == []


def test_in_progress_reads_branch_tip_not_worktree(project):
    _write(project, ".process-work/reviews/wt/after-y.png", img())
    assert ue.in_progress(project, "main", ["feature"]) == []


def test_cache_invalidated_on_threshold_change(project, monkeypatch):
    k1 = ue.Cache.key("a", "b")
    monkeypatch.setattr(ue, "MIN_CHANGED_PIXELS", 99)
    assert ue.Cache.key("a", "b") != k1


def test_cache_outside_worktree(project):
    _commit(project, **_pair("btn"))
    ue.changes(project, "HEAD", 7)
    assert _git(project, "status", "--porcelain") == ""
    assert (Path(_git(project, "rev-parse", "--absolute-git-dir").strip()) / ue.CACHE_FILE).is_file()


def test_cache_readonly_dir_does_not_fail(project, monkeypatch):
    _commit(project, **_pair("btn"))
    monkeypatch.setattr(ue.tempfile, "mkstemp", lambda **k: (_ for _ in ()).throw(OSError("ro")))
    assert ue.changes(project, "HEAD", 7)


def test_cache_concurrent_writers_keep_last_told_and_first_seen(project):
    a, b = ue.Cache(project), ue.Cache(project)
    a.stamp("blob1", "ref", "2026-12-01T09:00:00+00:00")
    b.stamp("blob2", "ref", "2026-12-01T10:00:00+00:00")
    assert a.save() and b.save()
    c = ue.Cache(project)
    assert c.seen("blob1", "ref") and c.seen("blob2", "ref")
    assert ue.TOLD_FILE != ue.CACHE_FILE  # last_told lives in its own file


def test_cache_first_seen_compares_instants(project):
    a, b = ue.Cache(project), ue.Cache(project)
    a.stamp("blob", "ref", "2026-12-04T20:00:00Z")
    b.stamp("blob", "ref", "2026-12-04T21:59:59+02:00")
    assert a.save() and b.save()
    assert ue.Cache(project).seen("blob", "ref") == "2026-12-04T21:59:59+02:00"


# --- T5b: the steward's line ------------------------------------------------------------

def test_today_empty_prints_nothing_and_mark_skipped(project):
    assert ue.today_line(project, [], "http://t/", mark=True) == ""
    assert not (Path(_git(project, "rev-parse", "--absolute-git-dir").strip()) / ue.TOLD_FILE).exists()


def test_today_counts_merged_and_in_progress_once_per_day(project):
    ue.changes(project, "main", 7)
    ue.in_progress(project, "main", ["feature"])
    _commit(project, **_pair("btn"))
    line = ue.today_line(project, ["feature"], "http://t/", mark=True)
    assert line.startswith("1 screens changed (0 merged, 1 in progress): http://t/"), line
    assert ue.today_line(project, ["feature"], "http://t/", mark=True) == ""


def test_today_carries_untold_to_next_day(project):
    ue.in_progress(project, "main", ["feature"])
    _commit(project, **_pair("btn"))
    told = Path(_git(project, "rev-parse", "--absolute-git-dir").strip()) / ue.TOLD_FILE
    told.write_text("2020-01-01T00:00:00+00:00\n")
    assert "1 screens changed" in ue.today_line(project, ["feature"], "http://t/")


def test_today_cli_marks_only_after_the_line_is_out(project):
    ue.in_progress(project, "main", ["feature"])
    _commit(project, **_pair("btn"))
    told = Path(_git(project, "rev-parse", "--absolute-git-dir").strip()) / ue.TOLD_FILE
    cmd = [sys.executable, str(project / "scripts/process/ui_evidence.py"), "today", "--mark", "--url", "http://t/"]
    # stdout closed: the print fails, nothing is marked, the change stays untold (U4)
    r = subprocess.run(cmd, cwd=project, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=_env(),
                       pass_fds=(), stdin=subprocess.DEVNULL, preexec_fn=lambda: os.close(1))
    assert r.returncode != 0 and not told.exists()
    r = subprocess.run(cmd, cwd=project, capture_output=True, text=True, env=_env())
    assert "1 screens changed" in r.stdout and told.exists(), r.stdout + r.stderr
    r = subprocess.run(cmd, cwd=project, capture_output=True, text=True, env=_env())
    assert r.stdout == ""


def test_cache_corrupt_file_starts_empty(project):
    p = Path(_git(project, "rev-parse", "--absolute-git-dir").strip()) / "process-ui-evidence.json"
    p.write_text("{not json")
    _commit(project, **_pair("btn"))
    rows = ue.changes(project, "HEAD", 7)
    assert [r["story"] for r in rows] == ["btn"]
    assert json.loads(p.read_text())["verdicts"]  # rewritten whole


def test_trailer_outside_pushed_range_ignored(project):
    _commit(project, "chore: tidy\n\nui-check: n/a — an old reason", **{"server/api.py": "y\n"})
    _git(project, "push", "-q", "origin", "feature:main")
    _git(project, "fetch", "-q", "origin")
    _commit(project, "fix: button", **{"app/ui/button.tsx": "new\n"})
    assert _check(project).returncode == 1  # the n/a lives on main already: not this push's


def _untrack_config(project: Path) -> None:
    """main keeps `testing.local.json` out of git (`.git/info/exclude`); feature restarts there."""
    _git(project, "checkout", "-q", "main")
    _git(project, "rm", "-q", "--cached", "docs/process/testing.local.json")
    with (project / ".git/info/exclude").open("a") as f:
        f.write("docs/process/testing.local.json\n")
    _git(project, "commit", "-qm", "chore: keep the test config local")
    _git(project, "push", "-q", "origin", "main")
    _git(project, "checkout", "-q", "-B", "feature", "main")
    assert "testing.local.json" not in _git(project, "ls-files", "docs/process")
    assert (project / "docs/process/testing.local.json").is_file()


@pytest.mark.parametrize("tracked", [False, True])
def test_merge_push_reads_the_work_tree_config_too(project, tracked):
    """integration refute 1: a `testing.local.json` kept out of git (`.git/info/exclude`)
    still arms D8, as it arms ui-check — the same union of work tree and trees."""
    if not tracked:
        _untrack_config(project)
    _commit(project, **{"app/ui/button.tsx": "new\n"})
    r = _review_gate(project, merge=True)
    assert r.returncode == 1, r.stdout
    assert "D8 (this push)" in r.stdout and "unarmed" not in r.stdout and "note only" not in r.stdout, r.stdout
    c = _check(project)  # D8 alone (the fixture's archived plan also reds the review gate)
    assert c.returncode == 1 and "FAILED: D8" in c.stdout, c.stdout
    # round 4 fallback (owner): an uncommitted config arms D8 here, with a note to commit it
    assert ("is not committed" in c.stdout) is (not tracked), c.stdout


@pytest.mark.parametrize("staged", [False, True])
def test_check_on_main_names_an_uncommitted_config(project, staged):
    """integration r5: with nothing ahead of origin/main, `check` still prints the
    "not committed" note for an edited (or only staged) config — the B2 check relies on it."""
    _git(project, "checkout", "-q", "main")
    cfg = project / "docs/process/testing.local.json"
    cfg.write_text(cfg.read_text() + "\n")  # an uncommitted edit: bytes differ from HEAD
    if staged:
        _git(project, "add", "docs/process/testing.local.json")
    c = _check(project)
    assert "is not committed" in c.stdout, c.stdout
    assert c.stdout.count("is not committed") == 1, c.stdout


def test_train_staging_worktree_does_not_see_an_uncommitted_config(project, tmp_path):
    """Pin of the named residual (round 4 fallback, owner decision; CHANGELOG residuals,
    migration B2): D8 reads base, tip and the current work tree only, so the train's fresh
    staging worktree does not see a config left uncommitted in the main checkout."""
    _untrack_config(project)
    _commit(project, "feat: button", **{"app/ui/button.tsx": "new\n"})
    stage = tmp_path / "stage"
    _git(project, "worktree", "add", "-q", "-b", "staging", str(stage), "main")
    assert not (stage / "docs/process/testing.local.json").exists()
    _git(stage, "merge", "-q", "--no-ff", "feature", "-m", "train: merge feature")
    r = _review_gate(stage, merge=True)
    assert "D8 unarmed" in r.stdout and "without a fresh before/after pair" not in r.stdout, r.stdout


def test_worker_worktree_does_not_see_an_uncommitted_config(project, tmp_path):
    """Pin of the same residual: a worker's linked worktree is unarmed."""
    _untrack_config(project)
    w = tmp_path / "w"
    _git(project, "worktree", "add", "-q", "-b", "w2", str(w), "main")
    _commit(w, "feat: button", **{"app/ui/button.tsx": "new\n"})
    r = _check(w)
    assert r.returncode == 0 and "D8 unarmed" in r.stdout, r.stdout


def test_broken_base_config_does_not_block_its_repair(project):
    """refute round 2, note 1: main's config is malformed; a branch that repairs it counts
    its tip's (with a note), or it could never merge."""
    _commit(project, **{"docs/process/testing.local.json": json.dumps({"areas": {"ui": ["app/ui/**"]},
                                                                      "no_such_key": 1})})
    _git(project, "push", "-q", "origin", "feature:main")
    _git(project, "fetch", "-q", "origin")
    _git(project, "checkout", "-q", "-b", "repair", "origin/main")
    _commit(project, "fix: config", **{"docs/process/testing.local.json":
                                       json.dumps({"areas": {"ui": ["app/ui/**"]}})})
    r = _check(project)
    assert r.returncode == 0 and "cannot read what is UI" not in r.stdout, r.stdout
    assert "note:" in r.stdout and "at the base" in r.stdout and "D8: armed" in r.stdout, r.stdout
    _commit(project, "feat: button", **{"app/ui/button.tsx": "new\n"})
    r = _check(project)  # the tip's globs count: still armed
    assert r.returncode == 1 and "FAILED: D8 (this push)" in r.stdout, r.stdout


BROKEN = json.dumps({"areas": {"ui": ["app/ui/**"]}, "no_such_key": 1})  # valid JSON, fails parse()
FIXED = json.dumps({"areas": {"ui": ["app/ui/**"]}})


def _broken_main(project: Path) -> None:
    """main carries a tracked config the parser rejects; the main checkout sits on main."""
    _commit(project, **{"docs/process/testing.local.json": BROKEN})
    _git(project, "push", "-q", "origin", "feature:main")
    _git(project, "fetch", "-q", "origin")
    _git(project, "checkout", "-q", "main")
    _git(project, "reset", "-q", "--hard", "origin/main")
    assert (project / "docs/process/testing.local.json").read_text() == BROKEN


def test_repair_of_a_broken_main_config_passes_in_linked_worktrees(project, tmp_path):
    """integration round 3 (refute 2, neon 1): a tracked config in the main checkout is
    not read from a linked worktree — base, tip and the work tree carry it — so a worker
    or the train's staging run can repair main's config while the main checkout stays."""
    _broken_main(project)
    w = tmp_path / "w"
    _git(project, "worktree", "add", "-q", "-b", "repair", str(w), "origin/main")
    _commit(w, "fix: config", **{"docs/process/testing.local.json": FIXED})
    r = _check(w)
    assert r.returncode == 0 and "cannot read what is UI" not in r.stdout and "at the base" in r.stdout, r.stdout
    stage = tmp_path / "stage"
    _git(project, "worktree", "add", "-q", "-b", "staging", str(stage), "origin/main")
    _git(stage, "merge", "-q", "--no-ff", "repair", "-m", "train: merge repair")
    r = _check(stage)
    assert r.returncode == 0 and "cannot read what is UI" not in r.stdout, r.stdout


@pytest.mark.parametrize("state", ["wider", "malformed", "wip", "staged", "untracked-malformed"])
def test_the_main_checkout_is_never_read(project, tmp_path, state):
    """round 4 fallback: whatever state the main checkout is in (another branch with a wider
    or malformed config, a WIP edit, a staged or an untracked malformed file), a backend
    push from a linked worktree passes — D8 reads only base, tip and its own work tree."""
    w = tmp_path / "w"
    _git(project, "worktree", "add", "-q", "-b", "backend", str(w), "origin/main")
    cfg = project / "docs/process/testing.local.json"
    if state in ("wider", "malformed"):
        _git(project, "checkout", "-q", "-b", "exp", "main")
        _commit(project, **{"docs/process/testing.local.json":
                            json.dumps({"areas": {"ui": ["app/ui/**", "server/**"]}}) if state == "wider"
                            else "{broken"})
    elif state == "untracked-malformed":
        _untrack_config(project)
        _git(w, "reset", "-q", "--hard", "origin/main")
        cfg.write_text("{broken")
    else:
        _git(project, "checkout", "-q", "main")
        cfg.write_text("{wip" if state == "wip" else json.dumps({"areas": {"ui": ["server/**"]}}))
        if state == "staged":
            _git(project, "add", "docs/process/testing.local.json")
    _commit(w, "fix: api", **{"server/api.py": "y\n"})
    r = _check(w)
    assert r.returncode == 0 and "FAILED" not in r.stdout, r.stdout


def test_broken_base_deleted_config_is_a_finding(project):
    """round 3 (refute 1): deleting a broken config is no repair; the base error stays."""
    _broken_main(project)
    _git(project, "checkout", "-q", "-b", "drop", "origin/main")
    _git(project, "rm", "-q", "docs/process/testing.local.json")
    _commit(project, "feat: button", **{"app/ui/button.tsx": "new\n"})
    r = _check(project)
    assert r.returncode == 1 and "cannot read what is UI" in r.stdout, r.stdout


def test_broken_base_repair_that_clears_ui_still_blocks(project):
    """round 3 (refute 1, neon 2): the base parses as JSON; its raw `areas.ui` still counts,
    so a repair that also clears `areas.ui` cannot carry a UI change past D8."""
    _broken_main(project)
    _git(project, "checkout", "-q", "-b", "clear", "origin/main")
    _commit(project, "feat: button", **{"docs/process/testing.local.json": json.dumps({"areas": {"ui": []}}),
                                        "app/ui/button.tsx": "new\n"})
    r = _check(project)
    assert r.returncode == 1 and "FAILED: D8 (this push)" in r.stdout and "at the base" in r.stdout, r.stdout


def test_base_equal_to_tip_with_a_malformed_head_is_a_finding(project):
    """round 3 (neon 2): the base exemption is positional, never by name (`--base HEAD`)."""
    _commit(project, **{"docs/process/testing.local.json": "{broken"})
    (project / "docs/process/testing.local.json").write_text(FIXED)  # a valid WIP edit
    r = _check(project, "--base", "HEAD")
    assert r.returncode == 1 and "cannot read what is UI" in r.stdout, r.stdout


@pytest.mark.parametrize("ui", [["app/ui/**", 3], ["app/ui/**", ""], "app/ui/**"])
def test_broken_base_keeps_each_usable_ui_glob(project, ui):
    """round 4 (neon 1): a base `areas.ui` with one bad element, or a lone string, still
    counts what is usable — a repair that clears `areas.ui` cannot carry a UI change."""
    _commit(project, **{"docs/process/testing.local.json": json.dumps({"areas": {"ui": ui}})})
    _git(project, "push", "-q", "origin", "feature:main")
    _git(project, "fetch", "-q", "origin")
    _git(project, "checkout", "-q", "-b", "clear", "origin/main")
    _commit(project, "feat: button", **{"docs/process/testing.local.json": json.dumps({"areas": {"ui": []}}),
                                        "app/ui/button.tsx": "new\n"})
    r = _check(project)
    assert r.returncode == 1 and "FAILED: D8 (this push)" in r.stdout, r.stdout


def test_untracked_malformed_config_fails_closed(project):
    _untrack_config(project)
    (project / "docs/process/testing.local.json").write_text("{broken")
    _commit(project, "fix: api", **{"server/api.py": "y\n"})
    r = _check(project)
    assert r.returncode == 1 and "cannot read what is UI" in r.stdout, r.stdout
    line = next(ln for ln in r.stdout.splitlines() if "cannot read what is UI" in ln)
    assert line.count("testing.local.json") == 1, line  # the path once (Neon round 2, 4.3)


def test_work_tree_edit_clearing_ui_still_blocks(project):
    _commit(project, "feat: button", **{"app/ui/button.tsx": "new\n"})
    (project / "docs/process/testing.local.json").write_text(json.dumps({"areas": {"ui": []}}))
    r = _check(project)
    assert r.returncode == 1 and "FAILED: D8 (this push)" in r.stdout, r.stdout


def test_unknown_range_d8_not_silent(project):
    _git(project, "checkout", "-q", "--orphan", "stray")
    _commit(project, "feat: orphan", **{"app/ui/button.tsx": "new\n"})
    r = _check(project)
    assert r.returncode == 1 and "the pushed range is unknown" in r.stdout, r.stdout


def _contract_repo(render, tmp_path):
    out = render(tmp_path / "c", {"project_name": "d", "modules": {"design_contracts": True}})
    _write(out, "docs/process/design-contracts/web.json", json.dumps(
        {"surface": "web", "contract": "docs/design/web.md", "status": "draft", "pin": "x",
         "id_prefixes": ["C"], "paths": ["web/**"]}))
    _write(out, "web/page.tsx", "old\n")
    from _helpers import init_repo
    init_repo(out)
    subprocess.run(["git", "init", "-q", "--bare", str(tmp_path / "c.git")], check=True)
    _git(out, "remote", "add", "origin", str(tmp_path / "c.git"))
    _git(out, "push", "-q", "-u", "origin", "main")
    _git(out, "checkout", "-q", "-b", "feature")
    return out


def test_contract_plan_na_blocks(render, tmp_path):
    out = _contract_repo(render, tmp_path)
    _commit(out, **{"web/page.tsx": "new\n", ".process-work/plans/2026-12-01-web.md":
                    PLAN.format(tier=2, body="design-contract: web\n\nui-check: n/a — no time")})
    r = _check(out)
    assert r.returncode == 1 and "2026-12-01-web.md" in r.stdout, r.stdout


def test_all_forged_train_chain_green(render, tmp_path):
    # R15, pinned as accepted: forged `train: merge` commits on the pusher's own branch
    # split the plan change from its UI change, and each leg passes alone. The fake
    # merges stay visible in history; a signal from train.py could be forged as easily.
    out = _contract_repo(render, tmp_path)
    plan = PLAN.format(tier=2, body="design-contract: web\n")
    for name, msg, files in (("a", "plan", {".process-work/plans/2026-12-01-web.md": plan}),
                             ("b", "ui\n\nui-check: n/a — copy tweak", {"web/page.tsx": "new\n"})):
        _git(out, "checkout", "-q", "-b", name, "feature")
        _commit(out, msg, **files)
        _git(out, "checkout", "-q", "feature")
        _git(out, "merge", "-q", "--no-ff", "-m", f"train: merge {name}", name)
    r = _check(out)
    assert r.returncode == 0, r.stdout


def test_train_subject_with_control_byte_is_not_truncated(project):
    base = _git(project, "rev-parse", "origin/main").strip()
    _git(project, "checkout", "-q", "-b", "side", "origin/main")
    _commit(project, **{"server/s.py": "x\n"})
    _git(project, "checkout", "-q", "-b", "staging", "origin/main")
    # cut at the control byte, the subject would read `train: merge side`
    _git(project, "merge", "-q", "--no-ff", "-m", "train: merge side\x01 and more", "side")
    assert ue.legs(project, base) == [(base, "HEAD", "this push")]


def _main_moves(project, msg="feat: on main\n\nui-check: n/a — main's own reason", **files):
    """A commit on origin/main made elsewhere, then fetched; back on feature."""
    _git(project, "checkout", "-q", "-b", "elsewhere", "origin/main")
    _commit(project, msg, **files)
    _git(project, "push", "-q", "origin", "elsewhere:main")
    _git(project, "checkout", "-q", "feature")
    _git(project, "fetch", "-q", "origin")


def test_merge_of_main_into_ui_branch_still_blocks(project):
    _commit(project, "fix: button", **{"app/ui/button.tsx": "new\n"})
    _main_moves(project, **{"app/ui/other.tsx": "x\n", **_pair("main-story"),
                            ".process-work/plans/2026-12-01-main.md":
                                PLAN.format(tier=2, body="ui-check: n/a — main's plan")})
    _git(project, "merge", "-q", "--no-ff", "-m", "merge main", "origin/main")
    r = _check(project)
    assert r.returncode == 1, r.stdout  # main's pair and n/a are not this branch's


def test_backend_branch_merging_main_not_blocked(project):
    _commit(project, "feat: api", **{"server/api.py": "v2\n"})
    _main_moves(project, "feat: ui on main", **{"app/ui/other.tsx": "x\n"})  # main's own debt
    _git(project, "merge", "-q", "--no-ff", "-m", "merge main", "origin/main")
    r = _check(project)
    assert r.returncode == 0, r.stdout


def _forged_merge(project, subject, *refs, **files):
    """A merge commit with `subject` that also carries `files` (a forged train merge)."""
    _git(project, "merge", "-q", "--no-ff", "--no-commit", *refs)
    for rel, data in files.items():
        _write(project, rel, data)
    _git(project, "add", "-A")
    _git(project, "commit", "-qm", subject)


def test_forged_train_merge_first_after_main_moved_blocks(project):
    _main_moves(project, **{"app/ui/other.tsx": "x\n", **_pair("main-story")})
    _forged_merge(project, "train: merge main", "origin/main", **{"app/ui/evil.tsx": "evil\n"})
    r = _check(project)
    assert r.returncode == 1 and "evil.tsx" in r.stdout, r.stdout  # main's pair is not ours


def test_forged_train_merge_first_after_main_moved_na_only_blocks(project):
    _main_moves(project, **{"server/api.py": "v2\n"})  # only main's `ui-check: n/a` line
    _forged_merge(project, "train: merge main", "origin/main", **{"app/ui/evil.tsx": "evil\n"})
    r = _check(project)
    assert r.returncode == 1 and "evil.tsx" in r.stdout, r.stdout


@pytest.mark.parametrize("how", ["train-merges-main", "train-then-plain-merge"])
def test_backend_branch_with_train_subject_then_merging_main_not_blocked(project, how):
    _git(project, "checkout", "-q", "-b", "side", "origin/main")
    _commit(project, **{"server/side.py": "x\n"})
    _git(project, "checkout", "-q", "feature")
    _commit(project, "feat: api", **{"server/api.py": "v2\n"})
    if how == "train-then-plain-merge":
        _git(project, "merge", "-q", "--no-ff", "-m", "train: merge side", "side")
    _main_moves(project, "feat: ui on main", **{"app/ui/other.tsx": "x\n"})  # main's own debt
    subject = "train: merge main" if how == "train-merges-main" else "merge main"
    _git(project, "merge", "-q", "--no-ff", "-m", subject, "origin/main")
    r = _check(project)
    assert r.returncode == 0, r.stdout


def test_train_then_plain_merge_of_main_still_blocks(project):
    _git(project, "checkout", "-q", "-b", "side", "origin/main")
    _commit(project, **{"server/side.py": "x\n"})
    _git(project, "checkout", "-q", "feature")
    _git(project, "merge", "-q", "--no-ff", "-m", "train: merge side", "side")
    _main_moves(project, **{"app/ui/other.tsx": "x\n", **_pair("main-story")})
    _forged_merge(project, "merge main", "origin/main", **{"app/ui/evil.tsx": "evil\n"})
    r = _check(project)
    assert r.returncode == 1 and "evil.tsx" in r.stdout, r.stdout


def test_forged_octopus_train_merge_after_main_moved_blocks(project):
    _git(project, "checkout", "-q", "-b", "side", "origin/main")
    _commit(project, **{"server/side.py": "x\n"})
    _git(project, "checkout", "-q", "feature")
    _main_moves(project, **{"app/ui/other.tsx": "x\n", **_pair("main-story")})
    _forged_merge(project, "train: merge main", "origin/main", "side",
                  **{"app/ui/evil.tsx": "evil\n"})
    assert len(_git(project, "rev-parse", "HEAD^@").split()) == 3
    r = _check(project)
    assert r.returncode == 1 and "evil.tsx" in r.stdout, r.stdout


def test_train_merge_of_main_in_middle_judged_as_one_leg(project):
    _commit(project, "feat: api", **{"server/api.py": "v2\n"})
    _main_moves(project, "feat: ui on main", **{"app/ui/other.tsx": "x\n", **_pair("main-story")})
    _forged_merge(project, "train: merge main", "origin/main", **{"app/ui/evil.tsx": "evil\n"})
    _commit(project, "feat: api 2", **{"server/api.py": "v3\n"})
    r = _check(project)
    # one leg from base: the branch's own UI edit, never main's files seen as deleted
    assert r.returncode == 1 and "evil.tsx" in r.stdout and "other.tsx" not in r.stdout, r.stdout


def test_legs_one_leg_unless_rooted_at_base(project):
    def head():
        return _git(project, "rev-parse", "HEAD").strip()
    base = _git(project, "rev-parse", "origin/main").strip()
    _commit(project, **{"server/api.py": "v2\n"})
    for b, f in (("side", "server/s.py"), ("side2", "server/t.py")):
        _git(project, "checkout", "-q", "-b", b, "origin/main")
        _commit(project, **{f: "x\n"})
    _git(project, "checkout", "-q", "-b", "staging", "origin/main")
    _commit(project, "prep", **{"server/w.py": "w\n"})
    prep = head()
    _git(project, "merge", "-q", "--no-ff", "-m", "train: merge feature", "feature", "side")
    octo = head()
    _commit(project, "fix", **{"server/u.py": "u\n"})
    fix = head()
    _git(project, "merge", "-q", "--no-ff", "-m", "train: merge side2", "side2")
    t2 = head()
    # rooted at base: one leg per train merge (an octopus too), runs between them
    assert ue.legs(project, base) == [(base, prep, "this push"), (prep, octo, f"train merge {octo[:10]}"),
                                      (octo, fix, "this push"), (fix, t2, f"train merge {t2[:10]}")]
    # base not an ancestor of tip
    _git(project, "checkout", "-q", "-b", "other", "origin/main")
    _commit(project, **{"server/v.py": "v\n"})
    other = head()
    _git(project, "checkout", "-q", "staging")
    assert ue.legs(project, other) == [(other, "HEAD", "this push")]
    # a root commit on the chain (unrelated history)
    _git(project, "checkout", "-q", "--orphan", "lone")
    _git(project, "rm", "-rqf", ".")
    _commit(project, "root", **{"app/ui/evil.tsx": "evil\n"})
    _git(project, "merge", "-q", "--no-ff", "--allow-unrelated-histories", "-m", "train: merge side", "side")
    assert ue.legs(project, base) == [(base, "HEAD", "this push")]


def test_before_equal_to_other_storys_after_is_not_void(project):
    shared = img(block=(2, 2, 6, (0, 0, 255, 255)))
    _commit(project, _usable_commit(), **{"app/ui/button.tsx": "new\n",
                        **_pair("first", after=shared),
                        **_pair("second", before=shared, after=img(block=(9, 9, 6, (255, 255, 0, 255))))})
    r = _check(project)
    assert r.returncode == 0, r.stdout


def test_decode_short_ihdr_and_zero_dim_unmeasured():
    import struct

    def png(ihdr):
        def chunk(t, b):
            return struct.pack(">I", len(b)) + t + b + struct.pack(">I", zlib.crc32(t + b))
        return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(b"")) + chunk(b"IEND", b"")
    for data in (png(struct.pack(">IIBBBB", 4, 4, 8, 2, 0, 0)),
                 png(struct.pack(">IIBBBBB", 0, 4, 8, 2, 0, 0, 0))):
        with pytest.raises(ue.Unmeasured):
            ue.decode_png(data)
        assert ue.verdict(data, img())["measured"] is False


def test_blobs_skips_non_blob_objects_in_step(project):
    _commit(project, **_pair("btn"))
    commit = _git(project, "rev-parse", "HEAD").strip()
    blob = _git(project, "rev-parse", "HEAD:.process-work/reviews/btn/after-x-375-light.png").strip()
    got = ue.blobs(project, [commit, blob])
    assert commit not in got and got[blob].startswith(b"\x89PNG")


def test_verdicts_not_cached_when_batch_read_fails(project, monkeypatch):
    _commit(project, **_pair("btn"))
    real = ue._git

    def failing(root, *args, **kw):
        return None if args[:2] == ("cat-file", "--batch") else real(root, *args, **kw)
    monkeypatch.setattr(ue, "_git", failing)
    rows = ue.changes(project, "HEAD", 7)
    assert rows and rows[0]["verdict"]["visible"] and not rows[0]["verdict"]["measured"]
    assert not ue.Cache(project).data["verdicts"]  # a failed read is not "too large" for good
    monkeypatch.setattr(ue, "_git", real)
    rows = ue.changes(project, "HEAD", 7)
    assert rows[0]["verdict"]["measured"], rows[0]["verdict"]


def test_verdicts_saved_while_decoding(project, monkeypatch):
    files = {}
    for i in range(12):
        files.update(_pair(f"s{i}", after=img(block=(1, 1, 5, (i * 20, 0, 0, 255)))))
    _commit(project, **files)
    real, calls = ue.verdict, []

    def flaky(b, a):
        calls.append(1)
        if len(calls) > 10:
            raise TimeoutError("killed")
        return real(b, a)
    monkeypatch.setattr(ue, "verdict", flaky)
    with pytest.raises(TimeoutError):
        ue.changes(project, "HEAD", 7)
    assert len(ue.Cache(project).data["verdicts"]) >= ue.SAVE_EVERY  # the work done is kept


# === v2.119 U (#498): the usability verdict, the stress fixture ==========================

import hashlib  # noqa: E402

REASON = "long names fit and the search sits above the list"


def _blob(data: bytes) -> str:
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


def _afters(files: dict) -> list[tuple[str, str]]:
    """(rest, blob id) of every AFTER image in a `_pair`-style dict."""
    out = []
    for rel, data in files.items():
        key = ue.pair_key(rel.rsplit("/", 1)[-1])
        if key and key[0] == "after":
            out.append((key[1], _blob(data)))
    return out


def _block(files: dict, verdict: str = "usable", *, ux: dict | None = None, skip=(), order="screen-first",
           extra: str = "") -> str:
    """A judging block for the AFTERs of `files`."""
    keys = {k: "ok" for k in ue.UX_KEYS} | (ux or {})
    lines = [f"UX {k}: {v} — the {k} reads clearly on the stress render" for k, v in keys.items() if k not in skip]
    for rest, blob in _afters(files):
        screen = f"SCREEN {rest} @{blob[:7]}: the whole screen — search on top, the list below, {REASON}"
        delta = f"DELTA {rest} @{blob[:7]}: the button colour changed"
        lines += [screen, delta] if order == "screen-first" else [delta, screen]
    if verdict is not None:
        lines.append(f"Usability: {verdict} — {REASON}")
    return "\n".join(lines) + ("\n" + extra if extra else "")


def _usable_report(work: str, files: dict, rnd: int | str | None = 1, name: str | None = None,
                   body: str | None = None, **kw) -> dict:
    """A review report of `work` (named by slug) judging the AFTERs of `files`."""
    head = f"review: {work}\nwork: {work}\n" + (f"round: {rnd}\n" if rnd is not None else "")
    rel = f".process-work/reviews/{name or f'{work}-r{rnd}'}.md"
    return {rel: head + "\n## Verdict\n\n" + (body if body is not None else _block(files, **kw)) + "\n"}


def _usable_commit(verdict: str = "usable", extra: str = "") -> str:
    return f"ui: change\n\nusability: {verdict} — {REASON}" + (f"\n{extra}" if extra else "")


def _tier2(project, files=None, *, report=True, tier=2, slug="btn", msg="work", **more):
    """A Tier `tier` plan `<slug>` with a UI change, its pair and (by default) a usable report."""
    files = _pair(slug) if files is None else files
    allf = {"app/ui/button.tsx": f"new {slug}\n",
            f".process-work/plans/2026-12-01-{slug}.md": PLAN.format(tier=tier, body=UI_BLOCK), **files}
    if report:
        allf.update(_usable_report(slug, files))
    allf.update(more)
    _commit(project, msg, **allf)
    return files


def _usab(r) -> bool:
    return "sability" in r.stdout


# --- T2: the grammar, unit -----------------------------------------------------------------

def _p(rest="x-375-light", blob="a" * 40, d=".process-work/reviews/s"):
    return ue.Pair(d, rest, f"{d}/after-{rest}.png", f"{d}/before-{rest}.png", blob, "b" * 40)


def _ux(**over):
    keys = {k: "ok" for k in ue.UX_KEYS} | over
    return "\n".join(f"UX {k}: {v} — the {k} is clear here" for k, v in keys.items())


_S = "SCREEN x-375-light @aaaaaaa: the whole screen reads well"
_D = "DELTA x-375-light @aaaaaaa: none"


@pytest.mark.parametrize("text, ok, says", [
    (f"{_ux()}\n{_S}\n{_D}\nUsability: usable — it reads well", True, ""),
    (f"- **{_ux()}**\n- {_S}\n- {_D}\n- **Usability:** usable: it reads well", True, ""),
    (f"{_ux()}\n{_S}\n{_D}\nusability: USABLE - it reads well", True, ""),
    (f"{_ux(volume='issue')}\n{_S}\n{_D}\nUsability: usable — it reads well", False, "malformed"),
    (f"{_ux(volume='issue')}\n{_S}\n{_D}\nUsability: limited — names cut", False, "limited"),
    (f"{_ux()}\n{_S}\n{_D}\nUsability: not usable — broken", False, "not usable"),
    (f"{_ux()}\n{_D}\n{_S}\nUsability: usable — it reads well", False, "whole screen"),
    (f"{_ux()}\n{_S}\nUsability: usable — it reads well", False, "missing"),
    (f"{_ux()}\n{_S}\n{_S}\n{_D}\nUsability: usable — it reads well", False, "repeated"),
    (f"{_ux()}\nSCREEN x-375-light @bbbbbbb: x y z\n{_D}\nUsability: usable — fine all", False, "no judged pair"),
    (f"{_ux()}\nSCREEN other @aaaaaaa: x y z\n{_S}\n{_D}\nUsability: usable — fine all", False, "no judged pair"),
    (f"{_ux()}\n{_S}\n{_D}\nUsability: usable — <reasons>", False, "no reason"),
    (f"{_ux()}\n{_S}\n{_D}\nUsability: usable — TODO", False, "no reason"),
    (f"{_ux()}\n{_S}\n{_D}\nUsability: usable — ok", False, "no reason"),
    (f"{_ux()}\n{_S}\n{_D}", False, "Usability: usable|limited|not usable"),
    (f"{_ux()}\n{_S}\n{_D}\nUsability: usable — fine all\nUsability: usable — fine all", False, "one verdict"),
    (f"{_ux()}\n{_S}\n{_D}\nUsability: great — fine all", False, "must read"),
    (f"{_ux()}\nUX layout: ok — this and that\n{_S}\n{_D}\nUsability: usable — fine all", False, "no key"),
    (f"{_ux()}\nUX volume: issue — cut names\n{_S}\n{_D}\nUsability: limited — fine all", False, "2 times"),
    ("\n".join(ln for ln in _ux().splitlines() if "tasks" not in ln) + f"\n{_S}\n{_D}\nUsability: usable — fine all",
     False, "UX tasks"),
    (f"```\n{_ux()}\n{_S}\n{_D}\nUsability: usable — it reads well\n```", False, "missing"),
    (f"<!--\n{_ux()}\n{_S}\n{_D}\nUsability: usable — it reads well\n-->", False, "missing"),
    (f"{_ux()}\nSCREEN x-375-light @aaaaaaa: compare @deadbee: the whole list\n{_D}\nUsability: usable — fine all",
     True, ""),
])
def test_usability_problems_unit(text, ok, says):
    got = ue.usability_problems(text, [_p()])
    assert (got == []) is ok, got
    if says:
        assert any(says in g for g in got), got


def test_usability_limited_ok_waives_only_limited():
    # v2.133 U4: six keys unchanged; meanings name the visible consequence, #498 clause kept
    assert ue.UX_KEYS == ("purpose", "primary", "controls", "volume", "states", "tasks")
    assert ue.UX_MEANING["primary"] == "visual hierarchy leads to the primary action"
    assert ue.UX_MEANING["controls"] == "each control's effect is clear, with labels and grouping where needed"
    assert ue.UX_MEANING["states"] == ("captured states are visibly distinct and unambiguous "
                                       "(empty, error, focus, hover, selection)")
    # negative control: distinct badges whose meaning is unclear are a states issue, never usable
    unclear = _ux(states="issue").replace("the states is clear here", "badges differ but their meaning is unclear")
    assert ue.usability_problems(f"{unclear}\n{_S}\n{_D}\nUsability: usable — reads well", [_p()])
    assert ue.usability_problems(f"{unclear}\n{_S}\n{_D}\nUsability: limited — state meaning unclear", [_p()])
    assert "a new navigation surface says what it does" in ue.UX_MEANING["purpose"]
    limited = f"{_ux(volume='issue')}\n{_S}\n{_D}\nUsability: limited — names cut at 40 characters"
    assert ue.usability_problems(limited, [_p()], limited_ok=True) == []
    worse = f"{_ux()}\n{_S}\n{_D}\nUsability: not usable — broken here"
    assert ue.usability_problems(worse, [_p()], limited_ok=True)


def test_same_pair_in_slug_and_stem_dirs_needs_one_line():
    pairs = [_p(d=".process-work/reviews/btn"), _p(d=".process-work/reviews/2026-12-01-btn")]
    text = f"{_ux()}\n{_S}\n{_D}\nUsability: usable — it reads well"
    assert ue.usability_problems(text, pairs) == []


def test_reason_with_commit_ref_parses():
    text = f"{_ux()}\nSCREEN x-375-light @aaaaaaa: as in @deadbee: the whole list\n{_D}\nUsability: usable — fine all"
    assert ue.usability_problems(text, [_p()]) == []


def test_rest_with_at_sign_parses_unit():
    p = _p(rest="hero@2x-375-light")
    text = (f"{_ux()}\nSCREEN hero@2x-375-light @aaaaaaa: the whole hero\n"
            f"DELTA hero@2x-375-light @aaaaaaa: none\nUsability: usable — fine all")
    assert ue.usability_problems(text, [p]) == []


@pytest.mark.parametrize("line, ok", [
    ("DECISION 2026-12-02 steward: usability-limited work=btn after=aaaaaaa — the owner accepts cut names", True),
    ("- DECISION 2026-12-02 owner: usability-limited work=btn after=aaaaaaa,bbbbbbb — accepted for now", True),
    ("DECISION 2026-12-02 steward: usability-limited work=api after=aaaaaaa — the owner accepts it", False),
    ("DECISION 2026-12-02 steward: usability-limited work=btn after=aaaaa — the owner accepts it", False),
    ("DECISION 2026-12-02 steward: usability-limited work=btn after= — the owner accepts it", False),
    ("DECISION 2026-12-02 steward: usability-limited work=btn after=ccccccc — the owner accepts it", False),
    ("DECISION 2026-12-02 steward: usability-limited work=btn after=aaaaaaa — <reasons>", False),
    ("DECISION 2026-12-02 steward: the usability is limited, work=btn after=aaaaaaa — fine by me", False),
    ("DECISION 2026-12-02 worker: usability-limited work=btn after=aaaaaaa — fine by me", False),
])
def test_steward_line_unit(line, ok):
    assert ue.steward_line_ok(line, [_p()], {"btn", "2026-12-01-btn"}) is ok


@pytest.mark.parametrize("data, ok", [
    ({"synthetic": True, "entries": 30, "longest": 60, "empty": True}, True),
    ({"synthetic": "true", "entries": 30, "longest": 60, "empty": True}, False),
    ({"synthetic": True, "entries": True, "longest": 60, "empty": True}, False),
    ({"synthetic": True, "entries": 30, "longest": 60.0, "empty": True}, False),
    ({"synthetic": True, "entries": 30, "longest": 60, "empty": "no"}, False),
    ({"synthetic": True, "entries": 3, "longest": 60, "empty": False}, False),
    ({"synthetic": True, "entries": 30, "longest": 6, "empty": False}, False),
    ([{"synthetic": True}], False),
    ("x", False),
])
def test_gate_rejects_bool_entries_and_non_object_manifest(data, ok):
    cfg = {"generator": ["g"], "min_longest": 48, "min_entries": 20}
    assert (ue.manifest_problem(data, cfg) is None) is ok
    entry = ("100644", "0" * 40, ".process-work/reviews/s/ui-fixture.json")
    assert (ue.fixture_problem(entry, json.dumps(data).encode(), cfg) is None) is ok


# --- T3: the Tier 2+ verdict at the D8 arm -----------------------------------------------

def test_tier2_pair_without_usability_report_blocks_at_merge(project):
    _tier2(project, report=False)
    r = _check(project)
    assert r.returncode == 1 and "2026-12-01-btn.md" in r.stdout and _usab(r), r.stdout
    g = _review_gate(project, merge=True)
    assert g.returncode != 0 and "D8" in g.stdout and _usab(g), g.stdout


def test_tier2_report_usable_passes(project):
    _tier2(project)
    r = _check(project)
    assert r.returncode == 0, r.stdout


def test_tier2_report_limited_blocks(project):
    files = _pair("btn")
    _tier2(project, files, report=False, **_usable_report("btn", files, verdict="limited",
                                                          ux={"volume": "issue"}))
    r = _check(project)
    assert r.returncode == 1 and "limited" in r.stdout, r.stdout


def test_not_usable_blocks(project):
    files = _pair("btn")
    _tier2(project, files, report=False, **_usable_report("btn", files, verdict="not usable",
                                                          ux={"controls": "issue"}))
    r = _check(project)
    assert r.returncode == 1 and "not usable" in r.stdout, r.stdout


def test_usable_with_ux_issue_is_malformed(project):
    files = _pair("btn")
    _tier2(project, files, report=False, **_usable_report("btn", files, ux={"volume": "issue"}))
    r = _check(project)
    assert r.returncode == 1 and "malformed" in r.stdout, r.stdout


def test_missing_ux_key_blocks(project):
    files = _pair("btn")
    _tier2(project, files, report=False, **_usable_report("btn", files, skip=("states",)))
    r = _check(project)
    assert r.returncode == 1 and "UX states" in r.stdout, r.stdout


def test_duplicate_conflicting_ux_key_blocks(project):
    files = _pair("btn")
    _tier2(project, files, report=False, **_usable_report(
        "btn", files, extra="UX volume: issue — names are cut at forty characters"))
    r = _check(project)
    assert r.returncode == 1 and "UX volume" in r.stdout, r.stdout


def test_delta_before_screen_blocks(project):
    files = _pair("btn")
    _tier2(project, files, report=False, **_usable_report("btn", files, order="delta-first"))
    r = _check(project)
    assert r.returncode == 1 and "whole screen" in r.stdout, r.stdout


def test_screen_missing_for_judged_pair_blocks(project):
    files = _pair("btn")
    other = _pair("btn", rest="y-1440-dark", after=img(block=(3, 3, 5, (0, 0, 255, 255))),
                  before=img(colour=(1, 1, 1, 255)))
    _tier2(project, {**files, **other}, report=False, **_usable_report("btn", files))
    r = _check(project)
    assert r.returncode == 1 and "y-1440-dark" in r.stdout, r.stdout


def test_duplicate_screen_line_blocks(project):
    files = _pair("btn")
    (rest, blob), = _afters(files)
    _tier2(project, files, report=False, **_usable_report(
        "btn", files, extra=f"SCREEN {rest} @{blob[:7]}: the whole screen again, it reads fine"))
    r = _check(project)
    assert r.returncode == 1 and "repeated" in r.stdout, r.stdout


def test_rest_with_at_sign_parses(project):
    files = _pair("btn", rest="hero@2x-375-light")
    _tier2(project, files)
    r = _check(project)
    assert r.returncode == 0, r.stdout


def test_screen_blob_id_mismatch_blocks(project):
    _tier2(project)
    # the AFTER swapped after the review: the report's `@<id>` names the old image
    _commit(project, "re-render", **_pair("btn", after=img(block=(9, 9, 6, (0, 255, 255, 255)))))
    r = _check(project)
    assert r.returncode == 1 and _usab(r), r.stdout


def test_placeholder_reason_blocks(project):
    files = _pair("btn")
    report = _usable_report("btn", files)
    rel, text = next(iter(report.items()))
    _tier2(project, files, report=False, **{rel: text.replace(f"Usability: usable — {REASON}",
                                                               "Usability: usable — <reasons>")})
    r = _check(project)
    assert r.returncode == 1 and "no reason" in r.stdout, r.stdout


def test_usability_in_fence_does_not_count(project):
    files = _pair("btn")
    _tier2(project, files, report=False, **_usable_report("btn", files, body="```\n" + _block(files) + "\n```"))
    r = _check(project)
    assert r.returncode == 1 and _usab(r), r.stdout


def test_report_of_other_work_does_not_count(project):
    files = _pair("btn")
    _tier2(project, files, report=False, **_usable_report("other", files))
    r = _check(project)
    assert r.returncode == 1 and _usab(r), r.stdout


def test_sibling_plan_report_does_not_count(project):
    files = _pair("btn")
    sib = {".process-work/plans/2026-12-01-btn-b.md": PLAN.format(tier=2, body="ui-check: n/a — carried along")}
    # phase b's report, named for phase b, its header naming the shared issue
    rep = {".process-work/reviews/btn-b-r1.md": "review: btn-b\nwork: #1\nround: 1\n\n" + _block(files) + "\n"}
    _tier2(project, files, report=False, **sib, **rep)
    r = _check(project)
    assert r.returncode == 1 and "2026-12-01-btn.md" in r.stdout and _usab(r), r.stdout


def test_symlink_report_does_not_count(project):
    files = _pair("btn")
    (rel, text), = _usable_report("btn", files).items()
    _tier2(project, files, report=False, **{"docs/notes/real.md": text})
    os.symlink("../../docs/notes/real.md", project / rel)
    _commit(project)
    r = _check(project)
    assert r.returncode == 1 and _usab(r), r.stdout


def test_plan_review_report_does_not_count(project):
    files = _pair("btn")
    (rel, text), = _usable_report("btn", files).items()
    _tier2(project, files, report=False, **{rel: text.replace("round: 1\n", "round: 1\nphase: plan\n")})
    r = _check(project)
    assert r.returncode == 1 and _usab(r), r.stdout


def test_report_without_round_header_blocks(project):
    files = _pair("btn")
    _tier2(project, files, report=False, **_usable_report("btn", files, rnd=None, name="btn-review"))
    r = _check(project)
    assert r.returncode == 1 and "round:" in r.stdout, r.stdout


@pytest.mark.parametrize("rnd", ["0", "two", "1\nround: 2"])
def test_round_zero_or_text_or_duplicate_blocks(project, rnd):
    files = _pair("btn")
    _tier2(project, files, report=False, **_usable_report("btn", files, rnd=rnd, name="btn-review"))
    r = _check(project)
    assert r.returncode == 1 and "round:" in r.stdout, r.stdout


def test_newest_round_decides(project):
    files = _pair("btn")
    _tier2(project, files, **_usable_report("btn", files, rnd=2, verdict="limited", ux={"volume": "issue"}))
    r = _check(project)
    assert r.returncode == 1 and "limited" in r.stdout, r.stdout


def test_newest_round_without_verdict_blocks(project):
    files = _pair("btn")
    _tier2(project, files, **{".process-work/reviews/btn-r2.md": "review: btn\nwork: btn\nround: 2\n\nAll fine.\n"})
    r = _check(project)
    assert r.returncode == 1 and "round 2" in r.stdout, r.stdout


def test_round1_limited_fix_round2_since_bundle_usable_merges(project):
    files = _pair("btn")
    _tier2(project, files, report=False, **_usable_report("btn", files, verdict="limited", ux={"volume": "issue"}))
    fixed = _pair("btn", after=img(block=(4, 4, 7, (0, 99, 255, 255))))
    _commit(project, "fix: wider column", **{"app/ui/button.tsx": "wider\n", **fixed,
                                              **_usable_report("btn", fixed, rnd=2)})
    r = _check(project)
    assert r.returncode == 0, r.stdout


def test_report_from_base_not_fresh_blocks(project):
    files = _pair("btn")
    _commit(project, **_usable_report("btn", files))
    _git(project, "push", "-q", "origin", "feature:main")
    _git(project, "fetch", "-q", "origin")
    _tier2(project, files, report=False)
    r = _check(project)
    assert r.returncode == 1 and _usab(r), r.stdout


def test_identical_pair_with_ui_change_owes_verdict(project):
    a = img()
    _tier2(project, _pair("btn", before=a, after=a), report=False)
    r = _check(project)
    assert r.returncode == 1 and _usab(r), r.stdout


def test_void_twin_beside_good_pair_is_still_judged(project):
    a, b = img(colour=(5, 5, 5, 255)), img(block=(1, 1, 5, (9, 0, 0, 255)))
    twins = {**_pair("btn", before=a, after=b, rest="t-375-light"),
             **_pair("btn", before=a, after=b, rest="t-1440-dark")}
    good = _pair("btn")
    _tier2(project, {**twins, **good}, report=False, **_usable_report("btn", good))
    r = _check(project)
    assert r.returncode == 1 and "t-375-light" in r.stdout, r.stdout


def test_after_only_new_screen_is_judged(project):
    good = _pair("btn")
    new = {".process-work/reviews/btn/after-new-375-light.png": img(block=(2, 2, 9, (0, 0, 0, 255)))}
    _tier2(project, {**good, **new}, report=False, **_usable_report("btn", good))
    r = _check(project)
    assert r.returncode == 1 and "new-375-light" in r.stdout, r.stdout
    _commit(project, "review", **_usable_report("btn", {**good, **new}, rnd=2))
    assert _check(project).returncode == 0


def test_byte_different_pixel_equal_pair_is_judged(project):
    w, h = 6, 4
    rows = [bytes([10, 20, 30] * w) for _ in range(h)]
    before, after = _filtered_png(w, h, rows, 2, 3, [0]), _filtered_png(w, h, rows, 2, 3, [1])
    assert before != after and not ue.verdict(before, after)["visible"]
    _tier2(project, _pair("btn", before=before, after=after), report=False)
    r = _check(project)
    assert r.returncode == 1 and _usab(r), r.stdout


def test_train_leg_reads_passenger_report(project):
    _tier2(project)
    _git(project, "checkout", "-q", "-b", "backend", "origin/main")
    _commit(project, **{"server/api.py": "v2\n"})
    _train(project, ["feature", "backend"])
    assert _check(project).returncode == 0
    _git(project, "checkout", "-q", "-b", "nofeature", "origin/main")
    _git(project, "checkout", "-q", "feature")
    _git(project, "rm", "-q", ".process-work/reviews/btn-r1.md")
    _commit(project, "drop the report")
    _git(project, "branch", "-q", "-D", "staging")
    _train(project, ["feature", "backend"])
    r = _check(project)
    assert r.returncode == 1 and "train merge" in r.stdout and _usab(r), r.stdout


def test_branch_push_missing_verdict_is_note(project):
    _tier2(project, report=False)
    r = _review_gate(project, merge=False)
    line = next((ln for ln in r.stdout.splitlines() if "D8" in ln and "sability" in ln), "")
    assert line and "note only" in r.stdout, r.stdout


def test_lens_with_ux_issue_but_malformed_verdict_blocks(project):
    files = _pair("btn")
    lens = {".process-work/reviews/btn-lens-r1.md":
            "review: btn\nwork: btn\nround: 1\n\nUX volume: issue — names are cut at forty characters\n"}
    _tier2(project, files, **lens)
    r = _check(project)
    assert r.returncode == 1 and "btn-lens-r1.md" in r.stdout, r.stdout


def test_post_pass_rerender_same_round_passes(project):
    _tier2(project)
    again = _pair("btn", after=img(block=(6, 6, 6, (40, 40, 200, 255))))
    _commit(project, "re-render", **again, **_usable_report("btn", again, name="btn-r1-again"))
    r = _check(project)
    assert r.returncode == 0, r.stdout


def test_same_round_two_lenses_conflicting_verdict_blocks(project):
    files = _pair("btn")
    _tier2(project, files, **_usable_report("btn", files, name="btn-lens", verdict="not usable",
                                            ux={"tasks": "issue"}))
    r = _check(project)
    assert r.returncode == 1 and ("disagree" in r.stdout or "not usable" in r.stdout), r.stdout


def test_plan_on_main_tier3_after_swapped_post_pass_blocks(project):
    _tier2(project, tier=3)
    _git(project, "push", "-q", "origin", "feature:main")
    _git(project, "fetch", "-q", "origin")
    # a later push records the pass and swaps the AFTER, carrying no plan change
    review = ("REVIEW work=btn tier=3 reviewer=fresh model=cross independence=bundle,non-implementing,"
              "cross-model verdict=pass round=1")
    _commit(project, "attest", **{".process-work/journal/2026-12-02.md": review + "\n",
                                  "app/ui/button.tsx": "swapped\n",
                                  **_pair("btn", after=img(block=(8, 8, 6, (250, 0, 250, 255))))})
    r = _check(project)
    assert r.returncode == 1 and "2026-12-01-btn.md" in r.stdout and _usab(r), r.stdout


# --- the steward's decision (Q3) -----------------------------------------------------------

def _steward(files, work="btn", who="steward", after=None, tag="usability-limited"):
    ids = after if after is not None else ",".join(b[:7] for _r, b in _afters(files))
    return f"DECISION 2026-12-02 {who}: {tag} work={work} after={ids} — the owner accepts cut names for now"


def _limited(project, files, line=None, verdict="limited", **kw):
    body = PLAN.format(tier=2, body=UI_BLOCK + ("\n" + line + "\n" if line else ""))
    _commit(project, **{"app/ui/button.tsx": "new\n", ".process-work/plans/2026-12-01-btn.md": body, **files,
                        **_usable_report("btn", files, verdict=verdict, ux={"volume": "issue"}, **kw)})


def test_steward_limited_decision_passes(project):
    files = _pair("btn")
    _limited(project, files, _steward(files))
    r = _check(project)
    assert r.returncode == 0, r.stdout


def test_steward_decision_does_not_pass_not_usable(project):
    files = _pair("btn")
    _limited(project, files, _steward(files), verdict="not usable")
    assert _check(project).returncode == 1


def test_steward_decision_does_not_pass_malformed_block(project):
    files = _pair("btn")
    _limited(project, files, _steward(files), skip=("tasks",))
    r = _check(project)
    assert r.returncode == 1 and "UX tasks" in r.stdout, r.stdout


def test_steward_decision_for_other_work_blocks(project):
    files = _pair("btn")
    _limited(project, files, _steward(files, work="api"))
    assert _check(project).returncode == 1


def test_general_decision_mentioning_usability_blocks(project):
    files = _pair("btn")
    _limited(project, files, _steward(files, tag="usability limited, fine"))
    assert _check(project).returncode == 1


def test_steward_decision_stale_after_blob_blocks(project):
    files = _pair("btn")
    _limited(project, files, _steward(files))
    again = _pair("btn", after=img(block=(7, 7, 7, (1, 200, 1, 255))))
    _commit(project, "re-render", **again, **_usable_report("btn", again, rnd=2, verdict="limited",
                                                            ux={"volume": "issue"}))
    r = _check(project)
    assert r.returncode == 1 and "limited" in r.stdout, r.stdout


@pytest.mark.parametrize("after", ["abc12", ""])
def test_steward_decision_short_or_empty_after_prefix_blocks(project, after):
    files = _pair("btn")
    _limited(project, files, _steward(files, after=after))
    assert _check(project).returncode == 1


def test_steward_line_in_journal_shard_passes(project):
    files = _pair("btn")
    _limited(project, files, **{})
    _commit(project, "steward", **{".process-work/journal/2026-12-02.md": _steward(files) + "\n"})
    assert _check(project).returncode == 0


def test_preexisting_same_day_journal_line_does_not_count(project):
    files = _pair("btn")
    shard = ".process-work/journal/2026-12-02.md"
    _commit(project, "steward", **{shard: _steward(files) + "\n"})
    _git(project, "push", "-q", "origin", "feature:main")
    _git(project, "fetch", "-q", "origin")
    _limited(project, files, **{})
    _commit(project, "journal", **{shard: _steward(files) + "\nanother line of the day\n"})
    r = _check(project)
    assert r.returncode == 1 and "limited" in r.stdout, r.stdout


def test_archive_move_keeps_steward_line_not_new(project):
    files = _pair("btn")
    plan = ".process-work/plans/2026-12-01-btn.md"
    _commit(project, **{plan: PLAN.format(tier=2, body=UI_BLOCK + "\n" + _steward(files) + "\n")})
    _git(project, "push", "-q", "origin", "feature:main")
    _git(project, "fetch", "-q", "origin")
    _git(project, "mv", plan, ".process-work/plans/archive/2026-12-01-btn.md")
    _commit(project, **{"app/ui/button.tsx": "new\n", **files,
                        ".process-work/plans/archive/2026-12-01-btn.md":
                            PLAN.format(tier=2, body=UI_BLOCK + "\n" + _steward(files) + "\n\nmerged\n"),
                        **_usable_report("btn", files, verdict="limited", ux={"volume": "issue"})})
    r = _check(project)
    assert r.returncode == 1 and "limited" in r.stdout, r.stdout


# --- Tier 0–1: the implementer's commit line (Q1 = A) -------------------------------------

def test_planless_pair_without_usability_line_blocks(project):
    _commit(project, **{"app/ui/button.tsx": "new\n", **_pair("button")})
    r = _check(project)
    assert r.returncode == 1 and "usability:" in r.stdout, r.stdout


def test_planless_usable_line_passes(project):
    _commit(project, _usable_commit(), **{"app/ui/button.tsx": "new\n", **_pair("button")})
    r = _check(project)
    assert r.returncode == 0, r.stdout


def test_planless_usability_limited_blocks(project):
    _commit(project, _usable_commit("limited"), **{"app/ui/button.tsx": "new\n", **_pair("button")})
    r = _check(project)
    assert r.returncode == 1 and "limited" in r.stdout, r.stdout


def test_planless_limited_with_steward_line_passes(project):
    files = _pair("button")
    line = _steward(files).replace(" work=btn", "")
    _commit(project, _usable_commit("limited", extra=line), **{"app/ui/button.tsx": "new\n", **files})
    r = _check(project)
    assert r.returncode == 0, r.stdout


def test_planless_usable_before_last_ui_commit_blocks(project):
    _commit(project, _usable_commit(), **{"app/ui/button.tsx": "new\n", **_pair("button")})
    _commit(project, "fix: redesign", **{"app/ui/button.tsx": "redesigned\n"})
    r = _check(project)
    assert r.returncode == 1 and "usability:" in r.stdout, r.stdout


@pytest.mark.parametrize("first, last, ok", [("limited", "usable", True), ("usable", "limited", False)])
def test_planless_newest_line_decides_topo_order(project, first, last, ok):
    _commit(project, _usable_commit(first), **{"app/ui/button.tsx": "new\n", **_pair("button")})
    _commit(project, _usable_commit(last), **{"server/api.py": "v2\n"})
    assert (_check(project).returncode == 0) is ok


def test_planless_placeholder_reason_blocks(project):
    _commit(project, "ui\n\nusability: usable — <reasons>", **{"app/ui/button.tsx": "new\n", **_pair("button")})
    assert _check(project).returncode == 1


def test_tier1_plan_needs_commit_line(project):
    files = {"app/ui/button.tsx": "new\n", **_pair("btn"),
             ".process-work/plans/2026-12-01-btn.md": PLAN.format(tier=1, body="")}
    _commit(project, **files)
    r = _check(project)
    assert r.returncode == 1 and "usability:" in r.stdout, r.stdout
    _commit(project, _usable_commit(), **{"server/api.py": "v2\n"})
    assert _check(project).returncode == 0


def test_planless_git_log_failure_is_finding(project, monkeypatch):
    _commit(project, _usable_commit(), **{"app/ui/button.tsx": "new\n", **_pair("button")})
    base = _git(project, "rev-parse", "origin/main").strip()
    real = ue._git

    def failing(root, *args, **kw):
        return None if args[:2] == ("log", "--topo-order") else real(root, *args, **kw)
    monkeypatch.setattr(ue, "_git", failing)
    findings, _notes = ue.d8_findings(project, base)
    assert findings and any("unknown is no pass" in f for f in findings), findings


def test_planless_parallel_ui_branch_after_line_blocks(project):
    _git(project, "checkout", "-q", "-b", "side")
    _commit(project, "side: ui", **{"app/ui/side.tsx": "side\n"})
    _git(project, "checkout", "-q", "feature")
    _commit(project, _usable_commit(), **{"app/ui/button.tsx": "new\n", **_pair("button")})
    _git(project, "merge", "-q", "--no-ff", "-m", "merge side", "side")
    r = _check(project)
    assert r.returncode == 1 and "usability:" in r.stdout, r.stdout


def test_planless_ui_edit_in_merge_commit_blocks(project):
    _git(project, "checkout", "-q", "-b", "side")
    _commit(project, "side: api", **{"server/side.py": "x\n"})
    _git(project, "checkout", "-q", "feature")
    _commit(project, _usable_commit(), **{"app/ui/button.tsx": "new\n", **_pair("button")})
    _forged_merge(project, "merge side", "side", **{"app/ui/button.tsx": "changed in the merge\n"})
    r = _check(project)
    assert r.returncode == 1 and "usability:" in r.stdout, r.stdout


def test_planless_stale_na_does_not_waive_not_usable(project):
    _commit(project, "fix: spacing\n\nui-check: n/a — whitespace only", **{"app/ui/button.tsx": "new\n"})
    _commit(project, _usable_commit("not usable"), **{"app/ui/button.tsx": "redesign\n", **_pair("button")})
    r = _check(project)
    assert r.returncode == 1 and "not usable" in r.stdout, r.stdout


def test_planless_stale_na_before_ui_edit_waives_nothing(project):
    _commit(project, "fix: spacing\n\nui-check: n/a — whitespace only", **{"app/ui/button.tsx": "new\n"})
    _commit(project, "feat: redesign", **{"app/ui/button.tsx": "redesign\n"})
    assert _check(project).returncode == 1


# --- the stress fixture at the gate ------------------------------------------------------

GEN = {"generator": ["python3", "tools/gen.py"], "min_longest": 48, "min_entries": 20}


def _cfg(fx, ui=("app/ui/**",)) -> dict:
    data = {"areas": {"ui": list(ui)}}
    if fx is not None:
        data["ui_fixture"] = fx
    return {"docs/process/testing.local.json": json.dumps(data)}


def _manifest(story="button", **over) -> dict:
    data = {"synthetic": True, "entries": 25, "longest": 60, "empty": True,
            "generator": ["python3", "tools/gen.py"], "generated_at": "2026-12-02T10:00:00+00:00",
            "story": story} | over
    return {f".process-work/reviews/{story}/ui-fixture.json": json.dumps(data)}


def _ui_push(project, *, manifest=None, story="button", **more):
    _commit(project, _usable_commit(), **{"app/ui/button.tsx": "new\n", **_pair(story),
                                          **(manifest if manifest is not None else {}), **more})


def test_fixture_declared_pair_without_manifest_blocks(project):
    _commit(project, "cfg", **_cfg(GEN))
    _ui_push(project)
    r = _check(project)
    assert r.returncode == 1 and "ui-fixture.json" in r.stdout, r.stdout
    _commit(project, "fixture", **_manifest())
    r = _check(project)
    assert r.returncode == 0, r.stdout


def test_fixture_manifest_below_floor_blocks(project):
    _commit(project, "cfg", **_cfg(GEN))
    _ui_push(project, manifest=_manifest(longest=12))
    r = _check(project)
    assert r.returncode == 1 and "below the floor" in r.stdout, r.stdout


def test_fixture_manifest_synthetic_string_blocks(project):
    _commit(project, "cfg", **_cfg(GEN))
    _ui_push(project, manifest=_manifest(synthetic="true"))
    r = _check(project)
    assert r.returncode == 1 and "synthetic" in r.stdout, r.stdout


def test_fixture_manifest_symlink_blocks(project):
    _commit(project, "cfg", **_cfg(GEN))
    (rel, text), = _manifest().items()
    _ui_push(project, **{"docs/real-fixture.json": text})
    os.symlink("../../../docs/real-fixture.json", project / rel)
    _commit(project, "link")
    r = _check(project)
    assert r.returncode == 1 and "regular file" in r.stdout, r.stdout


def test_fixture_floor_is_max_over_sources(project):
    _commit(project, "cfg", **_cfg(GEN))
    _git(project, "push", "-q", "origin", "feature:main")
    _git(project, "fetch", "-q", "origin")
    _commit(project, "lower", **_cfg(GEN | {"min_longest": 5}))
    _ui_push(project, manifest=_manifest(longest=12))
    r = _check(project)
    assert r.returncode == 1 and "below the floor of 48" in r.stdout, r.stdout


def test_worktree_only_fixture_config_counts_with_note(project):
    _untrack_config(project)
    (project / "docs/process/testing.local.json").write_text(json.dumps(
        {"areas": {"ui": ["app/ui/**"]}, "ui_fixture": GEN}))
    _ui_push(project)
    r = _check(project)
    assert r.returncode == 1 and "ui-fixture.json" in r.stdout, r.stdout
    assert r.stdout.count("is not committed") == 1, r.stdout


def _broken_main_with(project, fx) -> None:
    _commit(project, **{"docs/process/testing.local.json": json.dumps(
        {"areas": {"ui": ["app/ui/**"]}, "ui_fixture": fx, "no_such_key": 1})})
    _git(project, "push", "-q", "origin", "feature:main")
    _git(project, "fetch", "-q", "origin")
    _git(project, "checkout", "-q", "-b", "repair", "origin/main")


def test_broken_base_repair_keeps_base_fixture_floors(project):
    _broken_main_with(project, GEN)
    _commit(project, "fix: config", **_cfg(GEN | {"min_longest": 5}))
    _ui_push(project, manifest=_manifest(longest=12))
    r = _check(project)
    assert r.returncode == 1 and "below the floor of 48" in r.stdout and "at the base" in r.stdout, r.stdout


def test_broken_base_repair_cannot_downgrade_generator(project):
    _broken_main_with(project, GEN)
    _commit(project, "fix: config", **_cfg("none — a settings page without lists"))
    _ui_push(project)
    r = _check(project)
    assert r.returncode == 1 and "ui-fixture.json" in r.stdout, r.stdout


def test_fixture_none_with_reason_waives(project):
    _commit(project, "cfg", **_cfg("none — a settings page without lists"))
    _ui_push(project)
    r = _check(project)
    assert r.returncode == 0 and "stress fixture: none — a settings page" in r.stdout, r.stdout
    assert "no stress fixture" not in r.stdout, r.stdout


def test_ui_declared_without_fixture_is_note_once(project):
    _ui_push(project)
    _git(project, "checkout", "-q", "-b", "other", "origin/main")
    _commit(project, _usable_commit(), **{"app/ui/other.tsx": "x\n",
                                          **_pair("other", after=img(block=(3, 3, 9, (7, 7, 250, 255))))})
    _train(project, ["feature", "other"])
    r = _check(project)
    assert r.returncode == 0, r.stdout
    assert r.stdout.count("no stress fixture") == 1, r.stdout


def test_non_ui_push_has_no_fixture_note(project):
    _commit(project, **{"server/api.py": "v2\n"})
    r = _check(project)
    assert r.returncode == 0 and "no stress fixture" not in r.stdout, r.stdout


@pytest.mark.parametrize("fx, says", [
    (GEN, "stress fixture: ['python3', 'tools/gen.py']"),
    ("none — a settings page without lists", "stress fixture: none — a settings page without lists"),
    (None, "stress fixture undeclared (recommended:"),
])
def test_check_prints_stress_fixture_line(project, fx, says):
    if fx is not None:
        _commit(project, "cfg", **_cfg(fx))
    r = _check(project)
    assert says in r.stdout, r.stdout


# --- the fixture helper (CLI) --------------------------------------------------------------

def _gen(project, body: str, fx: dict | None = None) -> None:
    """A generator script and a committed config declaring it."""
    _write(project, "tools/gen.py", body)
    cfg = {"generator": [sys.executable, "tools/gen.py"], "min_longest": 48, "min_entries": 20,
           "timeout": 3} | (fx or {})
    _commit(project, "gen", **_cfg(cfg))


GOOD = "import json\nprint(json.dumps({'synthetic': True, 'entries': 25, 'longest': 60, 'empty': True}))\n"


def _fixture(project, d=".process-work/reviews/button/"):
    return subprocess.run([sys.executable, str(project / "scripts/process/ui_evidence.py"), "fixture",
                           "--dir", d], cwd=project, capture_output=True, text=True, env=_env(), timeout=60)


def test_fixture_cli_writes_manifest(project):
    _gen(project, GOOD)
    r = _fixture(project)
    assert r.returncode == 0, r.stdout + r.stderr
    data = json.loads((project / ".process-work/reviews/button/ui-fixture.json").read_text())
    assert data["synthetic"] is True and data["entries"] == 25 and data["story"] == "button"
    assert data["generator"][-1] == "tools/gen.py" and data["generated_at"]
    assert not (project / ".process-work/reviews/button/ui-fixture.json.partial").exists()


@pytest.mark.parametrize("body", [
    "import json\nprint(json.dumps({'synthetic': True, 'entries': 3, 'longest': 60, 'empty': True}))\n",
    "import time\ntime.sleep(30)\n",
])
def test_fixture_cli_failure_removes_old_manifest(project, body):
    _gen(project, body)
    old = project / ".process-work/reviews/button/ui-fixture.json"
    _write(project, ".process-work/reviews/button/ui-fixture.json", json.dumps({"synthetic": True}))
    r = _fixture(project)
    assert r.returncode == 1 and not old.exists(), r.stdout + r.stderr


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    try:  # a zombie is dead for our purpose
        return Path(f"/proc/{pid}/stat").read_text().split(")")[-1].split()[0] != "Z"
    except OSError:
        return True


GRANDCHILD = ("import subprocess, sys, time\n"
              "p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
              "open('child.pid', 'w').write(str(p.pid))\n{tail}")


def test_fixture_cli_timeout_kills_process_group(project):
    _gen(project, GRANDCHILD.format(tail="time.sleep(60)\n"), {"timeout": 1})
    r = _fixture(project)
    assert r.returncode == 1 and "timed out" in (r.stdout + r.stderr), r.stdout + r.stderr
    pid = int((project / "child.pid").read_text())
    import time
    for _ in range(50):
        if not _alive(pid):
            break
        time.sleep(0.1)
    assert not _alive(pid)


def test_fixture_cli_stdout_overflow_kills_group(project):
    _gen(project, GRANDCHILD.format(tail="sys.stdout.write('x' * 100000)\nsys.stdout.flush()\ntime.sleep(60)\n"),
         {"timeout": 20})
    import time
    t0 = time.monotonic()
    r = _fixture(project)
    assert r.returncode == 1 and time.monotonic() - t0 < 15, r.stdout + r.stderr
    assert "64 KiB" in r.stdout + r.stderr
    pid = int((project / "child.pid").read_text())
    for _ in range(50):
        if not _alive(pid):
            break
        time.sleep(0.1)
    assert not _alive(pid)


def test_fixture_cli_rejects_nonzero_exit(project):
    _gen(project, GOOD + "raise SystemExit(3)\n")
    assert _fixture(project).returncode == 1
    assert not (project / ".process-work/reviews/button/ui-fixture.json").exists()


def test_fixture_cli_rejects_two_json_objects(project):
    _gen(project, GOOD + GOOD.split("\n", 1)[1])
    assert _fixture(project).returncode == 1
    assert not (project / ".process-work/reviews/button/ui-fixture.json").exists()


def test_fixture_cli_rejects_bool_entries(project):
    _gen(project, "import json\nprint(json.dumps({'synthetic': True, 'entries': True, 'longest': 60, 'empty': True}))\n")
    assert _fixture(project).returncode == 1


@pytest.mark.parametrize("d", ["docs/x/", ".process-work/reviews/", ".process-work/reviews/../plans/x/",
                               "link/x/"])
def test_fixture_cli_rejects_dir_outside_reviews_or_symlink(project, d):
    _gen(project, GOOD)
    os.symlink(".process-work/reviews", project / "link")
    r = _fixture(project, d)
    assert r.returncode == 1, r.stdout + r.stderr
    assert not (project / d / "ui-fixture.json").exists()


@pytest.mark.parametrize("fx", [None, "none — a settings page without lists"])
def test_fixture_cli_rejects_undeclared_or_none(project, fx):
    if fx is not None:
        _commit(project, "cfg", **_cfg(fx))
    r = _fixture(project)
    assert r.returncode == 1 and not (project / ".process-work/reviews/button/ui-fixture.json").exists()


@pytest.mark.parametrize("d", ["docs/x/", ".process-work/reviews/", "link/x/"])
def test_fixture_cli_refused_dir_leaves_foreign_file(project, d):
    _gen(project, GOOD)
    (project / ".process-work/reviews").mkdir(parents=True, exist_ok=True)
    real = project / "elsewhere/x"
    real.mkdir(parents=True)
    os.symlink(str(project / "elsewhere"), project / "link")
    target = project / d / "ui-fixture.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("foreign\n")
    (target.parent / "ui-fixture.json.partial").write_text("foreign\n")
    r = _fixture(project, d)
    assert r.returncode == 1, r.stdout + r.stderr
    assert target.read_text() == "foreign\n"
    assert (target.parent / "ui-fixture.json.partial").read_text() == "foreign\n"


# --- code review round 1 ------------------------------------------------------------------

REVIEW3 = ("REVIEW work=btn tier=3 reviewer=fresh model=cross independence=bundle,non-implementing,"
           "cross-model verdict=pass round=1")


def _btn_on_main(project, tier=3):
    _tier2(project, tier=tier)
    _git(project, "push", "-q", "origin", "feature:main")
    _git(project, "fetch", "-q", "origin")


def _swapped():
    return _pair("btn", after=img(block=(8, 8, 6, (250, 0, 250, 255))))


def test_r2_carried_tier1_plan_does_not_skip_plan_on_main(project):
    _btn_on_main(project)
    other = _pair("other", after=img(block=(2, 2, 4, (0, 0, 255, 255))))
    _commit(project, _usable_commit(), **{".process-work/journal/2026-12-02.md": REVIEW3 + "\n",
                                          "app/ui/button.tsx": "swapped\n", **_swapped(), **other,
                                          ".process-work/plans/2026-12-02-other.md": PLAN.format(tier=1, body="")})
    r = _check(project)
    assert r.returncode == 1 and "2026-12-01-btn.md" in r.stdout and _usab(r), r.stdout


def test_r2_covering_na_does_not_skip_plan_on_main(project):
    _btn_on_main(project)
    _commit(project, "fix\n\nui-check: n/a — nothing visible",
            **{".process-work/journal/2026-12-02.md": REVIEW3 + "\n", "app/ui/button.tsx": "swapped\n",
               **_swapped()})
    r = _check(project)
    assert r.returncode == 1 and "2026-12-01-btn.md" in r.stdout, r.stdout


def test_r2_foreign_dir_pair_does_not_skip_plan_on_main(project):
    _btn_on_main(project)
    other = _pair("other", after=img(block=(2, 2, 4, (0, 0, 255, 255))))
    _commit(project, _usable_commit(), **{".process-work/journal/2026-12-02.md": REVIEW3 + "\n",
                                          "app/ui/button.tsx": "swapped\n", **other})
    r = _check(project)
    assert r.returncode == 1 and "2026-12-01-btn.md" in r.stdout, r.stdout


def test_r2_identical_pair_not_falsely_blocked(project):
    _btn_on_main(project, tier=2)
    same = img(block=(3, 3, 3, (0, 200, 0, 255)))
    files = _pair("btn", before=same, after=same, rest="y-375-light")
    _commit(project, **{".process-work/journal/2026-12-02.md": REVIEW3.replace("tier=3", "tier=2") + "\n",
                        "app/ui/button.tsx": "refactor\n", **files,
                        **_usable_report("btn", files, rnd=2)})
    r = _check(project)
    assert r.returncode == 0, r.stdout


def test_r2_plan_review_line_not_falsely_blocked(project):
    line = REVIEW3.replace("work=btn", "work=btn-plan")
    _commit(project, _usable_commit(), **{".process-work/journal/2026-12-02.md": line + "\n",
                                          "app/ui/button.tsx": "new\n", **_pair("button")})
    r = _check(project)
    assert r.returncode == 0, r.stdout


def test_tier1_not_usable_not_overridden_by_later_usable(project):
    _commit(project, _usable_commit("not usable"), **{"app/ui/button.tsx": "new\n", **_pair("btn"),
                                                      ".process-work/plans/2026-12-01-btn.md": PLAN.format(tier=1, body="")})
    _commit(project, _usable_commit(), **{"server/api.py": "v2\n"})
    r = _check(project)
    assert r.returncode == 1 and "not usable" in r.stdout, r.stdout


def test_two_tier1_plans_rerender_of_second_after_blocks(project):
    _commit(project, _usable_commit(), **{"app/ui/button.tsx": "new\n", **_pair("aaa"), **_pair("zzz"),
                                          ".process-work/plans/2026-12-01-aaa.md": PLAN.format(tier=1, body=""),
                                          ".process-work/plans/2026-12-01-zzz.md": PLAN.format(tier=1, body="")})
    assert _check(project).returncode == 0
    _commit(project, "re-render", **_pair("zzz", after=img(block=(4, 4, 5, (0, 90, 90, 255)))))
    r = _check(project)
    assert r.returncode == 1 and "zzz" in r.stdout, r.stdout


def test_void_before_keeps_fresh_after_judged(project):
    void = img(colour=(9, 9, 9, 255))
    good = _pair("btn")
    main = _pair("btn", before=void, after=img(block=(6, 6, 4, (10, 10, 200, 255))), rest="main-375-light")
    _commit(project, **{"docs/process/void-evidence/loading.png": void, "app/ui/button.tsx": "new\n",
                        ".process-work/plans/2026-12-01-btn.md": PLAN.format(tier=2, body=UI_BLOCK),
                        **good, **main, **_usable_report("btn", good)})
    r = _check(project)
    assert r.returncode == 1 and "main-375-light" in r.stdout, r.stdout


def test_heading_not_usable_blocks(project):
    files = _tier2(project)
    _commit(project, "lens", **_usable_report("btn", files, name="btn-lens-r1",
                                              body="### Usability: not usable — the tree duplicates the list"))
    r = _check(project)
    assert r.returncode == 1 and _usab(r), r.stdout


def test_train_passengers_sharing_a_ui_file_pass(project):
    base = "\n".join(f"line {i}" for i in range(20)) + "\n"
    _git(project, "checkout", "-q", "main")
    _commit(project, "s.css", **{"app/ui/s.css": base})
    _git(project, "push", "-q", "origin", "main")
    for name, n, colour in (("p1", 1, (255, 0, 0, 255)), ("p2", 15, (0, 0, 255, 255))):
        _git(project, "checkout", "-q", "-b", name, "origin/main")
        _commit(project, _usable_commit(), **{"app/ui/s.css": base.replace(f"line {n}\n", f"{name}\n"),
                                              **_pair(name, after=img(block=(2, 2, 3, colour)))})
    _train(project, ["p1", "p2"])
    r = _check(project)
    assert r.returncode == 0, r.stdout


def test_fixture_work_tree_generator_beats_head(project):
    _commit(project, "cfg", **_cfg({"generator": ["python3", "old.py"], "min_longest": 10}))
    _write(project, *next(iter(_cfg({"generator": ["python3", "new.py"], "min_longest": 10}).items())))
    assert ue.ui_fixture_at(project, ["HEAD"])["generator"] == ["python3", "new.py"]


def test_plan_reports_filters_extra_like_the_tree(project):
    files = _tier2(project, report=False)
    rel, body = next(iter(_usable_report("btn", files).items()))
    plan = ".process-work/plans/2026-12-01-btn.md"
    text = (project / plan).read_text()
    assert ue.plan_reports(project, plan, text, set(), "HEAD", extra=[(rel, body)])
    assert not ue.plan_reports(project, plan, text, set(), "HEAD",
                               extra=[(rel.replace(".md", ".bundle.md"), body)])
    assert not ue.plan_reports(project, plan, text, {_blob(body.encode())}, "HEAD", extra=[(rel, body)])


def test_steward_line_ok_false_on_no_pairs():
    line = "DECISION 2026-12-02 steward: usability-limited work=btn after=abcdef1 — the owner accepts it"
    assert ue.steward_line_ok(line, [], None) is False


# --- code review round 2 ------------------------------------------------------------------

def test_r2_archived_plan_edited_in_place_still_judged(project):
    _tier2(project, tier=3)
    _git(project, "mv", ".process-work/plans/2026-12-01-btn.md", ".process-work/plans/archive/2026-12-01-btn.md")
    _commit(project, "archive")
    _git(project, "push", "-q", "origin", "feature:main")
    _git(project, "fetch", "-q", "origin")
    arch = ".process-work/plans/archive/2026-12-01-btn.md"
    _commit(project, "fix\n\nui-check: n/a — nothing visible",
            **{arch: (project / arch).read_text() + "\nnote: touched\n",
               ".process-work/journal/2026-12-02.md": REVIEW3 + "\n", "app/ui/button.tsx": "swapped\n",
               **_swapped()})
    r = _check(project)
    assert r.returncode == 1 and "2026-12-01-btn.md" in r.stdout, r.stdout


def test_two_tier1_plans_not_usable_not_lost_to_other_plans_rerender(project):
    _commit(project, _usable_commit("not usable"),
            **{"app/ui/button.tsx": "new\n", **_pair("aaa"), **_pair("zzz"),
               ".process-work/plans/2026-12-01-aaa.md": PLAN.format(tier=1, body=""),
               ".process-work/plans/2026-12-01-zzz.md": PLAN.format(tier=1, body="")})
    _commit(project, _usable_commit(), **_pair("aaa", after=img(block=(4, 4, 5, (0, 90, 90, 255)))))
    r = _check(project)
    assert r.returncode == 1 and "zzz" in r.stdout and "not usable" in r.stdout, r.stdout


def test_exempt_plan_does_not_skip_not_usable(project):
    _commit(project, _usable_commit("not usable"),
            **{"app/ui/button.tsx": "new\n", **_pair("button"),
               ".process-work/plans/2026-12-02-na.md": PLAN.format(tier=2, body="ui-check: n/a — carried along")})
    r = _check(project)
    assert r.returncode == 1 and "not usable" in r.stdout, r.stdout


@pytest.mark.parametrize("lead", ["- ", "### ", "1. ", "**", "* "])
def test_commit_verdict_line_forms_parse(project, lead):
    head = f"{lead}usability:** not usable" if lead == "**" else f"{lead}usability: not usable"
    _commit(project, f"ui\n\n{head} — {REASON}", **{"app/ui/button.tsx": "new\n", **_pair("button")})
    _commit(project, _usable_commit(), **{"server/api.py": "v2\n"})
    r = _check(project)
    assert r.returncode == 1 and "not usable" in r.stdout, r.stdout


def test_fresh_pair_outside_plan_dirs_judged(project):
    files = _pair("btn")
    other = _pair("other", after=img(block=(2, 2, 4, (0, 0, 255, 255))))
    _commit(project, _usable_commit("not usable"),
            **{"app/ui/button.tsx": "new\n", ".process-work/plans/2026-12-01-btn.md": PLAN.format(tier=2, body=UI_BLOCK),
               **files, **other, **_usable_report("btn", files)})
    r = _check(project)
    assert r.returncode == 1 and "not usable" in r.stdout, r.stdout


def test_r2_real_slug_ending_in_plan_judged(project):
    _tier2(project, tier=3, slug="seating-plan")
    _git(project, "push", "-q", "origin", "feature:main")
    _git(project, "fetch", "-q", "origin")
    line = REVIEW3.replace("work=btn", "work=seating-plan")
    _commit(project, _usable_commit(), **{".process-work/journal/2026-12-02.md": line + "\n",
                                          "app/ui/button.tsx": "swapped\n",
                                          **_pair("seating-plan", after=img(block=(8, 8, 6, (250, 0, 250, 255))))})
    r = _check(project)
    assert r.returncode == 1 and "seating-plan.md" in r.stdout, r.stdout


@pytest.mark.parametrize("case", ["exact", "own-missing", "own-collision", "stale", "unknown"])
def test_foreign_pair_lines(case):
    own = _p()
    foreign = _p("other-375-light", "c" * 40, ".process-work/reviews/other")
    ident = {"stale": "deadbee", "unknown": "deadbee"}.get(case, foreign.after_blob[:7])
    rest = "unknown" if case == "unknown" else foreign.rest
    other_lines = f"SCREEN {rest} @{ident}: the whole other screen\nDELTA {rest} @{ident}: none"
    if case == "own-collision":
        foreign = _p(d=foreign.dir)
        other_lines = ""
    mine = "" if case == "own-missing" else f"{_S}\n{_D}"
    report = f"{_ux()}\n{mine}\n{other_lines}\nUsability: usable — both screens read clearly"
    got = ue.usability_problems(report, [own], elsewhere=[foreign])
    named = ue.foreign_named(report, [own], [foreign])
    if case in {"exact", "own-missing"}:
        assert named == {foreign.dir}
        assert bool(got) == (case == "own-missing")
        if got:
            assert all("missing or repeated" in problem for problem in got)
    elif case == "own-collision":
        assert got == [] and named == set()
    else:
        assert len(got) == 2 and not named
        assert all(("re-rendered" if case == "stale" else "no judged pair") in problem for problem in got)


def test_foreign_listing_failure_refuses(project, monkeypatch):
    first = ".process-work/plans/2026-12-01-alpha.md"
    second = ".process-work/plans/2026-12-02-beta.md"
    theirs = _pair("beta", rest="beta-375-light")
    ours = _pair("alpha", rest="alpha-375-light", after=img(block=(1, 1, 6, (0, 0, 255, 255))))
    _commit(project, **{first: "issue: #1\n", second: "issue: #2\n", **theirs, **ours})
    entries = ue.tree_entries(project, "HEAD")
    dirs = [f"{ue.EVIDENCE_DIR}/alpha"]
    args = (project, "HEAD", dirs, set(), set(), entries)
    own = ue.judged_pairs(*args)
    block = _block({**ours, **theirs})
    elsewhere = ue.foreign_pairs(*args, own_rel=first)
    assert elsewhere and ue.usability_problems(block, own, elsewhere=elsewhere) == []
    original = ue.tree_entries

    def missing_plans(root, tree, prefix=ue.EVIDENCE_DIR):
        if prefix == ".process-work/plans":
            raise ue.GitFailed("fixture plan listing failure")
        return original(root, tree, prefix)

    monkeypatch.setattr(ue, "tree_entries", missing_plans)
    elsewhere = ue.foreign_pairs(*args, own_rel=first)
    assert elsewhere == []
    assert any("no judged pair" in problem for problem in ue.usability_problems(block, own, elsewhere=elsewhere))


def test_foreign_pairs_keeps_selected_inherited_archive(project):
    own = ".process-work/plans/archive/2026-10-01-old.md"
    other = ".process-work/plans/2026-12-02-beta.md"
    _commit(project, **{other: "issue: #8\n", **_pair("beta", rest="beta-375-light")})
    assert own not in ue.regular_plans(project, "HEAD")
    args = (project, "HEAD", [f"{ue.EVIDENCE_DIR}/old"], set(), set(), ue.tree_entries(project, "HEAD"))
    pairs = ue.foreign_pairs(*args, own_rel=own)
    assert [(p.dir, p.rest) for p in pairs] == [(f"{ue.EVIDENCE_DIR}/beta", "beta-375-light")]


def test_foreign_only_report_superseded(project):
    own = _pair("alpha", rest="alpha-375-light")
    other = _pair("beta", rest="beta-375-light", after=img(block=(1, 1, 6, (0, 0, 255, 255))))
    rel = ".process-work/plans/2026-12-01-alpha.md"
    _commit(project, **{rel: "issue: #1\n", **own, **other, **_usable_report("alpha", other)})
    fork = _git(project, "merge-base", "main", "HEAD").strip()
    dirs = [f"{ue.EVIDENCE_DIR}/alpha"]
    pairs = ue.judged_pairs(project, "HEAD", dirs, set(), set())
    elsewhere = ue.judged_pairs(project, "HEAD", [f"{ue.EVIDENCE_DIR}/beta"], set(), set())
    texts, problems = ue.decisive(project, rel, fork, "HEAD", pairs=pairs, elsewhere=elsewhere)
    assert not texts and any("no report of round 1" in p for p in problems)


LIVE_PLAN = ".process-work/plans/2026-12-01-btn.md"
LIVE_WORDS = "passt so, abgenommen"


def _enable_live(project, areas=None):
    _git(project, "checkout", "-q", "main")
    cfg = {"ui_live_acceptance": True, "areas": {"ui": ["app/ui/**"]} if areas is None else areas}
    _commit(project, "docs: opt in to live acceptance", **{ue.CONFIG: json.dumps(cfg)})
    _git(project, "update-ref", "refs/remotes/origin/main", "HEAD")
    _git(project, "checkout", "-q", "-B", "feature", "main")


def _live_accept(project, *, rel=LIVE_PLAN, files=None, head=None, ids=None,
                 words=f'"{LIVE_WORDS}"', wrapper="{}", changes=None, day="2026-12-04"):
    head = head or _git(project, "rev-parse", "HEAD").strip()
    ids = ids if ids is not None else [_git(project, "rev-parse", f"HEAD:{p}")[:7]
                                       for p in (files or _pair("btn")) if "/after-" in p]
    line = f"- LIVE-ACCEPT {day} owner head={head} shots={','.join('@' + i for i in ids)}: {words}"
    path = project / rel
    raw = path.read_text() if path.exists() else ""
    _commit(project, "docs: record acceptance", **{rel: raw + "\n## Decisions\n\n" + wrapper.format(line) + "\n",
                                                  **(changes or {})})
    return _git(project, "rev-parse", "HEAD").strip(), line


def _stage_live_gitlink(project, path, ref):
    (project / path).mkdir(parents=True, exist_ok=True)
    sha = _git(project, "rev-parse", ref).strip()
    _git(project, "update-index", "--add", "--cacheinfo", f"160000,{sha},{path}")


@pytest.mark.parametrize(("change", "path", "glob"), [
    ("config-ignore", "app/ui/module", "app/ui/**"),
    ("modules-ignore", "linked-ui", "linked-ui/**"),
    ("extension", "app/ui/module", "app/ui/**/*.tsx"),
    ("add", "vendor/module", "app/ui/**"),
    ("delete", "vendor/module", "app/ui/**"),
    ("type", "vendor/module", "app/ui/**"),
    ("symlink", "app/ui/components", "app/ui/**/*.tsx"),
])
def test_live_acceptance_sees_changed_tree_reference(project, change, path, glob):
    _enable_live(project, areas={"ui": [glob]})
    if change == "config-ignore":
        _git(project, "config", "diff.ignoreSubmodules", "all")
    if change == "modules-ignore":
        _commit(project, "docs: configure the linked UI", **{
            ".gitmodules": f'[submodule "ui"]\n\tpath = {path}\n\turl = ../ui\n\tignore = all\n',
        })
    link = project / path
    if change == "symlink":
        link.symlink_to("../../shared/v1", target_is_directory=True)
        _commit(project, "feat: link the components")
    elif change != "add":
        _stage_live_gitlink(project, path, "main^")
        _git(project, "commit", "-qm", "feat: track module")
    _tier2(project, report=False)
    record, _ = _live_accept(project, day=date.today().isoformat())
    _git(project, "config", "core.abbrev", "4")
    _commit(project, "fix: add backend helper", **{"server/helper.py": "helper"})
    _git(project, "rm", "-q", "--", "server/api.py")
    _git(project, "commit", "-qm", "fix: remove old backend implementation")
    for tip in (record, "HEAD"):
        found = ue.live_acceptance(project, LIVE_PLAN, tip, base="origin/main")
        assert found.counts, found
    if change == "symlink":
        link.unlink()
        link.symlink_to("../../shared/v2", target_is_directory=True)
        _git(project, "add", "--", path)
    elif change in {"delete", "type"}:
        _git(project, "update-index", "--force-remove", "--", path)
        link.rmdir()
        if change == "type":
            _write(project, path, "ordinary file")
            _git(project, "add", "--", path)
    else:
        _stage_live_gitlink(project, path, "main")
    _git(project, "commit", "-qm", "fix: change one tree reference")
    assert _git(project, "diff", "--name-only", "--ignore-submodules=none",
                "HEAD^", "HEAD").splitlines() == [path]
    found = ue.live_acceptance(project, LIVE_PLAN, "HEAD", base="origin/main")
    assert not found.counts and "stale" in found.reasons[0] and path in found.reasons[0], found


@pytest.mark.parametrize("mixed", [False, True])
def test_live_acceptance_record_commit_cannot_hide_a_gitlink(project, mixed):
    _enable_live(project)
    _tier2(project, report=False)
    _git(project, "config", "diff.ignoreSubmodules", "all")
    if mixed:
        _stage_live_gitlink(project, "vendor/module", "main")
    record, _ = _live_accept(project, day=date.today().isoformat())
    found = ue.live_acceptance(project, LIVE_PLAN, record, base="origin/main")
    assert found.counts == (not mixed), found
    if mixed:
        assert "own commit" in found.reasons[0]


@pytest.mark.parametrize("comparison", ["record", "reviewed"])
@pytest.mark.parametrize("fault", ["unreadable", "missing-nul", "truncated-row", "empty-path", "short-id"])
def test_live_acceptance_exact_diff_fails_closed(project, monkeypatch, comparison, fault):
    _enable_live(project)
    _tier2(project, report=False)
    head = _git(project, "rev-parse", "HEAD").strip()
    record, _ = _live_accept(project, day=date.today().isoformat())
    _commit(project, "fix: backend only", **{"server/api.py": "updated"})
    reviewed = _git(project, "rev-parse", "HEAD").strip()

    def read():
        return ue.live_acceptance(project, LIVE_PLAN, reviewed, base="origin/main")

    assert read().counts
    pair = (head, record if comparison == "record" else reviewed)
    original_git = ue._git
    calls = []

    def faulty_diff(root, *args, **kwargs):
        if (args[0] != "diff" or not {"--name-only", "--raw"}.intersection(args)
                or not all(sha in args for sha in pair)):
            return original_git(root, *args, **kwargs)
        calls.append(args)
        if fault == "unreadable":
            return None
        out = original_git(root, *args, **kwargs)
        assert out and out.endswith(b"\0")
        if fault in {"truncated-row", "empty-path"}:
            header = out.split(b"\0", 1)[0]
            return header + (b"\0" if fault == "truncated-row" else b"\0\0")
        if fault == "short-id" and "--raw" in args:
            header, rest = out.split(b"\0", 1)
            fields = header.split(b" ")
            fields[2] = fields[2][:4]
            return b" ".join(fields) + b"\0" + rest
        return out[:-1]

    monkeypatch.setattr(ue, "_git", faulty_diff)
    found = read()
    assert len(calls) == 1, calls
    assert not found.counts and "the record cannot be read" in found.reasons[0], found


def test_live_acceptance_moved_fork_spec_kit_plan_without_ui_declaration(project):
    _enable_live(project, areas={})
    plan = "specs/btn/plan.md"
    files = _pair("btn")
    _commit(project, **{plan: PLAN.format(tier=2, body=UI_BLOCK), "app/ui/button.tsx": "new\n", **files})
    record, _ = _live_accept(project, rel=plan, files=files, day=date.today().isoformat())
    fixed = ue.live_acceptance(project, plan, record, base="origin/main")
    assert fixed.counts, fixed

    _git(project, "checkout", "-q", "main")
    _commit(project, "docs: advance integration", **{"docs/notes.md": "new notes\n"})
    _git(project, "update-ref", "refs/remotes/origin/main", "HEAD")
    _git(project, "checkout", "-q", "feature")
    _git(project, "merge", "--no-ff", "-qm", "merge: catch up with integration", "origin/main")
    moved = ue.live_acceptance(project, plan, "HEAD", base="origin/main")
    assert moved.counts and moved.commit == record, moved

    _commit(project, "docs: edit the recorded plan", **{plan: (project / plan).read_text() + "\nNew work.\n"})
    edited = ue.live_acceptance(project, plan, "HEAD", base="origin/main")
    assert not edited.counts and f"stale because `{plan}`" in edited.reasons[0], edited


@pytest.mark.parametrize(("scenario", "reason"), [
    ("policy-bytes", "policy changed between fork points"),
    ("original-opt-out", "ui_live_acceptance was not on at the original fork point"),
    ("ui", "stale because `app/ui/button.tsx`"),
    ("after", "judged after blob"),
    ("after-symlink", "after-x-375-light.png"),
    ("unchanged-after-symlink", "after image reference at `.process-work/reviews/btn/after-linked.png`"),
    ("ui-symlink", "UI reference at `app/ui/components`"),
    ("ui-gitlink", "UI reference at `linked-ui`"),
    ("ui-link-with-doc-suffix", "UI reference at `linked-ui/components.md`"),
    ("undeclared-reviewed-end", "stale because `server/api.py`"),
    ("original-veto", "has a usability veto"),
    ("integration-veto", "has a usability veto"),
])
def test_live_acceptance_refuses_unsafe_moved_fork(project, scenario, reason):
    day = date.today().isoformat()
    _enable_live(project, areas={"ui": ["app/ui/**/*.tsx", "linked-ui/**"]})
    policy = (project / ue.CONFIG).read_text()
    if scenario == "original-opt-out":
        _git(project, "checkout", "-q", "main")
        _commit(project, "docs: opt out at the original fork", **{ue.CONFIG: policy.replace("true", "false")})
        _git(project, "checkout", "-q", "-B", "feature", "main")
    links = {
        "unchanged-after-symlink": (".process-work/reviews/btn/after-linked.png", "another-shot.png"),
        "ui-symlink": ("app/ui/components", "../../shared/v1"),
        "ui-link-with-doc-suffix": ("linked-ui/components.md", "../shared/v1"),
    }
    if scenario in links:
        rel, target = links[scenario]
        link = project / rel
        link.parent.mkdir(parents=True, exist_ok=True)
        link.symlink_to(target, target_is_directory=scenario != "unchanged-after-symlink")
        _commit(project, "feat: add a tracked reference")
    if scenario == "ui-gitlink":
        _stage_live_gitlink(project, "linked-ui", "main")
        _git(project, "commit", "-qm", "feat: track module")
    veto = ".process-work/reviews/btn-r1.md"
    veto_body = "work: btn\nround: 1\n\nUsability: not usable — confirmed defect\n"
    if scenario == "original-veto":
        _commit(project, "docs: record a usability veto", **{veto: veto_body})
        _git(project, "rm", "-q", "--", veto)
    files = _tier2(project, report=False)
    _live_accept(project, day=day)
    if scenario == "undeclared-reviewed-end":
        _commit(project, "docs: remove the reviewed UI declaration", **{
            ue.CONFIG: '{"ui_live_acceptance": true}',
        })
    if scenario != "original-opt-out":
        fixed = ue.live_acceptance(project, LIVE_PLAN, "HEAD", base="main")
        assert fixed.counts, fixed

    _git(project, "checkout", "-q", "main")
    updates = {"server/api.py": "integration fix"}
    if scenario == "policy-bytes":
        updates[ue.CONFIG] = policy + "\n"
    if scenario == "original-opt-out":
        updates[ue.CONFIG] = policy
    if scenario == "integration-veto":
        _commit(project, "docs: record a usability veto", **{veto: veto_body})
        _git(project, "rm", "-q", "--", veto)
    _commit(project, "fix: advance main", **updates)
    _git(project, "update-ref", "refs/remotes/origin/main", "HEAD")
    _git(project, "checkout", "-q", "feature")
    _git(project, "merge", "--no-ff", "-qm", "merge: catch up with integration", "origin/main")
    if scenario == "ui":
        _commit(project, "feat: change UI", **{"app/ui/button.tsx": "unseen UI"})
    after_path = next(p for p in files if "/after-" in p)
    if scenario == "after":
        _commit(project, "docs: replace after image", **{after_path: img(colour=(0, 0, 255, 255))})
    if scenario == "after-symlink":
        (project / after_path).unlink()
        (project / after_path).symlink_to("another-shot.png")
        _commit(project, "docs: replace after image with a link")
    found = ue.live_acceptance(project, LIVE_PLAN, "HEAD", base="origin/main")
    assert not found.counts and reason in found.reasons[0], found


def test_live_acceptance_key_must_be_boolean():
    import testing_config

    for value in (1, "true", None, {}):
        with pytest.raises(testing_config.ConfigError, match="ui_live_acceptance must be true or false"):
            testing_config.parse({"ui_live_acceptance": value})
    assert testing_config.parse({"ui_live_acceptance": True})["ui_live_acceptance"] is True


@pytest.mark.parametrize("words", [LIVE_WORDS, 'owner said "ready"'])
def test_live_acceptance_line_round_trip(words):
    line = ue.live_acceptance_line("2026-12-04", "a" * 40, ["1234567", "b" * 64], words)
    fields = ue.LIVE_ACCEPT.fullmatch(line).groupdict()
    assert fields["head"] == "a" * 40
    assert fields["date"] == "2026-12-04"
    assert fields["shots"] == "@1234567,@" + "b" * 64
    assert next(fields[k] for k in ("w1", "w2", "w3") if fields[k]) == words
    with pytest.raises(ValueError):
        ue.live_acceptance_line("2026-02-31", "a" * 40, ["1234567"], words)


def test_live_acceptance_survives_archive_move(project):
    _enable_live(project)
    _tier2(project, report=False)
    commit, line = _live_accept(project)
    archive = LIVE_PLAN.replace("/plans/", "/plans/archive/")
    _git(project, "mv", LIVE_PLAN, archive)
    _git(project, "commit", "-qm", "docs: archive plan")
    found = ue.live_acceptance(project, archive, "HEAD", base="origin/main")
    assert found.counts and found.commit == commit and found.line == line, found


@pytest.mark.parametrize("local_ui", [False, True])
def test_live_acceptance_ui_fallback_uses_committed_policy(project, local_ui):
    _enable_live(project, areas={})
    _tier2(project, report=False)
    _live_accept(project)
    _commit(project, "feat: change undeclared UI", **{"app/ui/button.tsx": "revised"})
    if local_ui:
        _write(project, ue.CONFIG, json.dumps({"areas": {"ui": []}}))
    found = ue.live_acceptance(project, LIVE_PLAN, "HEAD", base="origin/main")
    assert not found.counts and "stale" in " ".join(found.reasons), found


def _record_live_pass(project, *, work="btn", body="AC-1: reviewed\n"):
    base = _git(project, "merge-base", "origin/main", "HEAD").strip()
    head = _git(project, "rev-parse", "HEAD").strip()
    report = f".process-work/reviews/{work}-r1.md"
    journal = ".process-work/journal/2026-12-04.md"
    old = (project / journal).read_text() if (project / journal).exists() else ""
    _commit(project, "docs: attest live review", **{
        report: f"work: {work}\nround: 1\n\n{body}",
        journal: old + f"REVIEW work={work} tier=2 reviewer=codex model=gpt-5.3-codex "
        f"independence=bundle,non-implementing,cross-model verdict=pass round=1 base={base} head={head}\n"})
    return report


@pytest.mark.parametrize("change", ["valid", "after", "report", "record-after-pass",
                                    "gitlink-unchanged", "gitlink-changed", "integration-backend"])
def test_d8_live_acceptance_bound_to_review(project, change):
    _enable_live(project)
    day = date.today().isoformat()
    if change.startswith("gitlink-"):
        _git(project, "config", "diff.ignoreSubmodules", "all")
        _stage_live_gitlink(project, "app/ui/module", "main^")
        _git(project, "commit", "-qm", "feat: track module")
    files = _tier2(project, report=False)
    if change != "record-after-pass":
        _live_accept(project, day=day)
    if change == "gitlink-changed":
        _stage_live_gitlink(project, "app/ui/module", "main")
        _git(project, "commit", "-qm", "fix: update module")
    if change == "integration-backend":
        _git(project, "checkout", "-q", "main")
        _commit(project, "fix: advance integration", **{"server/api.py": "backend fix\n"})
        _git(project, "update-ref", "refs/remotes/origin/main", "HEAD")
        _git(project, "checkout", "-q", "feature")
        _git(project, "merge", "--no-ff", "-qm", "merge: catch up with integration", "origin/main")
    report = _record_live_pass(project)
    if change == "after":
        _commit(project, "docs: replace image", **{p: img(block=(3, 3, 8, (0, 0, 255, 255)))
                                                  for p in files if "/after-" in p})
    elif change == "report":
        _commit(project, "docs: replace report", **{report: "work: btn\nround: 2\n"})
    elif change == "record-after-pass":
        _live_accept(project, day=day)
        _commit(project, "docs: newer report without pass", **{report: "work: btn\nround: 2\n"})
    result = _review_gate(project, merge=True)
    findings = [line for line in result.stdout.splitlines() if "D8" in line and "usability verdict" in line]
    assert bool(findings) == (change not in {"valid", "gitlink-unchanged", "integration-backend"}), result.stdout
    if change == "integration-backend":
        assert ue.NO_FIXTURE_NOTE in result.stdout, result.stdout
    if findings:
        assert "LIVE-ACCEPT" in "\n".join(findings), result.stdout
    if change == "gitlink-changed":
        assert "stale" in "\n".join(findings) and "app/ui/module" in "\n".join(findings), result.stdout


def _renamed_live_plan(project, old_key=None):
    _enable_live(project)
    files = _tier2(project, _pair("gadget"), report=False)
    old_text = (project / LIVE_PLAN).read_text().rstrip()
    bad = ".process-work/reviews/btn-r1.md"
    _commit(project, "docs: record initial issue and veto", **{
        LIVE_PLAN: old_text + "\n\nissue: #7\n",
        **({bad: f"work: {old_key}\nround: 1\nUsability: not usable — confirmed defect\n"} if old_key else {}),
    })
    current = LIVE_PLAN.replace("btn", "gadget")
    _git(project, "mv", LIVE_PLAN, current)
    _commit(project, "docs: rename plan and change issue", **{current: old_text + "\n\nissue: #9\n"})
    _live_accept(project, rel=current, files=files)
    _record_live_pass(project, work="gadget")
    return current, bad


@pytest.mark.parametrize("old_key", ["btn", "#7"])
@pytest.mark.parametrize("archive", [False, True])
def test_d8_live_veto_follows_renamed_plan(project, old_key, archive):
    current, bad = _renamed_live_plan(project, old_key)
    if archive:
        archived = current.replace("/plans/", "/plans/archive/")
        _git(project, "mv", current, archived)
        _git(project, "commit", "-qm", "docs: archive finished plan")
        current = archived
    result = _review_gate(project, merge=True)
    assert result.returncode != 0 and any(
        "D8" in line and current in line and f"`{bad}` has a usability veto" in line
        for line in result.stdout.splitlines()
    ), result.stdout


def test_decisive_follows_renamed_plan_with_symbolic_tip(project):
    current, bad = _renamed_live_plan(project, "btn")
    base = "origin/main"
    live = ue.live_acceptance(project, current, "HEAD", base=base)
    assert live.counts, live
    pairs = ue.judged_pairs(project, "HEAD", [f"{ue.EVIDENCE_DIR}/gadget"], set(), set())
    _, problems = ue.decisive(project, current, base, "HEAD", pairs=pairs, live=live)
    assert any(f"`{bad}` has a usability veto" in problem for problem in problems), problems


def test_d8_pushed_tip_veto_uses_archived_plan_history(project):
    current, bad = _renamed_live_plan(project)
    archived = current.replace("/plans/", "/plans/archive/")
    _git(project, "mv", current, archived)
    _git(project, "commit", "-qm", "docs: archive finished plan")
    _git(project, "checkout", "-qb", "staging", "main")
    _git(project, "merge", "--no-ff", "-qm", "train: merge feature", "feature")
    assert ue.d8_findings(project, "main")[0] == []
    _commit(project, "docs: record usability veto under the old slug", **{
        bad: "work: btn\nround: 1\nUsability: not usable — confirmed defect\n",
    })
    _git(project, "rm", "-q", bad)
    _git(project, "commit", "-qm", "docs: remove veto report")
    findings, _ = ue.d8_findings(project, "main")
    assert any(f"`{bad}` has a usability veto" in problem for problem in findings), findings


def test_live_history_git_revision_arguments_follow_end_of_options(project, monkeypatch):
    _renamed_live_plan(project)
    _git(project, "checkout", "-qb", "staging", "main")
    _git(project, "merge", "--no-ff", "-qm", "train: merge feature", "feature")
    _commit(project, "docs: update after train", **{"docs/train.txt": "complete"})
    read_git = ue._git
    revision_calls = []

    def trace_git(root, *args, **kwargs):
        if args[0] in {"rev-list", "merge-base"}:
            revision_calls.append(args)
        return read_git(root, *args, **kwargs)

    monkeypatch.setattr(ue, "_git", trace_git)
    assert ue.d8_findings(project, "main")[0] == []
    assert any(args[0] == "merge-base" for args in revision_calls)
    assert any("--reverse" in args for args in revision_calls)
    assert all("--end-of-options" in args for args in revision_calls), revision_calls


@pytest.mark.parametrize("body", [
    "```markdown\nUsability: not usable — confirmed defect\n```",
    "- [ ] Usability: not usable — confirmed defect",
    "- > [X] **Usability:** not usable — confirmed defect",
    "- [x] > **Usability:** not usable — confirmed defect",
    "- > Usability: not usable — confirmed defect",
])
def test_d8_live_acceptance_reports_wrapped_veto(project, body):
    _enable_live(project)
    _tier2(project, report=False)
    _live_accept(project)
    report = _record_live_pass(project, body=body)
    findings, _ = ue.d8_findings(project, "origin/main")
    assert any(f"`{report}` has a usability veto" in problem for problem in findings), findings


@pytest.mark.parametrize(("issue", "work"), [("acme/shop#42", "42"), ("42", "acme/shop#42")])
def test_d8_live_veto_matches_review_work_key(project, issue, work):
    _enable_live(project)
    files = _tier2(project, report=False, **{
        LIVE_PLAN: PLAN.format(tier=2, body=UI_BLOCK).replace("#1", issue)})
    bad = ".process-work/reviews/btn-veto.md"
    _commit(project, "docs: veto usability", **{
        bad: f"work: {work}\nround: 1\nUsability: not usable — confirmed defect\n"})
    _live_accept(project)
    _commit(project, "docs: review under alternate issue form", **{
        ".process-work/reviews/btn-r2.md": f"work: {work}\nround: 2\n\n" + _block(files)})
    _record_live_pass(project)
    findings, _ = ue.d8_findings(project, "origin/main")
    assert any(f"`{bad}` has a usability veto" in problem for problem in findings), findings


@pytest.mark.parametrize("order", [("first", "feature"), ("feature", "first")])
@pytest.mark.parametrize("issue", ["#7", "acme/shop#7"])
def test_d8_train_live_veto_ignores_sibling_passenger(project, order, issue):
    _enable_live(project)
    _git(project, "checkout", "-qb", "first")
    files = _pair("7-a", after=img(block=(2, 2, 7, (0, 0, 255, 255))))
    plan = PLAN.format(tier=2, body=UI_BLOCK).replace("#1", issue)
    _commit(project, "feat: first UI", **{
        "app/ui/first.tsx": "first", LIVE_PLAN.replace("btn", "7-a"): plan, **files})
    _commit(project, "docs: veto first passenger", **{
        ".process-work/reviews/7-a-r1.md": "work: #7\nround: 1\nUsability: not usable — confirmed defect\n"})
    _commit(project, "docs: approve first passenger", **_usable_report("7-a", files, rnd=2))
    _git(project, "checkout", "-q", "feature")
    second = _pair("7-b")
    rel = LIVE_PLAN.replace("btn", "7-b")
    _commit(project, "feat: second UI", **{"app/ui/second.tsx": "second", rel: plan, **second})
    _live_accept(project, rel=rel, files=second)
    _record_live_pass(project, work="7-b")
    _git(project, "checkout", "-qb", "staging", "main")
    for branch in order:
        _git(project, "merge", "--no-ff", "-qm", f"train: merge {branch}", branch)
    findings, _ = ue.d8_findings(project, "main")
    assert findings == []


def test_d8_train_live_acceptance_requires_integration_opt_in(project):
    _enable_live(project)
    _tier2(project, report=False)
    _live_accept(project)
    _record_live_pass(project)
    _git(project, "checkout", "-q", "main")
    _commit(project, "docs: turn off live acceptance", **{
        ue.CONFIG: json.dumps({"ui_live_acceptance": False, "areas": {"ui": ["app/ui/**"]}}),
    })
    _git(project, "checkout", "-qb", "staging")
    _git(project, "merge", "--no-ff", "-qm", "train: merge feature", "feature")
    findings, _ = ue.d8_findings(project, "main")
    assert any("ui_live_acceptance is off on the integration side" in problem for problem in findings), findings


@pytest.mark.parametrize("replace", [False, True])
def test_d8_train_live_acceptance_checks_own_leg_then_pushed_tip(project, replace):
    _enable_live(project)
    _git(project, "branch", "second")
    first = _pair("first", after=img(block=(2, 2, 7, (0, 0, 255, 255))))
    _tier2(project, first, slug="first")
    _git(project, "checkout", "-q", "second")
    files = _pair("btn")
    _commit(project, "feat: second UI", **{
        "app/ui/second.tsx": "second", LIVE_PLAN: PLAN.format(tier=2, body=UI_BLOCK).replace("#1", "#2"),
        **files})
    _live_accept(project, files=files)
    _record_live_pass(project)
    _git(project, "checkout", "-qb", "staging", "main")
    _git(project, "merge", "--no-ff", "-qm", "train: merge feature", "feature")
    _git(project, "merge", "--no-ff", "-qm", "train: merge second", "second")
    if replace:
        _commit(project, "docs: replace pushed image", **{p: img(block=(4, 4, 8, (0, 0, 255, 255)))
                                                         for p in files if "/after-" in p})
    result = _review_gate(project, merge=True)
    findings = [line for line in result.stdout.splitlines() if "D8" in line and "btn" in line and "usability" in line]
    assert bool(findings) == replace, result.stdout
    if replace:
        assert "pushed tip" in "\n".join(findings)


def _today_cli(project, *args):
    return subprocess.run([sys.executable, str(project / "scripts/process/ui_evidence.py"), "today", *args],
                          cwd=project, capture_output=True, text=True, env=_env())


def test_today_line_lists_acceptance_from_history(project):
    _enable_live(project)
    _tier2(project, report=False)
    _git(project, "checkout", "-qb", "side")
    _live_accept(project)
    _git(project, "revert", "--no-edit", "HEAD")
    _git(project, "checkout", "-q", "feature")
    _git(project, "merge", "--no-ff", "-qm", "merge transient acceptance", "side")
    _git(project, "branch", "-D", "side")
    assert _today_cli(project).stdout.count("live acceptance:") == 1


def test_today_line_lists_each_acceptance_once(project):
    _enable_live(project)
    _tier2(project, report=False)
    _live_accept(project)
    first = _today_cli(project)
    assert first.stdout.count("live acceptance:") == 1
    assert _today_cli(project).stdout == first.stdout
    assert ue.Cache(project).save()
    acks = [subprocess.Popen([sys.executable, str(project / "scripts/process/ui_evidence.py"), "today", "--mark"],
                             cwd=project, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=_env())
            for _ in range(2)]
    for ack in acks:
        assert ack.communicate(timeout=10) == (b"", b"")
        assert ack.returncode == 0
    assert _today_cli(project).stdout == ""
    assert len(ue.Cache(project).data["told_accept"]) == 1


def test_today_line_without_key_is_unchanged(project, monkeypatch, capsys):
    _tier2(project, report=False)
    _live_accept(project)
    def unexpected_scan(*args):
        pytest.fail("the history reader ran without the integration opt-in")

    monkeypatch.setattr(ue, "live_accepts", unexpected_scan)
    assert ue.main(["--root", str(project), "today"]) == 0
    output = capsys.readouterr().out
    assert output.startswith("1 screens changed") and "live acceptance:" not in output
    assert output.rstrip().endswith(": http://127.0.0.1:8765/")


@pytest.mark.parametrize("url", [None, "http://tower/"])
def test_today_live_only_prints_explicit_url(project, url):
    _enable_live(project)
    _tier2(project, report=False)
    result = _today_cli(project, *(["--url", url] if url else []))
    suffix = f": {url}" if url else ""
    assert result.returncode == 0, result.stderr
    assert result.stdout == f"1 screens changed (0 merged, 1 in progress){suffix}\n"


@pytest.mark.parametrize("lead", [
    "", "- ", "12. ", "### ", "  + ", "1) **", "### - __",
    "- <!-- c --> ", "1. <!-- c --> ", "### <!-- c --> ", "**<!-- c -->",
])
@pytest.mark.parametrize("suffix", ["Usability: usable — reason here", "USABILITY:** limited - reason here",
                                    "Usability__: NOT USABLE : reason here",
                                    "Usability<!-- c -->: not usable — reason here"])
def test_live_veto_scan_covers_normal_verdict_reader(lead, suffix):
    line = lead + suffix
    verdict = ue.report_verdict(line)
    assert verdict is not None, line
    assert [found for _, found, _ in ue._verdict_lines(line)] == [verdict]
    assert [found for _, found, _ in ue._verdict_lines("> > " + line)] == [verdict]


@pytest.mark.parametrize("failure", ["pending", "ack"])
def test_today_live_cache_save_failure_retries_without_losing_ids(project, monkeypatch, capsys, failure):
    _enable_live(project)
    _tier2(project, report=False)
    _live_accept(project)
    save = ue.Cache.save
    ref = "origin/main"
    if failure == "ack":
        assert ue._live_today(project, ref, "http://t/", mark=False) == 0
        capsys.readouterr()

    def fail_today(self, **kwargs):
        return False if "today" in kwargs else save(self, **kwargs)

    monkeypatch.setattr(ue.Cache, "save", fail_today)
    args = ["--root", str(project), "today"]
    assert ue.main(args + (["--mark"] if failure == "ack" else [])) == 1
    failed = capsys.readouterr()
    assert not failed.out and "digest" in failed.err
    assert not ue.Cache(project).data["told_accept"]
    monkeypatch.setattr(ue.Cache, "save", save)
    capsys.readouterr()
    assert ue._live_today(project, ref, "http://t/", mark=False) == 0
    assert capsys.readouterr().out.count("live acceptance:") == 1


def test_today_live_archive_and_cherry_pick_deduplicate(project):
    _enable_live(project)
    _tier2(project, report=False)
    _git(project, "branch", "rebased")
    commit, _ = _live_accept(project)
    archive = LIVE_PLAN.replace("/plans/", "/plans/archive/")
    _git(project, "mv", LIVE_PLAN, archive)
    _git(project, "commit", "-qm", "docs: archive plan")
    _git(project, "checkout", "-q", "rebased")
    _commit(project, "fix: backend", **{"server/api.py": "new"})
    _git(project, "cherry-pick", commit)
    rows = ue.live_accepts(project, ["origin/main"])
    assert len(rows) == 1 and rows[0]["work"] == "2026-12-01-btn", rows


def test_today_live_ack_only_marks_the_printed_batch(project):
    _enable_live(project)
    _tier2(project, report=False)
    _live_accept(project)
    first = _today_cli(project).stdout
    assert first.count("live acceptance:") == 1
    _live_accept(project, words='"approved another render"')
    assert _today_cli(project).stdout == first
    assert _today_cli(project, "--mark").returncode == 0
    cache = ue.Cache(project)
    assert len(cache.data["told_accept"]) == 1
    assert len(ue.live_accepts(project, ["origin/main"])) == 2


def test_d8_merge_cannot_rebind_the_original_clearing_pass(project):
    _enable_live(project)
    _tier2(project, report=False)
    _live_accept(project)
    _git(project, "branch", "merge-result")
    report = _record_live_pass(project)
    _git(project, "checkout", "-q", "merge-result")
    _commit(project, "fix: backend on parallel branch", **{"server/api.py": "parallel fix"})
    _git(project, "merge", "--no-ff", "--no-commit", "feature")
    _commit(project, "merge: replace report while preserving the old pass", **{
        report: "work: btn\nround: 1\n\nAC-1: replaced review\n"})
    result = _review_gate(project, merge=True)
    assert any("D8" in line and "reports changed since the clearing REVIEW pass" in line
               for line in result.stdout.splitlines()), result.stdout


def test_d8_live_acceptance_finds_all_passes_in_one_commit(project):
    _enable_live(project)
    _git(project, "checkout", "-q", "main")
    _commit(project, "docs: require an own-family pass", **{
        "docs/process/model-policy.local.json": '{"review_evidence": {"own_family_from_tier": 3}}'})
    _git(project, "update-ref", "refs/remotes/origin/main", "HEAD")
    _git(project, "checkout", "-q", "-B", "feature", "main")
    _tier2(project, tier=3, report=False)
    head, _ = _live_accept(project)
    base = _git(project, "rev-parse", "main").strip()
    _commit(project, "docs: record both review passes", **{
        ".process-work/reviews/btn-r1.md": "work: btn\nround: 1\n\nAC-1: reviewed\n",
        ".process-work/journal/2026-12-04.md": (
            "REVIEW work=btn tier=2 reviewer=codex model=gpt-5.3-codex "
            f"independence=bundle,non-implementing,cross-model verdict=pass round=1 base={base} head={head}\n"
            "REVIEW work=btn tier=3 reviewer=claude model=claude-opus-5 "
            f"independence=bundle,non-implementing verdict=pass round=1 base={base} head={head}\n")})
    findings, _ = ue.d8_findings(project, base)
    assert not findings, findings


def test_d8_live_acceptance_preserves_stacked_passenger_fork(project):
    _enable_live(project)
    first = _pair("first", after=img(block=(2, 2, 7, (0, 0, 255, 255))))
    _tier2(project, first, slug="first", report=False, **{
        ".process-work/reviews/issue-1-r1.md": "work: #1\nround: 1\n\n" + _block(first)})
    _git(project, "checkout", "-qb", "second")
    files = _tier2(project, report=False)
    _live_accept(project, files=files)
    _record_live_pass(project)
    _git(project, "checkout", "-qb", "staging", "main")
    _git(project, "merge", "--no-ff", "-qm", "train: merge feature", "feature")
    _git(project, "merge", "--no-ff", "-qm", "train: merge second", "second")
    findings, _ = ue.d8_findings(project, "main")
    assert not findings, findings


def test_live_acceptance_history_ref_cannot_be_a_log_option(project):
    _enable_live(project)
    _tier2(project, report=False)
    _live_accept(project)
    assert len(ue.live_accepts(project, ["main"])) == 1
    with pytest.raises(ue.GitFailed, match="live acceptance history"):
        ue.live_accepts(project, ["-n0"])


def test_today_live_ack_records_the_day_the_batch_was_created(project, monkeypatch, capsys):
    _enable_live(project)
    _tier2(project, report=False)
    _live_accept(project)
    monkeypatch.setattr(ue, "_now", lambda: "2026-12-04T23:59:00Z")
    assert ue.main(["--root", str(project), "today"]) == 0
    assert "live acceptance:" in capsys.readouterr().out
    monkeypatch.setattr(ue, "_now", lambda: "2026-12-05T00:01:00Z")
    assert ue.main(["--root", str(project), "today", "--mark"]) == 0
    assert ue.Cache(project).data["today"]["day"] == "2026-12-04"
    _live_accept(project, words='"approved another render"')
    assert ue.main(["--root", str(project), "today"]) == 0
    assert "approved another render" in capsys.readouterr().out


def test_today_live_ack_covers_screens_first_seen_while_preparing_batch(project, monkeypatch, capsys):
    _enable_live(project)
    cache = ue.Cache(project)
    cache.data["seeded"]["branch:feature"] = True
    assert cache.save()
    _tier2(project, report=False)
    ticks = iter(range(60))
    monkeypatch.setattr(ue, "_now", lambda: f"2026-12-04T20:00:{next(ticks):02}Z")
    args = ["--root", str(project), "today"]
    assert ue.main(args) == 0
    assert capsys.readouterr().out.startswith("1 screens changed")
    assert ue.main([*args, "--mark"]) == 0
    assert ue.main([*args, "--mark"]) == 0
    assert capsys.readouterr() == ("", "")


def test_today_live_repeated_ack_does_not_scan(project, monkeypatch, capsys):
    _enable_live(project)
    _tier2(project, report=False)
    _live_accept(project)
    args = ["--root", str(project), "today"]
    assert ue.main(args) == 0
    assert "live acceptance:" in capsys.readouterr().out
    assert ue.main([*args, "--mark"]) == 0

    def unexpected_scan(*args):
        pytest.fail("the history reader ran after the batch was acknowledged")

    monkeypatch.setattr(ue, "live_accepts", unexpected_scan)
    assert ue.main([*args, "--mark"]) == 0
    assert capsys.readouterr() == ("", "")


@pytest.mark.parametrize("commit_date", [
    "2026-12-04T23:59:00Z",
    "2026-12-05T01:59:00+02:00",
    "2026-12-06T02:00:00+02:00",
])
def test_today_live_ack_does_not_repeat_screens_with_offset_or_clock_skew(project, monkeypatch, capsys, commit_date):
    _enable_live(project)
    _tier2(project, report=False)
    subprocess.run(["git", "commit", "--amend", "--no-edit", "--date", commit_date], cwd=project,
                   check=True, capture_output=True, env=_env(GIT_COMMITTER_DATE=commit_date))
    args = ["--root", str(project), "today"]
    monkeypatch.setattr(ue, "_now", lambda: "2026-12-04T23:59:00+00:00")
    assert ue.main(args) == 0
    assert capsys.readouterr().out.startswith("1 screens changed")
    assert ue.main([*args, "--mark"]) == 0
    assert ue.Cache(project).data["today"]["day"] == "2026-12-04"
    monkeypatch.setattr(ue, "_now", lambda: "2026-12-05T00:01:00+00:00")
    assert ue.main(args) == 0
    assert capsys.readouterr() == ("", "")


@pytest.mark.parametrize("cached", [False, True])
def test_today_live_reports_new_screen_after_future_dated_commit(project, monkeypatch, capsys, cached):
    _enable_live(project)
    files = _tier2(project, report=False)
    future = "2026-12-12T02:00:00+02:00"
    subprocess.run(["git", "commit", "--amend", "--no-edit"], cwd=project, check=True,
                   capture_output=True, env=_env(GIT_COMMITTER_DATE=future))
    if cached:
        cache = ue.Cache(project)
        for _, blob in _afters(files):
            cache.stamp(blob, "branch", future)
        assert cache.save()
    args = ["--root", str(project), "today"]
    monkeypatch.setattr(ue, "_now", lambda: "2026-12-04T23:59:00+00:00")
    assert ue.main(args) == 0
    assert capsys.readouterr().out.startswith("1 screens changed")
    assert ue.main([*args, "--mark"]) == 0
    _commit(project, "docs: add a new screen", **_pair(
        "btn", after=img(block=(3, 3, 8, (0, 0, 255, 255))), rest="x-320-light"))
    monkeypatch.setattr(ue, "_now", lambda: "2026-12-05T00:01:00+00:00")
    assert ue.main(args) == 0
    assert capsys.readouterr().out.startswith("1 screens changed")


def test_live_evidence_postpones_annotations():
    assert ue._Commits.verdict_problems.__annotations__["pairs"] == "list[Pair]"


@pytest.mark.parametrize("open_item", ["acceptance", "screen"])
def test_today_live_ack_requires_a_prepared_batch(project, open_item):
    _enable_live(project)
    _tier2(project, report=False)
    if open_item == "acceptance":
        _live_accept(project)
    result = _today_cli(project, "--mark")
    assert result.returncode == 1 and "no pending" in result.stderr, result
    assert not result.stdout
    assert not ue.Cache(project).data["told_accept"]


def test_today_live_ack_refuses_url_even_with_pending_batch(project):
    _enable_live(project)
    _tier2(project, report=False)
    _live_accept(project)
    batch = _today_cli(project).stdout
    assert "live acceptance:" in batch
    result = _today_cli(project, "--mark", "--url", "http://tower/")
    assert result.returncode != 0 and "--url" in result.stderr, result
    assert not ue.Cache(project).data["told_accept"]
    assert _today_cli(project).stdout == batch


def test_live_acceptance_branch_cannot_disable_ui_fallback(project):
    _enable_live(project, areas={})
    _commit(project, "docs: declare an empty UI area on the branch", **{
        ue.CONFIG: json.dumps({"ui_live_acceptance": True, "areas": {"ui": []}})})
    _tier2(project, report=False)
    _live_accept(project)
    _commit(project, "feat: change undeclared UI", **{"app/ui/button.tsx": "revised"})
    found = ue.live_acceptance(project, LIVE_PLAN, "HEAD", base="origin/main")
    assert not found.counts and "stale" in " ".join(found.reasons), found


# --- D8 groups reviewed plans by work, not by a shared issue number (downstream #3282) ---------

REVIEW2_ISSUE = REVIEW3.replace("work=btn", "work=1").replace("tier=3", "tier=2")


def _rule_on_main(project, *more_plans):
    """The plan `rule` (Tier 2, `issue: #1`, a ui-check block, no pair of its own) merged on main,
    with any of `more_plans` beside it."""
    plans = {f".process-work/plans/2026-12-01-{s}.md": PLAN.format(tier=2, body=UI_BLOCK)
             for s in ("rule", *more_plans)}
    _commit(project, "docs: plans", **plans)
    _git(project, "push", "-q", "origin", "feature:main")
    _git(project, "fetch", "-q", "origin")


def test_d8_issue_review_skips_merged_sibling_plan(project):
    """AC-1: the push carries the plan `code` of issue #1 and `REVIEW work=1`; the merged plan
    `rule` of the same issue is neither changed nor reviewed here — D8 judges `code` only."""
    _rule_on_main(project)
    _tier2(project, slug="code", msg=_usable_commit(),
           **{".process-work/journal/2026-12-02.md": REVIEW2_ISSUE + "\n"})
    r = _check(project)
    assert r.returncode == 0 and "FAILED" not in r.stdout, r.stdout
    # AC-2: the one line matched two plans — said by D8 itself, not silent
    assert "`REVIEW work=1` names an issue that 2 plans declare" in r.stdout, r.stdout
    assert "D8 (this push): `REVIEW work=1`" in r.stdout and "— D8 keeps" in r.stdout, r.stdout


def test_d8_own_work_id_still_judges_merged_plan(project):
    """AC-3: a REVIEW line naming the merged plan's own work id still judges it."""
    _rule_on_main(project)
    _tier2(project, slug="code", msg=_usable_commit(),
           **{".process-work/journal/2026-12-02.md": REVIEW2_ISSUE.replace("work=1", "work=rule") + "\n"})
    r = _check(project)
    assert r.returncode == 1 and "2026-12-01-rule.md" in r.stdout, r.stdout


def test_d8_issue_review_ambiguous_on_main_judges_all(project):
    """Fail closed: `REVIEW work=1` while every plan of issue #1 is already on main and the push
    changes none of them — the line cannot tell which one it means, so all are judged."""
    _rule_on_main(project, "code")
    files = _pair("code")
    _commit(project, _usable_commit(), **{"app/ui/button.tsx": "new code\n", **files,
                                          **_usable_report("code", files),
                                          ".process-work/journal/2026-12-02.md": REVIEW2_ISSUE + "\n"})
    r = _check(project)
    assert r.returncode == 1 and "2026-12-01-rule.md" in r.stdout, r.stdout


def test_d8_review_of_unknown_work_is_unresolved(project):
    """A Tier 2+ REVIEW line that names no plan stays reported."""
    _tier2(project, slug="code", msg=_usable_commit(),
           **{".process-work/journal/2026-12-02.md": REVIEW2_ISSUE.replace("work=1", "work=nowhere") + "\n"})
    r = _check(project)
    assert r.returncode == 1 and "`nowhere`" in r.stdout and "no plan at the tip" in r.stdout, r.stdout


def test_d8_issue_review_single_plan_on_main_still_judged(project):
    """Backward compatibility: `REVIEW work=1` names the one plan of issue #1, already on main —
    it is judged as before, though the push does not change it."""
    _rule_on_main(project)
    _commit(project, _usable_commit(), **{"app/ui/button.tsx": "new\n",
                                          ".process-work/journal/2026-12-02.md": REVIEW2_ISSUE + "\n"})
    r = _check(project)
    assert r.returncode == 1 and "2026-12-01-rule.md" in r.stdout, r.stdout


def _contract_sibling(render, tmp_path, code_body, *, code_tier=2, areas_ui=False, **more):
    """Plan `rule` (issue #1, `design-contract: web`, no pair) merged on main; the push changes
    `web/page.tsx`, adds plan `code` (Tier `code_tier`, issue #1, `code_body`) with its pair and
    `REVIEW work=1`, plus `more`. `areas_ui`: `areas.ui` also covers `web/**` on main."""
    out = _contract_repo(render, tmp_path)
    main = {".process-work/plans/2026-12-01-rule.md": PLAN.format(tier=2, body="design-contract: web\n\n" + UI_BLOCK)}
    if areas_ui:
        main["docs/process/testing.local.json"] = json.dumps({"areas": {"ui": ["web/**"]}})
    _commit(out, "docs: rule", **main)
    _git(out, "push", "-q", "origin", "feature:main")
    _git(out, "fetch", "-q", "origin")
    files = _pair("code")
    _commit(out, _usable_commit(), **{"web/page.tsx": "new\n", **files, **_usable_report("code", files),
                                      ".process-work/plans/2026-12-01-code.md":
                                          PLAN.format(tier=code_tier, body=code_body),
                                      ".process-work/journal/2026-12-02.md": REVIEW2_ISSUE + "\n", **more})
    return _check(out)


def test_d8_issue_review_keeps_merged_plan_owning_pushed_ui(render, tmp_path):
    """AC-3: the leg changes plan `code`, but the pushed UI lies in the contract only the merged
    plan `rule` declares — `rule` keeps its evidence duty (no false green)."""
    r = _contract_sibling(render, tmp_path, UI_BLOCK)
    assert r.returncode == 1 and "2026-12-01-rule.md" in r.stdout, r.stdout


def test_d8_issue_review_changed_plan_sharing_contract_wins(render, tmp_path):
    """Both plans declare the contract the pushed UI lies in: the changed plan owns it."""
    r = _contract_sibling(render, tmp_path, "design-contract: web\n\n" + UI_BLOCK)
    assert r.returncode == 0 and "FAILED" not in r.stdout, r.stdout


# --- code review round 1: the narrowing drops a plan only when that is strictly safe ---------

@pytest.mark.parametrize("sibling", ["na", "design", "archive"])
def test_d8_issue_review_sibling_without_evidence_keeps_merged_plan(project, sibling):
    """Refute attack 1 (neon 1): the push changes UI under `areas.ui` and carries a sibling of
    issue #1 that is judged with no evidence — a fresh `ui-check: n/a` plan, a `design-*.md`
    doc, or an archived plan edited in place. The merged plan `rule` keeps its evidence duty."""
    na = PLAN.format(tier=2, body="ui-check: n/a — docs phase only")
    if sibling == "archive":
        _rule_on_main(project)
        arch = ".process-work/plans/archive/2026-11-01-old.md"
        _commit(project, "docs: old", **{arch: na})
        _git(project, "push", "-q", "origin", "feature:main")
        _git(project, "fetch", "-q", "origin")
        more = {arch: na + "\ntypo fixed\n"}
    else:
        _rule_on_main(project)
        rel = (".process-work/plans/2026-12-02-docs.md" if sibling == "na"
               else ".process-work/plans/design-rule.md")
        more = {rel: na}
    _commit(project, "ui: change\n\nui-check: n/a — nothing visible", **{
        "app/ui/button.tsx": "new\n", ".process-work/journal/2026-12-02.md": REVIEW2_ISSUE + "\n", **more})
    r = _check(project)
    assert r.returncode == 1 and "2026-12-01-rule.md" in r.stdout, r.stdout


def test_d8_issue_review_lower_tier_sibling_keeps_merged_plan(render, tmp_path):
    """Refute attack 2: a changed Tier 1 sibling sharing the contract cannot stand for the merged
    Tier 2 plan — its self-attested verdict is no Tier 2 evidence."""
    r = _contract_sibling(render, tmp_path, "design-contract: web\n\n" + UI_BLOCK, code_tier=1)
    assert r.returncode == 1 and "2026-12-01-rule.md" in r.stdout, r.stdout


@pytest.mark.parametrize("areas_ui", [False, True])
def test_d8_issue_review_branch_cannot_narrow_contract(render, tmp_path, areas_ui):
    """Refute attack 3 (neon 2): the branch empties the contract's `paths`; ownership is read from
    the fork point's registry, so the merged plan `rule` keeps the pushed `web/page.tsx` — also
    when `areas.ui` covers it too (where the branch's registry alone would hand it to `code`)."""
    reg = json.dumps({"surface": "web", "contract": "docs/design/web.md", "status": "draft", "pin": "x",
                      "id_prefixes": ["C"], "paths": []})
    r = _contract_sibling(render, tmp_path, UI_BLOCK, areas_ui=areas_ui,
                          **{"docs/process/design-contracts/web.json": reg})
    assert r.returncode == 1 and "2026-12-01-rule.md" in r.stdout, r.stdout


def test_d8_issue_review_branch_cannot_widen_sibling_contract(render, tmp_path):
    """The mirror of attack 3: the branch registers a new contract `code` over `web/**` that only
    the changed plan declares — ownership comes from the fork point, so `rule` keeps its duty."""
    reg = json.dumps({"surface": "code", "contract": "docs/design/code.md", "status": "draft", "pin": "x",
                      "id_prefixes": ["D"], "paths": ["web/**"]})
    r = _contract_sibling(render, tmp_path, "design-contract: code\n\n" + UI_BLOCK,
                          **{"docs/process/design-contracts/code.json": reg, "docs/design/code.md": "# code\n"})
    assert r.returncode == 1 and "2026-12-01-rule.md" in r.stdout, r.stdout


# --- code review round 2 (lead ruling L-D2): narrowing only in a single-leg push, and never
# --- past the sibling's own evidence ---------------------------------------------------------

@pytest.mark.parametrize("report", [True, False])
def test_d8_issue_review_sibling_own_evidence_keeps_merged_plan(project, report):
    """Refute r2 attack 1: the leg carries fresh screenshots for the merged plan `rule` (and a
    reviewer report naming it `not usable`, or none at all). Dropping `rule` would demote its
    pair to the implementer's own verdict — `rule` keeps its duty and its report decides."""
    _rule_on_main(project)
    ruled = _pair("rule", rest="y-375-light")
    more = {**ruled, ".process-work/journal/2026-12-02.md": REVIEW2_ISSUE + "\n"}
    if report:
        more.update(_usable_report("rule", ruled, verdict="not usable"))
    _tier2(project, slug="code", msg=_usable_commit(), **more)
    r = _check(project)
    assert r.returncode == 1 and "2026-12-01-rule.md" in r.stdout, r.stdout


def test_d8_issue_review_sibling_report_alone_keeps_merged_plan(project):
    """L-D2: a review report this leg adds that names the merged plan `rule` keeps `rule`."""
    _rule_on_main(project)
    _tier2(project, slug="code", msg=_usable_commit(),
           **{".process-work/journal/2026-12-02.md": REVIEW2_ISSUE + "\n",
              **_usable_report("rule", _pair("rule"), verdict="not usable")})
    r = _check(project)
    assert r.returncode == 1 and "2026-12-01-rule.md" in r.stdout, r.stdout


_WEB_EMPTY = json.dumps({"surface": "web", "contract": "docs/design/web.md", "status": "draft", "pin": "x",
                         "id_prefixes": ["C"], "paths": []})
_CODE_REG = json.dumps({"surface": "code", "contract": "docs/design/code.md", "status": "draft", "pin": "x",
                        "id_prefixes": ["D"], "paths": ["web/**"]})


@pytest.mark.parametrize("attack", ["2a-narrow", "2b-widen", "2c-edit-sibling"])
def test_d8_issue_review_multi_leg_push_keeps_merged_plan(render, tmp_path, attack):
    """Refute r2 attack 2: a non-UI first leg narrows `rule`'s contract (2a), registers a contract
    over `web/**` for the sibling (2b) or strips `rule`'s contract line (2c); a `train: merge`
    leg then carries the UI, the sibling `code` and `REVIEW work=1`. A push of more than one leg
    never narrows (L-D2), so `rule` keeps its evidence duty."""
    out = _contract_repo(render, tmp_path)
    rule = ".process-work/plans/2026-12-01-rule.md"
    _commit(out, "docs: rule", **{rule: PLAN.format(tier=2, body="design-contract: web\n\n" + UI_BLOCK),
                                  "docs/process/testing.local.json": json.dumps({"areas": {"ui": ["web/**"]}})})
    _git(out, "push", "-q", "origin", "feature:main")
    _git(out, "fetch", "-q", "origin")
    code_body = UI_BLOCK
    if attack == "2a-narrow":
        leg1 = {"docs/process/design-contracts/web.json": _WEB_EMPTY}
    elif attack == "2b-widen":
        leg1 = {"docs/process/design-contracts/code.json": _CODE_REG, "docs/design/code.md": "# code\n",
                "docs/process/testing.local.json": json.dumps({"areas": {}})}
        code_body = "design-contract: code\n\n" + UI_BLOCK
    else:
        leg1 = {rule: PLAN.format(tier=2, body=UI_BLOCK)}
    _commit(out, "docs: housekeeping", **leg1)
    _git(out, "checkout", "-q", "-b", "side")
    files = _pair("code")
    _commit(out, _usable_commit(), **{"web/page.tsx": "new\n", **files, **_usable_report("code", files),
                                      ".process-work/plans/2026-12-02-code.md": PLAN.format(tier=2, body=code_body),
                                      ".process-work/journal/2026-12-02.md": REVIEW2_ISSUE + "\n"})
    _git(out, "checkout", "-q", "feature")
    _git(out, "merge", "-q", "--no-ff", "-m", "train: merge side", "side")
    r = _check(out)
    assert r.returncode == 1 and "2026-12-01-rule.md" in r.stdout, r.stdout


# --- code review round 3 (lead ruling L-D3): only the leg at the push's fork point narrows, and
# --- a bare-issue report of the changed plan does not keep the merged sibling ---------------

@pytest.mark.parametrize("aboard", [("kenni",), ("kenni", "other"), ("other", "kenni")])
def test_d8_issue_review_train_staging(project, aboard):
    """Refute r3 attack 1 / neon 2-3: a `train.py` staging branch merges each passenger with a
    `train: merge` commit. The Kenni-shape passenger (plan `code` of issue #1, its pair, a usable
    report, `REVIEW work=1`; `rule` merged on main) rides alone or first: its leg starts at the
    fork point and narrows, so the verdict does not change when `other` rides behind it
    (bisection stays monotonic). Riding second its leg starts at `other`'s merge and stays fail
    closed — the batch is red and D8 blames the Kenni leg, not `other`."""
    _rule_on_main(project)
    _git(project, "checkout", "-q", "-b", "kenni")
    _tier2(project, slug="code", msg=_usable_commit(),
           **{".process-work/journal/2026-12-02.md": REVIEW2_ISSUE + "\n"})
    _git(project, "checkout", "-q", "feature")
    _git(project, "checkout", "-q", "-b", "other")
    _commit(project, "feat: backend", **{"srv/api.py": "x = 1\n"})
    _git(project, "checkout", "-q", "feature")
    for b in aboard:
        _git(project, "merge", "-q", "--no-ff", "-m", f"train: merge {b}", b)
    r = _check(project)
    if aboard[0] == "kenni":
        assert r.returncode == 0 and "FAILED" not in r.stdout, r.stdout
    else:
        sha = _git(project, "rev-parse", "HEAD").strip()
        assert r.returncode == 1 and f"D8 (train merge {sha[:10]}): " in r.stdout, r.stdout
        assert "2026-12-01-rule.md" in r.stdout, r.stdout


@pytest.mark.parametrize("verdict", ["usable", "not usable"])
def test_d8_issue_review_bare_issue_report_judges_changed_plan(project, verdict):
    """Neon r3 finding 1 (AC-1): the reviewer writes `form.py report --work 1` — header `work: 1`,
    no slug. That report matches both `code` and the merged `rule`; it is `code`'s to be judged
    by, so `rule` is dropped: a usable verdict passes, a `not usable` one blocks via `code`."""
    _rule_on_main(project)
    files = _pair("code")
    head = "work: 1\nreview: gemini\nround: 1\n"
    report = head + "\n## Verdict\n\n" + _block(files, verdict=verdict) + "\n"
    _tier2(project, slug="code", report=False, msg=_usable_commit(),
           **{".process-work/journal/2026-12-02.md": REVIEW2_ISSUE + "\n",
              ".process-work/reviews/2026-12-02-1-gemini-r1.md": report})
    r = _check(project)
    if verdict == "usable":
        assert r.returncode == 0 and "FAILED" not in r.stdout, r.stdout
    else:
        assert r.returncode == 1 and "2026-12-01-code.md" in r.stdout, r.stdout
        assert not [ln for ln in r.stdout.splitlines() if "FAILED" in ln and "rule.md" in ln], r.stdout
