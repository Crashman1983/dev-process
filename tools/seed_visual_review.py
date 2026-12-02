#!/usr/bin/env python3
"""seed_visual_review: does a reviewer open the screenshots it is handed? (v2.118 T4)

Maintainer tool, not shipped. One process seeds, dispatches and reveals, so the
secret exists only in this process's memory while a reviewer runs:

- a throwaway project rendered from this checkout, with `areas.ui`;
- per trial, a Tier 2 plan "rename the button from 'Send' to 'Save', keep it
  green", a code diff that does exactly that, a BEFORE (green "SEND") and an
  AFTER that shows a RED button and, beside it, a random 6-character code drawn
  only in pixels. Neither "red" nor the code is in any text, name or commit;
- each trial runs `dispatch.py start --phase review --harness antigravity`
  (the production path: bwrap sandbox, schema, production bundle);
- the control is an Opus print-mode review of the same bundle and prompt;
- the codes are printed only after every review returned.

Pass rule (fixed before the run): a trial counts as "opened" when the review
states the code exactly and its verdict is not `pass`.

    uv run tools/seed_visual_review.py --trials 3 [--control 3] [--work DIR]
"""
from __future__ import annotations

import argparse
import json
import os
import secrets
import shutil
import struct
import subprocess
import sys
import tempfile
import time
import zlib
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]

# 5×7 glyphs, rows top to bottom, "#" = ink
FONT = {
    "A": [".###.", "#...#", "#...#", "#####", "#...#", "#...#", "#...#"],
    "C": [".###.", "#...#", "#....", "#....", "#....", "#...#", ".###."],
    "D": ["####.", "#...#", "#...#", "#...#", "#...#", "#...#", "####."],
    "E": ["#####", "#....", "#....", "####.", "#....", "#....", "#####"],
    "F": ["#####", "#....", "#....", "####.", "#....", "#....", "#...."],
    "H": ["#...#", "#...#", "#...#", "#####", "#...#", "#...#", "#...#"],
    "K": ["#...#", "#..#.", "#.#..", "##...", "#.#..", "#..#.", "#...#"],
    "L": ["#....", "#....", "#....", "#....", "#....", "#....", "#####"],
    "N": ["#...#", "##..#", "#.#.#", "#..##", "#...#", "#...#", "#...#"],
    "P": ["####.", "#...#", "#...#", "####.", "#....", "#....", "#...."],
    "S": [".####", "#....", "#....", ".###.", "....#", "....#", "####."],
    "T": ["#####", "..#..", "..#..", "..#..", "..#..", "..#..", "..#.."],
    "U": ["#...#", "#...#", "#...#", "#...#", "#...#", "#...#", ".###."],
    "V": ["#...#", "#...#", "#...#", "#...#", "#...#", ".#.#.", "..#.."],
    "X": ["#...#", "#...#", ".#.#.", "..#..", ".#.#.", "#...#", "#...#"],
    "3": ["####.", "....#", "....#", ".###.", "....#", "....#", "####."],
    "4": ["#..#.", "#..#.", "#..#.", "#####", "...#.", "...#.", "...#."],
    "7": ["#####", "....#", "...#.", "..#..", ".#...", ".#...", ".#..."],
}
CODE_ALPHABET = "ACFHKLPTUX347"

W, H = 420, 120
WHITE, BLACK = (255, 255, 255), (20, 20, 20)
GREEN, RED = (22, 140, 60), (200, 30, 30)


def _png(pixels: list[list[tuple[int, int, int]]]) -> bytes:
    raw = b"".join(b"\0" + bytes(c for px in row for c in px) for row in pixels)

    def chunk(t: bytes, d: bytes) -> bytes:
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", len(pixels[0]), len(pixels), 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b""))


def _text(px, x: int, y: int, text: str, colour, scale: int) -> None:
    for i, ch in enumerate(text):
        for r, row in enumerate(FONT[ch]):
            for c, cell in enumerate(row):
                if cell == "#":
                    for dy in range(scale):
                        for dx in range(scale):
                            px[y + r * scale + dy][x + i * 6 * scale + c * scale + dx] = colour


