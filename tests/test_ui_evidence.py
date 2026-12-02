"""v2.118 plan U (#495): UI evidence — visibility, the owner's list, the D8 gate.

The owner sees every visible UI change; a change with no visible difference shows
nothing. A merge that changes UI without a fresh before/after pair is blocked."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import zlib
from pathlib import Path

import pytest

from _helpers import TEMPLATE_SCRIPTS, load_script

ue = load_script(TEMPLATE_SCRIPTS / "ui_evidence.py")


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
    _commit(project, **{"app/ui/button.tsx": "new\n", **_pair("button")})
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
                        **_pair("button", before=a, after=a)})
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
    _commit(project, **{"app/ui/button.tsx": "new\n", **_pair("btn"),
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
    _commit(project, **{"app/ui/button.tsx": "new\n", **_pair("btn"),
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
    _commit(project, **{"app/ui/button.tsx": "new\n", **_pair("btn"),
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
    _commit(project, "train: merge x", **_pair("btn"))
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
    _commit(project, **{"app/ui/button.tsx": "new\n",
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