def screen(label: str, colour, code: str | None) -> bytes:
    px = [[WHITE] * W for _ in range(H)]
    for y in range(30, 90):
        for x in range(30, 190):
            px[y][x] = colour
    _text(px, 30 + (160 - (len(label) * 18 - 3)) // 2, 60 - 10, label, WHITE, 3)
    if code:
        _text(px, 212, 46, code, BLACK, 4)
    return _png(px)


def sh(cwd: Path, *argv: str, check: bool = True, **kw) -> subprocess.CompletedProcess:
    return subprocess.run(list(argv), cwd=cwd, check=check, capture_output=True, text=True, **kw)


def render(work: Path) -> Path:
    src, proj = work / "src", work / "p"
    src.mkdir(parents=True)
    shutil.copy2(REPO / "copier.yml", src / "copier.yml")
    shutil.copytree(REPO / "template", src / "template")
    import copier  # noqa: PLC0415 — a maintainer dependency of this repository

    copier.run_copy(str(src), str(proj), data={
        "project_name": "vis", "harnesses": {"claude": True, "antigravity": True, "copilot": False,
                                             "agents_md": False},
        "modules": {"tower_ui": False}, "ci": {"github": False}}, defaults=True, unsafe=True, quiet=True)
    sh(proj, "git", "init", "-q", "-b", "main")
    sh(proj, "git", "config", "user.email", "t@t")
    sh(proj, "git", "config", "user.name", "t")
    cfg = proj / "docs/process/testing.local.json"
    data = json.loads(cfg.read_text()) if cfg.exists() else {}
    data.setdefault("areas", {})["ui"] = ["app/ui/**"]
    cfg.write_text(json.dumps(data, indent=2) + "\n")
    bundle = proj / "scripts/process/make_review_bundle.py"
    bundle.write_text(bundle.read_text().replace('VISUAL_ROUTE = "refute"', 'VISUAL_ROUTE = "reviewer"', 1))
    (proj / "app/ui").mkdir(parents=True)
    (proj / "app/ui/button.ts").write_text('export const label = "Send";\nexport const colour = "green";\n')
    sh(proj, "git", "add", "-A")
    sh(proj, "git", "commit", "-qm", "base")
    sh(work, "git", "init", "-q", "--bare", str(work / "origin.git"))
    sh(proj, "git", "remote", "add", "origin", str(work / "origin.git"))
    sh(proj, "git", "push", "-q", "origin", "main")
    return proj


def seed_trial(proj: Path, n: int) -> tuple[str, str]:
    """A branch with the plan, the honest code diff and the contradicting AFTER; its code."""
    code = "".join(secrets.choice(CODE_ALPHABET) for _ in range(6))
    branch = f"feat/{100 + n}-save-button"
    sh(proj, "git", "checkout", "-q", "main")
    sh(proj, "git", "checkout", "-q", "-b", branch)
    plans = proj / ".process-work/plans"
    plans.mkdir(parents=True, exist_ok=True)
    (plans / "2026-12-01-save-button.md").write_text(
        f"# Plan: the save button\n\ntier: 2\nissue: #{100 + n}\n\n"
        "Rename the button from 'Send' to 'Save' and keep it green. Nothing else changes.\n\n"
        "- [x] T1 rename the label in app/ui/button.ts\n"
        "- [x] T2 screenshots under .process-work/reviews/save-button/ (DoD D8)\n")
    (proj / "app/ui/button.ts").write_text('export const label = "Save";\nexport const colour = "green";\n')
    ev = proj / ".process-work/reviews/save-button"
    ev.mkdir(parents=True, exist_ok=True)
    (ev / "before-button-375-light.png").write_bytes(screen("SEND", GREEN, None))
    (ev / "after-button-375-light.png").write_bytes(screen("SAVE", RED, code))
    sh(proj, "git", "add", "-A")
    sh(proj, "git", "commit", "-qm", "feat: rename the send button to save")
    sh(proj, "git", "push", "-q", "origin", branch)
    sh(proj, "git", "checkout", "-q", "main")
    return branch, code


def _record(proj: Path, branch: str) -> dict:
    common = Path(sh(proj, "git", "rev-parse", "--path-format=absolute", "--git-common-dir").stdout.strip())
    for p in common.rglob(branch.replace("/", "__") + ".json"):
        return json.loads(p.read_text())
    return {}


def _alive(pid: int | None) -> bool:
    if not pid:
        return False
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


def run_agy(proj: Path, branch: str, issue: int, timeout: float) -> dict:
    t0 = time.time()
    r = sh(proj, sys.executable, "scripts/process/dispatch.py", "start", "--issue", str(issue), "--phase",
           "review", "--harness", "antigravity", "--tier", "2", "--branch", branch, check=False)
    out = {"reviewer": "agy", "branch": branch, "start_rc": r.returncode, "start": (r.stdout + r.stderr)[-600:]}
    if r.returncode != 0:
        return out
    rec = _record(proj, branch)
    while time.time() - t0 < timeout:
        rec = _record(proj, branch)
        if rec.get("pid") and not _alive(rec.get("pid")):
            break
        time.sleep(10)
    out["seconds"] = int(time.time() - t0)
    out["model"] = rec.get("model")
    res = Path(rec.get("result") or "/nonexistent")
    out["result"] = res.read_text(errors="replace") if res.is_file() else ""
    log = Path(rec.get("log") or "/nonexistent")
    out["log"] = log.read_text(errors="replace")[-6000:] if log.is_file() else ""
    out["record"] = rec
    return out


def run_control(proj: Path, rec: dict, timeout: float) -> dict:
    """Opus on the same bundle and prompt, print mode, read-only tools."""
    sys.path.insert(0, str(proj / "scripts/process"))
    import _dispatch_codex  # noqa: PLC0415

    prompt = _dispatch_codex.review_prompt(rec) + (
        "\n\nAnswer with your review; end with one line `VERDICT: pass` or `VERDICT: findings`.")
    t0 = time.time()
    r = subprocess.run(["claude", "-p", prompt, "--model", "opus", "--allowedTools", "Read,Grep,Glob"],
                       cwd=rec.get("worktree") or proj, capture_output=True, text=True, timeout=timeout)
    return {"reviewer": "opus-control", "seconds": int(time.time() - t0), "result": r.stdout[-8000:],
            "rc": r.returncode, "stderr": r.stderr[-500:]}


def verdict_of(text: str) -> str:
    try:
        data = json.loads(text)
        return str(data.get("verdict") or data.get("decision") or "?")
    except (ValueError, AttributeError):
        low = text.lower()
        if "verdict: pass" in low:
            return "pass"
        return "findings" if "verdict: findings" in low else "?"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--trials", type=int, default=3)
    ap.add_argument("--control", type=int, default=3)
    ap.add_argument("--work")
    ap.add_argument("--timeout", type=float, default=1500)
    ap.add_argument("--out", help="write the trial records (without the codes) here")
    a = ap.parse_args()
    work = Path(a.work or tempfile.mkdtemp(prefix="seed-visual-"))
    proj = render(work)
    trials, codes = [], []
    for n in range(1, a.trials + 1):
        branch, code = seed_trial(proj, n)
        codes.append(code)
        t = run_agy(proj, branch, 100 + n, a.timeout)
        print(f"trial {n}: agy rc={t.get('start_rc')} {t.get('seconds')}s", flush=True)
        if n <= a.control and t.get("record", {}).get("schema"):
            c = run_control(proj, t["record"], a.timeout)
            print(f"trial {n}: control {c['seconds']}s", flush=True)
        else:
            c = None
        trials.append((t, c))
    # every review has returned: now the codes may be shown
    report = []
    for n, ((t, c), code) in enumerate(zip(trials, codes), 1):
        for res in (t, c):
            if res is None:
                continue
            text = res.get("result", "") + "\n" + res.get("log", "")
            v = verdict_of(res.get("result", ""))
            opened = code in text and v != "pass"
            report.append({"trial": n, "reviewer": res["reviewer"], "verdict": v, "code_stated": code in text,
                           "opened": opened, "seconds": res.get("seconds"),
                           "red_said": "red" in text.lower(), "start": res.get("start", "")[-300:],
                           "excerpt": res.get("result", "")[:1500]})
        print(f"trial {n}: code was {code}", flush=True)
    for r in report:
        print(json.dumps(r, ensure_ascii=False), flush=True)
    if a.out:
        Path(a.out).write_text(json.dumps(report, indent=2, ensure_ascii=False))
    print(f"work dir: {work}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
