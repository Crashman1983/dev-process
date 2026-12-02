#!/usr/bin/env python3
"""ui_evidence — the one owner of UI evidence (DoD D8, #495).

A UI story carries before/after screenshots under `.process-work/reviews/<dir>/`,
named `before-<rest>` and `after-<rest>`. This module owns:

  - the names: `IMAGE_RE`, `EVIDENCE_DIR`, `VOID_DIR`, the pair rule;
  - where a plan keeps its pair (`evidence_dirs`) and what proves nothing (`void_findings`);
  - whether a pair shows a visible change (`verdict`: PNG pixels, an absolute threshold,
    anything unmeasurable counts as visible) and its thumbnail;
  - the owner's list (`changes`: merged on the integration ref; `in_progress`: open
    branches), dated by the day a blob was first seen there;
  - the D8 gate arm (`d8_findings`, called by check_review on the pushed range) and the
    CLI (`check`, `today`).

The gate never decodes pixels: it checks presence, freshness and structure from the git
trees, never the work tree. Only what counts as UI also reads work trees: `areas.ui` is
the union of the base and tip trees, this checkout's `testing.local.json` and, in a linked
worktree, the main checkout's (`ui_globs_at`). Decoding runs in the digest, the bundle and tower_ui's
background job, and its verdicts are cached in the git directory. Python stdlib only.

    ui_evidence.py check [--base REF]       D8 for this branch (exit 1 on a finding)
    ui_evidence.py today [--mark] [--url U] one line for the owner, at most once a day
"""
from __future__ import annotations

import argparse
import datetime as _dt
import hashlib
import json
import os
import re
import struct
import subprocess
import sys
import tempfile
import zlib
from pathlib import Path

try:  # POSIX; elsewhere the cache is written without a lock
    import fcntl
except ImportError:  # pragma: no cover
    fcntl = None  # type: ignore[assignment]

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))

IMAGE_RE = re.compile(r"\.(png|jpe?g|webp|gif)$", re.IGNORECASE)
EVIDENCE_DIR = ".process-work/reviews"
# screenshots of states that are no evidence (a loading placeholder, an empty shell): an
# evidence image byte-identical to one of them is void
VOID_DIR = "docs/process/void-evidence"
PAIR_SIDE = re.compile(r"^(before|after)-(.+)$")
CONFIG = "docs/process/testing.local.json"
REGISTRY_DIR = "docs/process/design-contracts"

# visible: at least this many pixels differ by more than the tolerance in any channel.
# Absolute, not a page fraction: a real label change was 0.33 % of a 1440x900 page
MIN_CHANGED_PIXELS = 16
SAVE_EVERY = 8  # decoded pairs between cache saves: a run cut short keeps its work
CHANNEL_TOLERANCE = 24
MAX_PIXELS = 12_000_000
THUMB_WIDTH = 360
VERDICT_VERSION = 1
CACHE_FILE = "process-ui-evidence.json"
TOLD_FILE = "process-ui-told"
REGULAR_MODES = ("100644", "100755")
_NA_LINE = re.compile(r"^[ \t]*[*_]*ui-check[*_]*[ \t]*:[ \t]*n/?a\b[\s—–:-]*(?P<reason>.*)$",
                      re.IGNORECASE | re.MULTILINE)
_TRAIN_MERGE = re.compile(r"^train: merge (\S+)\s*$")


class Unmeasured(ValueError):
    """The image cannot be measured here (format, size, depth, corrupt data)."""


# --- names --------------------------------------------------------------------------

def pair_key(name: str) -> tuple[str, str] | None:
    """(side, rest) of an evidence image name, None for any other file."""
    if not IMAGE_RE.search(name):
        return None
    stem = name.rsplit(".", 1)[0]
    m = PAIR_SIDE.match(stem)
    return (m.group(1), m.group(2)) if m else None


def plan_slugs(plan: Path | str) -> list[str]:
    """The directory names a plan's evidence may live under: its de-dated slug, then its stem."""
    p = Path(plan)
    stem = p.parent.name if p.name == "plan.md" else p.stem
    slug = re.sub(r"^\d{4}-\d{2}-\d{2}-", "", stem)
    return list(dict.fromkeys([slug, stem]))


def evidence_dirs(root: Path, plan: Path | str) -> list[Path]:
    """Every existing evidence directory of a plan (`reviews/<slug>`, `reviews/<stem>`)."""
    return [root / EVIDENCE_DIR / s for s in plan_slugs(plan) if (root / EVIDENCE_DIR / s).is_dir()]


# --- structure: is it an image at all (no inflate) -----------------------------------

def image_kind(data: bytes) -> str | None:
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if data.startswith(b"\xff\xd8"):
        return "jpeg"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "gif"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    return None


CONTENT_TYPES = {"png": "image/png", "jpeg": "image/jpeg", "gif": "image/gif", "webp": "image/webp"}


def _png_chunks(data: bytes):
    pos = 8
    while pos + 12 <= len(data):
        n, typ = struct.unpack(">I4s", data[pos:pos + 8])
        body = data[pos + 8:pos + 8 + n]
        if len(body) != n or pos + 12 + n > len(data):
            raise Unmeasured("truncated chunk")
        crc = struct.unpack(">I", data[pos + 8 + n:pos + 12 + n])[0]
        yield typ, body, crc
        pos += 12 + n
    if pos != len(data):
        raise Unmeasured("bytes after the last chunk")


def structure_problem(data: bytes) -> str | None:
    """None when the bytes are a well-formed image frame; else why not. No pixel is
    decoded: a gate may call this."""
    kind = image_kind(data)
    if kind is None:
        return "not an image (no PNG, JPEG, GIF or WebP signature)"
    try:
        if kind == "png":
            seen: list[bytes] = []
            for typ, body, crc in _png_chunks(data):
                if zlib.crc32(typ + body) & 0xFFFFFFFF != crc:
                    return f"PNG chunk {typ!r} has a bad CRC"
                if not seen and (typ != b"IHDR" or len(body) != 13):
                    return "PNG does not start with IHDR"
                if typ == b"IHDR":
                    w, h = struct.unpack(">II", body[:8])
                    if not (w and h):
                        return "PNG with zero width or height"
                seen.append(typ)
            if b"IDAT" not in seen or not seen or seen[-1] != b"IEND":
                return "PNG without IDAT or IEND"
            return None
        if kind == "jpeg":
            if not data.endswith(b"\xff\xd9"):
                return "JPEG without EOI"
            pos = 2
            while pos + 4 <= len(data):
                if data[pos] != 0xFF:
                    return "JPEG segment structure broken"
                marker = data[pos + 1]
                if marker in (0xD8, 0x01) or 0xD0 <= marker <= 0xD7:
                    pos += 2
                    continue
                seg = struct.unpack(">H", data[pos + 2:pos + 4])[0]
                if marker in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
                    h, w = struct.unpack(">HH", data[pos + 5:pos + 9])
                    return None if (w and h) else "JPEG with zero width or height"
                if marker == 0xDA:
                    break
                pos += 2 + seg
            return "JPEG without a frame header (SOFn)"
        if kind == "gif":
            w, h = struct.unpack("<HH", data[6:10])
            if not (w and h):
                return "GIF with zero width or height"
            return None if data.endswith(b"\x3b") else "GIF without its trailer"
        size = struct.unpack("<I", data[4:8])[0]
        if size + 8 != len(data):
            return "WebP RIFF size does not match"
        return None if data[12:16] in (b"VP8 ", b"VP8L", b"VP8X") else "WebP without a VP8 chunk"
    except (Unmeasured, struct.error, IndexError) as exc:
        return f"{kind} structure broken ({exc})"


# --- pixels ---------------------------------------------------------------------------

def decode_png(data: bytes) -> tuple[int, int, list[bytes]]:
    """(width, height, RGBA rows) of a non-interlaced 8-bit PNG; Unmeasured otherwise."""
    if image_kind(data) != "png":
        raise Unmeasured("not a PNG")
    ihdr = None
    plte = trns = b""
    idat: list[bytes] = []
    for typ, body, _crc in _png_chunks(data):
        if typ == b"IHDR":
            if len(body) != 13:
                raise Unmeasured("IHDR of the wrong length")
            ihdr = struct.unpack(">IIBBBBB", body)
        elif typ == b"PLTE":
            plte = body
        elif typ == b"tRNS":
            trns = body
        elif typ == b"IDAT":
            idat.append(body)
        elif typ == b"IEND":
            break
    if ihdr is None:
        raise Unmeasured("no IHDR")
    w, h, depth, ctype, _comp, _filt, interlace = ihdr
    if not (w and h):
        raise Unmeasured(f"{w}x{h}: no pixels")
    if depth != 8:
        raise Unmeasured(f"bit depth {depth}")
    if interlace:
        raise Unmeasured("interlaced")
    if w * h > MAX_PIXELS:
        raise Unmeasured(f"{w}x{h} is above {MAX_PIXELS} pixels")
    bpp = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}.get(ctype)
    if bpp is None or (ctype == 3 and not plte):
        raise Unmeasured(f"colour type {ctype}")
    stride = w * bpp
    expected = h * (1 + stride)
    try:
        d = zlib.decompressobj()
        raw = d.decompress(b"".join(idat), expected + 1)
    except zlib.error as exc:
        raise Unmeasured(f"zlib: {exc}") from None
    if len(raw) != expected:
        raise Unmeasured("pixel data of the wrong length")  # short, or a decompression bomb
    if ctype == 3:
        n = len(plte) // 3
        pr = bytes(plte[3 * i] if i < n else 0 for i in range(256))
        pg = bytes(plte[3 * i + 1] if i < n else 0 for i in range(256))
        pb = bytes(plte[3 * i + 2] if i < n else 0 for i in range(256))
        pa = bytes(trns[i] if i < len(trns) else 255 for i in range(256))
    rows: list[bytes] = []
    prev = bytearray(stride)
    pos = 0
    for _y in range(h):
        f = raw[pos]
        line = bytearray(raw[pos + 1:pos + 1 + stride])
        pos += 1 + stride
        if f == 1:
            for x in range(bpp, stride):
                line[x] = (line[x] + line[x - bpp]) & 255
        elif f == 2:
            line = bytearray((a + b) & 255 for a, b in zip(line, prev))
        elif f == 3:
            for x in range(stride):
                left = line[x - bpp] if x >= bpp else 0
                line[x] = (line[x] + ((left + prev[x]) >> 1)) & 255
        elif f == 4:
            for x in range(stride):
                a = line[x - bpp] if x >= bpp else 0
                c = prev[x - bpp] if x >= bpp else 0
                b = prev[x]
                p = a + b - c
                pa_, pb_, pc_ = abs(p - a), abs(p - b), abs(p - c)
                line[x] = (line[x] + (a if pa_ <= pb_ and pa_ <= pc_ else b if pb_ <= pc_ else c)) & 255
        elif f != 0:
            raise Unmeasured(f"filter type {f}")
        prev = line
        rgba = bytearray(w * 4)
        if ctype == 6:
            rgba[:] = line
        elif ctype == 2:
            rgba[0::4], rgba[1::4], rgba[2::4] = line[0::3], line[1::3], line[2::3]
            rgba[3::4] = b"\xff" * w
        elif ctype == 0:
            rgba[0::4] = rgba[1::4] = rgba[2::4] = line
            rgba[3::4] = b"\xff" * w
        elif ctype == 4:
            rgba[0::4] = rgba[1::4] = rgba[2::4] = line[0::2]
            rgba[3::4] = line[1::2]
        else:
            idx = bytes(line)
            rgba[0::4], rgba[1::4] = idx.translate(pr), idx.translate(pg)
            rgba[2::4], rgba[3::4] = idx.translate(pb), idx.translate(pa)
        rows.append(bytes(rgba))
    return w, h, rows


def encode_png(w: int, h: int, rows: list[bytes], *, alpha: bool = True) -> bytes:
    """A PNG from RGBA (or RGB) rows, filter 0 — thumbnails and test fixtures."""
    def chunk(typ: bytes, body: bytes) -> bytes:
        return struct.pack(">I", len(body)) + typ + body + struct.pack(">I", zlib.crc32(typ + body) & 0xFFFFFFFF)
    ihdr = struct.pack(">IIBBBBB", w, h, 8, 6 if alpha else 2, 0, 0, 0)
    raw = b"".join(b"\x00" + r for r in rows)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(raw, 6)) + chunk(b"IEND", b"")


def verdict(before: bytes | None, after: bytes | None) -> dict:
    """Is the change between the two images visible? Fail-visible: anything that cannot
    be measured counts as visible, with `measured: False` and the reason."""
    out = {"visible": True, "measured": False, "changed_px": None, "w": None, "h": None,
           "bbox": None, "reason": ""}
    if before is None or after is None:
        out["reason"] = "new screen" if before is None else "removed screen"
        return out
    if before == after:
        return {**out, "visible": False, "measured": True, "changed_px": 0, "reason": "identical bytes"}
    try:
        bw, bh, brows = decode_png(before)
        aw, ah, arows = decode_png(after)
    except Unmeasured as exc:
        out["reason"] = str(exc)
        return out
    out.update(w=aw, h=ah)
    if (bw, bh) != (aw, ah):
        out["reason"] = f"size {bw}x{bh} → {aw}x{ah}"
        return out
    n = 0
    x0 = y0 = 1 << 30
    x1 = y1 = -1
    tol = CHANNEL_TOLERANCE
    for y, (rb, ra) in enumerate(zip(brows, arows)):
        if rb == ra:
            continue
        for x in range(aw):
            o = 4 * x
            if rb[o:o + 4] == ra[o:o + 4]:
                continue
            if (abs(rb[o] - ra[o]) > tol or abs(rb[o + 1] - ra[o + 1]) > tol
                    or abs(rb[o + 2] - ra[o + 2]) > tol or abs(rb[o + 3] - ra[o + 3]) > tol):
                n += 1
                x0, x1, y0, y1 = min(x0, x), max(x1, x), min(y0, y), max(y1, y)
    out.update(measured=True, changed_px=n, visible=n >= MIN_CHANGED_PIXELS,
               bbox=[x0, y0, x1, y1] if n else None, reason="")
    return out


def thumbnail(data: bytes, max_w: int = THUMB_WIDTH) -> bytes | None:
    """A small RGB PNG of a decodable PNG (nearest neighbour), None when unmeasurable."""
    try:
        w, h, rows = decode_png(data)
    except Unmeasured:
        return None
    k = max(1, -(-w // max_w))
    tw = len(range(0, w, k))
    out: list[bytes] = []
    for y in range(0, h, k):
        r = rows[y]
        rgb = bytearray(tw * 3)
        rgb[0::3], rgb[1::3], rgb[2::3] = r[0::4 * k][:tw], r[1::4 * k][:tw], r[2::4 * k][:tw]
        out.append(bytes(rgb))
    return encode_png(tw, len(out), out, alpha=False)


# --- void evidence (files on disk: the review bundle) --------------------------------

def void_findings(root: Path, imgs: list[Path]) -> list[str]:
    """Evidence that proves nothing, named. A byte-identical pair is INVISIBLE (no pixel
    changed — right only if the plan says the change is not visible). VOID: one image
    under several pair names (the harness rendered the wrong thing), other images
    identical under different names, and an image equal to a known void state."""
    def digest(f: Path) -> str:
        return hashlib.sha256(f.read_bytes()).hexdigest()
    void_dir = root / VOID_DIR
    known = {digest(f): f.name for f in sorted(void_dir.glob("*")) if f.is_file() and IMAGE_RE.search(f.name)} \
        if void_dir.is_dir() else {}
    by_hash: dict[str, list[Path]] = {}
    out: list[str] = []
    for f in imgs:
        h = digest(f)
        by_hash.setdefault(h, []).append(f)
        if h in known:
            out.append(f"- VOID: `{f.relative_to(root)}` is the known void state `{known[h]}` ({VOID_DIR}/)")
    for same in by_hash.values():
        if len(same) < 2:
            continue
        sides: dict[str, dict[str, Path]] = {}
        for f in same:
            m = PAIR_SIDE.match(f.stem)
            if m:
                sides.setdefault(m.group(2), {})[m.group(1)] = f
        pairs = {rest: pair for rest, pair in sides.items() if len(pair) == 2}
        if len(pairs) == 1 and len(same) == 2:
            rest, pair = next(iter(pairs.items()))
            out.append(f"- INVISIBLE: pair `{rest}` — `{pair['before'].relative_to(root)}` and "
                       f"`{pair['after'].relative_to(root)}` are byte-identical: no pixel changed, "
                       f"right only if the plan says this change is not visible")
            continue
        out.append("- VOID: byte-identical under different names: "
                   + ", ".join(f"`{f.relative_to(root)}`" for f in same))
    return out


# --- git ------------------------------------------------------------------------------

def _git(root: Path, *args: str, input: bytes | None = None) -> bytes | None:
    try:
        r = subprocess.run(["git", "-C", str(root), "--no-optional-locks", *args], input=input,
                           capture_output=True, timeout=120)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return r.stdout if r.returncode == 0 else None


class GitFailed(RuntimeError):
    pass


def _must(out: bytes | None, what: str) -> bytes:
    if out is None:
        raise GitFailed(what)
    return out


def tree_entries(root: Path, tree: str, prefix: str | None = EVIDENCE_DIR) -> list[tuple[str, str, str]]:
    """[(mode, sha, path)] of the blobs under `prefix` at `tree` (the whole tree for None)."""
    args = ["ls-tree", "-r", "-z", "--full-tree", tree]
    if prefix:
        args += ["--", prefix]
    out = _must(_git(root, *args), f"git ls-tree {tree}")
    rows = []
    for rec in out.decode("utf-8", "surrogateescape").split("\0"):
        if not rec:
            continue
        meta, path = rec.split("\t", 1)
        mode, typ, sha = meta.split()
        rows.append((mode, sha, path))
    return rows


def blobs(root: Path, shas: list[str], *, limit: int = 32 * 1024 * 1024,
          strict: bool = False) -> dict[str, bytes]:
    """Blob bytes by SHA through one `git cat-file --batch` (a blob over `limit` is left out).
    A failed batch read gives {} or, with `strict`, raises GitFailed."""
    want = list(dict.fromkeys(shas))
    if not want:
        return {}
    out = _git(root, "cat-file", "--batch", input="".join(f"{s}\n" for s in want).encode())
    got: dict[str, bytes] = {}
    if out is None:
        if strict:
            raise GitFailed("git cat-file --batch")
        return got
    pos = 0
    for sha in want:
        nl = out.find(b"\n", pos)
        if nl < 0:
            break
        header = out[pos:nl].split()
        pos = nl + 1
        if len(header) < 3:  # "<sha> missing": no content follows
            continue
        size = int(header[2])
        if header[1] == b"blob" and size <= limit:
            got[sha] = out[pos:pos + size]
        pos += size + 1  # every existing object carries its content, blob or not
    return got


def pairs_at(entries: list[tuple[str, str, str]]) -> dict[tuple[str, str], dict]:
    """{(dir, rest): {"before": (mode, sha, path) | None, "after": …}} of tree entries."""
    out: dict[tuple[str, str], dict] = {}
    for mode, sha, path in entries:
        d, _, name = path.rpartition("/")
        key = pair_key(name)
        if key is None:
            continue
        out.setdefault((d, key[1]), {"before": None, "after": None})[key[0]] = (mode, sha, path)
    return out


def git_common_dir(root: Path) -> Path | None:
    out = _git(root, "rev-parse", "--git-common-dir")
    if out is None:
        return None
    p = Path(out.decode().strip())
    return p if p.is_absolute() else (root / p).resolve()


# --- the cache (git directory; a reader that cannot write keeps it in memory) ---------

def _now() -> str:
    return _dt.datetime.now().astimezone().isoformat(timespec="seconds")


class Cache:
    """Verdicts keyed by version, thresholds and both blobs; first-seen stamps per blob
    (`ref`: on the integration ref, `branch`: on an open branch). Writes merge with what
    is on disk under a lock, so two writers lose nothing."""

    def __init__(self, root: Path):
        self.dir = git_common_dir(root)
        self.data: dict = {"verdicts": {}, "seen": {}, "seeded": {}}
        self._read()

    @property
    def path(self) -> Path | None:
        return self.dir / CACHE_FILE if self.dir else None

    def _read(self) -> None:
        if self.path is None:
            return
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        if isinstance(data, dict):
            for k in self.data:
                if isinstance(data.get(k), dict):
                    self.data[k] = data[k]

    @staticmethod
    def key(before: str | None, after: str | None) -> str:
        return f"{VERDICT_VERSION}:{MIN_CHANGED_PIXELS}:{CHANNEL_TOLERANCE}:{before}:{after}"

    def verdict(self, before: str | None, after: str | None) -> dict | None:
        return self.data["verdicts"].get(self.key(before, after))

    def put_verdict(self, before: str | None, after: str | None, v: dict) -> None:
        self.data["verdicts"][self.key(before, after)] = v

    def seen(self, blob: str, where: str) -> str | None:
        return (self.data["seen"].get(blob) or {}).get(where)

    def stamp(self, blob: str, where: str, when: str) -> None:
        rec = self.data["seen"].setdefault(blob, {})
        if where not in rec or when < rec[where]:
            rec[where] = when

    def save(self) -> bool:
        if self.path is None:
            return False
        lock = None
        try:
            if fcntl is not None:
                lock = open(self.dir / (CACHE_FILE + ".lock"), "a")
                fcntl.flock(lock, fcntl.LOCK_EX)
            disk = Cache.__new__(Cache)
            disk.dir, disk.data = self.dir, {"verdicts": {}, "seen": {}, "seeded": {}}
            disk._read()
            disk.data["verdicts"].update(self.data["verdicts"])
            disk.data["seeded"].update(self.data["seeded"])
            for blob, rec in self.data["seen"].items():
                for where, when in rec.items():
                    disk.stamp(blob, where, when)
            fd, tmp = tempfile.mkstemp(dir=self.dir, prefix=".ui-evidence-")
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(disk.data, fh)
            os.replace(tmp, self.path)
            self.data = disk.data
            return True
        except OSError:
            return False
        finally:
            if lock is not None:
                lock.close()


def _commit_dates(root: Path, ref: str) -> dict[str, str]:
    """{path: ISO date of the newest first-parent commit that added or changed it} under
    the evidence directory — the seed for blobs nobody saw arrive."""
    out = _git(root, "log", "--first-parent", "-m", "--no-renames", "--diff-filter=AM", "-z",
               "--name-only", "--format=%x00%cI", ref, "--", EVIDENCE_DIR)
    dates: dict[str, str] = {}
    if out is None:
        return dates
    when = ""
    for field in out.decode("utf-8", "surrogateescape").split("\0"):
        field = field.strip("\n")
        if not field:
            continue
        if re.match(r"^\d{4}-\d{2}-\d{2}T", field):
            when = field
            continue
        dates.setdefault(field, when)
    return dates


def _verdicts(root: Path, cache: Cache, pairs: list[dict]) -> None:
    """Fill each pair's `verdict`, decoding only what the cache does not know."""
    todo = [p for p in pairs if cache.verdict(p["before_blob"], p["after_blob"]) is None]
    try:
        data = blobs(root, [s for p in todo for s in (p["before_blob"], p["after_blob"]) if s],
                     strict=True)
    except GitFailed:
        # a failed read says nothing about the images: shown, unmeasured, and not cached
        for p in pairs:
            p["verdict"] = cache.verdict(p["before_blob"], p["after_blob"]) or {
                "visible": True, "measured": False, "changed_px": None, "w": None, "h": None,
                "bbox": None, "reason": "could not read"}
        return
    for n, p in enumerate(todo, 1):
        b = data.get(p["before_blob"]) if p["before_blob"] else None
        a = data.get(p["after_blob"]) if p["after_blob"] else None
        if (p["before_blob"] and b is None) or (p["after_blob"] and a is None):
            v = {"visible": True, "measured": False, "changed_px": None, "w": None, "h": None,
                 "bbox": None, "reason": "too large to read"}
        else:
            v = verdict(b, a)
        cache.put_verdict(p["before_blob"], p["after_blob"], v)
        if n % SAVE_EVERY == 0:
            cache.save()
    for p in pairs:
        p["verdict"] = cache.verdict(p["before_blob"], p["after_blob"])


def _void_blobs(root: Path, trees: list[str]) -> set[str]:
    out: set[str] = set()
    for t in trees:
        try:
            out |= {sha for _m, sha, path in tree_entries(root, t, VOID_DIR) if IMAGE_RE.search(path)}
        except GitFailed:
            continue
    return out


def _listing(root: Path, tree: str, cache: Cache, where: str, *, exclude: set[str] = frozenset(),
             seed_key: str | None = None) -> list[dict]:
    """Pairs at `tree` (a commit-ish) with their first-seen stamps. The first listing under
    `seed_key` stamps unknown blobs with their commit date, later ones with now."""
    entries = tree_entries(root, tree)
    void = _void_blobs(root, [tree])
    rows: list[dict] = []
    for (d, rest), pair in sorted(pairs_at(entries).items()):
        after, before = pair["after"], pair["before"]
        key = (after or before)[1]
        if key in exclude or key in void or (before and before[1] in void):
            continue
        rows.append({"story": d.rsplit("/", 1)[-1], "dir": d, "rest": rest,
                     "after": after[2] if after else None, "before": before[2] if before else None,
                     "after_blob": after[1] if after else None, "before_blob": before[1] if before else None,
                     "key_blob": key})
    seed_key = f"{where}:{seed_key or tree}"
    seeded = cache.data["seeded"].get(seed_key)
    dates = None
    for r in rows:
        if cache.seen(r["key_blob"], where) is None:
            if not seeded:
                if dates is None:
                    dates = _commit_dates(root, tree)
                when = dates.get(r["after"] or r["before"]) or _now()
            else:
                when = _now()
            cache.stamp(r["key_blob"], where, when)
        r["seen"] = cache.seen(r["key_blob"], where)
        r["day"] = r["seen"][:10]
    cache.data["seeded"][seed_key] = True
    _verdicts(root, cache, rows)
    return [r for r in rows if r["verdict"]["visible"]]


def integration_ref(root: Path) -> str:
    try:
        import tower  # noqa: PLC0415 — one owner of "the integration ref"
        ref = tower.integration_ref(root)
    except Exception:  # noqa: BLE001 — tower may be absent; HEAD then
        ref = None
    return ref or "HEAD"


def changes(root: Path, ref: str | None = None, days: int = 7, cache: Cache | None = None) -> list[dict]:
    """Visible pairs on the integration ref first seen in the last `days` days, newest first."""
    cache = cache or Cache(root)
    ref = ref or integration_ref(root)
    rows = _listing(root, ref, cache, "ref", seed_key="integration")
    cutoff = (_dt.date.today() - _dt.timedelta(days=days)).isoformat()
    cache.save()
    return sorted((r for r in rows if r["day"] >= cutoff), key=lambda r: (r["seen"], r["story"]), reverse=True)


def in_progress(root: Path, ref: str | None, branches: list[str], cache: Cache | None = None) -> list[dict]:
    """Visible pairs of open branches whose blob is not on the integration ref yet."""
    cache = cache or Cache(root)
    ref = ref or integration_ref(root)
    try:
        on_ref = {sha for _m, sha, _p in tree_entries(root, ref)}
    except GitFailed:
        on_ref = set()
    out: list[dict] = []
    for br in branches:
        try:
            rows = _listing(root, br, cache, "branch", exclude=on_ref, seed_key=br)
        except GitFailed:
            continue
        for r in rows:
            r["branch"] = br
        out += rows
    cache.save()
    return sorted(out, key=lambda r: (r["branch"], r["story"], r["rest"]))


# --- the steward's line --------------------------------------------------------------

def _told_path(root: Path) -> Path | None:
    d = git_common_dir(root)
    return d / TOLD_FILE if d else None


def today_line(root: Path, branches: list[str], url: str, *, mark: bool = False) -> str:
    """One line for the owner, or "" — at most once a day. It counts the visible changes
    first seen since the last told line, merged and in progress; marking happens only
    after a line was produced, so an untold change carries over."""
    p = _told_path(root)
    last = ""
    if p is not None:
        try:
            last = p.read_text(encoding="utf-8").strip()
        except OSError:
            last = ""
    now = _now()
    if last[:10] == now[:10]:
        return ""
    cache = Cache(root)
    merged = [r for r in changes(root, None, 3650, cache) if r["seen"] > last]
    open_ = [r for r in in_progress(root, None, branches, cache) if r["seen"] > last]
    n = len(merged) + len(open_)
    if not n:
        return ""
    line = f"{n} screens changed ({len(merged)} merged, {len(open_)} in progress): {url}"
    if mark:
        mark_told(root, now)
    return line


def mark_told(root: Path, when: str | None = None) -> None:
    """Remember that the owner was told (the CLI calls it only after the line is out)."""
    p = _told_path(root)
    if p is None:
        return
    try:
        p.write_text((when or _now()) + "\n", encoding="utf-8")
    except OSError:
        pass


# --- the D8 gate ---------------------------------------------------------------------

def _strict_config(root: Path, tree: str | None) -> dict | None:
    """The config at `tree` (None: the work tree at `root`), read strictly: malformed
    raises ValueError with a message that does not repeat the file's path."""
    import testing_config  # noqa: PLC0415

    if tree is None:
        try:
            return testing_config.load(root)
        except testing_config.ConfigError as exc:
            raise ValueError(str(exc).removeprefix(f"{CONFIG}: ")) from None
    raw = _git(root, "show", f"{tree}:{CONFIG}")
    if raw is None:
        return None
    return testing_config.parse(json.loads(raw.decode("utf-8")))


def _main_checkout(root: Path) -> Path | None:
    """The main work tree when `root` is a linked worktree (a train staging or a worker
    worktree): the parent of the common git directory. None in the main checkout, for a
    bare common directory, for a common directory not named `.git` (a submodule,
    `--separate-git-dir`: there the file must be tracked), or when git cannot say."""
    common = _git(root, "rev-parse", "--git-common-dir")
    if common is None:
        return None
    path = Path(common.decode("utf-8", "surrogateescape").strip())
    path = (path if path.is_absolute() else root / path).resolve()
    if path.name != ".git" or not path.parent.is_dir():
        return None
    if (_git(root, "config", "--file", str(path / "config"), "--bool", "core.bare") or b"").strip() == b"true":
        return None
    main = path.parent
    return None if main == root.resolve() else main


def _untracked_in(main: Path) -> bool:
    """`testing.local.json` exists in the main checkout and git does not track it there.
    The location variables a hook sets would point git at the linked worktree: dropped."""
    if not (main / CONFIG).exists():
        return False
    env = {k: v for k, v in os.environ.items()
           if k not in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR")}
    try:
        r = subprocess.run(["git", "-C", str(main), "--no-optional-locks", "ls-files", "--error-unmatch",
                            "--", CONFIG], capture_output=True, timeout=120, env=env)
    except (OSError, subprocess.TimeoutExpired):
        return True  # unknown: read it (a union only arms more)
    return r.returncode != 0


def _raw_ui(root: Path, tree: str) -> list[str] | None:
    """`areas.ui` of a config at `tree` that is JSON but fails `parse()`: a list of
    non-empty strings, else None."""
    raw = _git(root, "show", f"{tree}:{CONFIG}")
    try:
        data = json.loads(raw.decode("utf-8")) if raw is not None else None
    except ValueError:
        return None
    areas = data.get("areas") if isinstance(data, dict) else None
    ui = areas.get("ui") if isinstance(areas, dict) else None
    if isinstance(ui, list) and all(isinstance(g, str) and g.strip() for g in ui):
        return ui
    return None


def _tip_reads(root: Path, tip: str) -> bool:
    """The tip has the file and it reads cleanly."""
    if _git(root, "cat-file", "-e", f"{tip}:{CONFIG}") is None:
        return False
    try:
        _strict_config(root, tip)
    except ValueError:
        return False
    return True


def ui_globs_at(root: Path, trees: list[str]) -> tuple[list[str], bool, list[str]]:
    """(the UI globs, whether UI was declared, notes): the union of `areas.ui` over the
    work tree's `testing.local.json`, in a linked worktree (the train's staging, a
    worker's) the main checkout's untracked one, and the trees — `trees` is `[base, tip]`
    or `[tip]` — plus the design-contract `paths` of the trees. A union only arms more,
    never less. A tracked file in the main checkout is not read: base, tip and this work
    tree carry it, and that checkout's branch, age or WIP edits must not count.
    Read strictly: a malformed file in a work tree or the tip raises (a finding, never
    silence). A base (by position) that cannot be read is excused, with a note, only when
    the tip has the file and it reads cleanly — a branch that repairs main's config could
    never merge otherwise; the base's raw `areas.ui` still counts when it is JSON."""
    import check_ui  # noqa: PLC0415 — check_ui imports check_review at its top

    globs: list[str] = []
    declared = False
    notes: list[str] = []
    sources: list[tuple[Path, str | None, str, bool]] = [(root, None, "in the work tree", False)]
    main = _main_checkout(root)
    if main is not None and _untracked_in(main):
        sources.append((main, None, "in the main checkout", False))
    sources += [(root, t, f"at {t}", i == 0 and len(trees) > 1) for i, t in enumerate(trees)]
    for where, tree, label, is_base in sources:
        try:
            cfg = _strict_config(where, tree)
        except ValueError as exc:  # json, ConfigError
            if not (is_base and tree is not None and _tip_reads(root, trees[-1])):
                raise ValueError(f"{CONFIG} {label}: {exc}") from None
            notes.append(f"{CONFIG} at the base ({tree[:12]}) cannot be read ({exc}); the tip's reads "
                         f"cleanly and counts — the branch repairs it")
            cfg = None
            raw_ui = _raw_ui(root, tree)
            if raw_ui is not None:
                declared = True
                globs += raw_ui
        if cfg is not None and "ui" in cfg["areas"]:
            declared = True
            globs += cfg["areas"]["ui"]
        if tree is None:
            continue
        for reg in check_ui.registries(root, ref=tree):
            if reg["paths"]:
                declared = True
                globs += reg["paths"]
    return sorted(set(globs)), declared, notes


def legs(root: Path, base: str, tip: str = "HEAD") -> list[tuple[str, str, str]]:
    """[(from, to, label)] of the pushed range. Invariant: every leg starts at `base` or at
    a commit that descends from it. So the range is split only when its first-parent chain
    is rooted at `base` (the oldest commit's first parent is `base`, each later one's is the
    commit before it), as on a `train.py` staging branch: each `train: merge` commit is then
    judged alone on `M^1..M`, runs of other commits form one leg each. Otherwise (no train
    merge, a branch that forked before main moved, `base` not an ancestor, a root commit)
    the whole push is one leg `(base, tip)`, so main's pairs and `n/a` lines never count."""
    base = _must(_git(root, "rev-parse", "--verify", "--end-of-options", f"{base}^{{commit}}"),
                 "git rev-parse base").decode().strip()
    out = _must(_git(root, "log", "--first-parent", "--reverse", "--format=%H%x01%P%x01%s%x00",
                     f"{base}..{tip}"), "git log")
    commits: list[tuple[str, str, bool]] = []
    for rec in out.decode("utf-8", "surrogateescape").split("\0"):
        rec = rec.strip("\n")
        if not rec:
            continue
        sha, parents_s, subject = (rec.split("\x01", 2) + ["", ""])[:3]
        parents = parents_s.split()
        # only a real merge commit on the first-parent line, written by the train
        train = len(parents) >= 2 and bool(_TRAIN_MERGE.match(subject))
        commits.append((sha, parents[0] if parents else "", train))
    if not commits:
        return []
    rooted = all(parent == (commits[i - 1][0] if i else base) for i, (_s, parent, _t) in enumerate(commits))
    if not rooted or not any(train for _s, _p, train in commits):
        return [(base, tip, "this push")]
    result: list[tuple[str, str, str]] = []
    run_from: str | None = None
    run_to: str | None = None
    for sha, parent, train in commits:
        if train:
            if run_to:
                result.append((run_from, run_to, "this push"))
                run_from = run_to = None
            result.append((parent, sha, f"train merge {sha[:10]}"))
        else:
            run_from = run_from or parent
            run_to = sha
    if run_to:
        result.append((run_from, run_to, "this push"))
    return result


def _changed(root: Path, a: str, b: str) -> list[str]:
    out = _must(_git(root, "diff", "--name-only", "--no-renames", "-z", a, b), "git diff")
    return [p for p in out.decode("utf-8", "surrogateescape").split("\0") if p]


def _show(root: Path, tree: str, rel: str) -> str | None:
    out = _git(root, "show", f"{tree}:{rel}")
    return None if out is None else out.decode("utf-8", "replace")


def _has_reasoned_na(text: str) -> bool:
    return any(re.search(r"\w", m.group("reason") or "") for m in _NA_LINE.finditer(text))


def _qualifying_pairs(root: Path, tip_entries, dirs: list[str] | None, base_blobs: set[str],
                      void: set[str], allow_identical: bool) -> tuple[bool, list[str]]:
    """(a pair qualifies, why the others do not) in `dirs` (None: anywhere)."""
    pairs = pairs_at(tip_entries)
    # VOID is one image under several names in one story: another story's AFTER may
    # well be this story's BEFORE
    blob_keys: dict[tuple[str, str], set[tuple[str, str]]] = {}
    for key, pair in pairs.items():
        for side in ("before", "after"):
            if pair[side]:
                blob_keys.setdefault((key[0], pair[side][1]), set()).add(key)
    data = blobs(root, [p[s][1] for p in pairs.values() for s in ("before", "after") if p[s]],
                 limit=64 * 1024 * 1024)
    why: list[str] = []
    for (d, rest), pair in sorted(pairs.items()):
        if dirs is not None and d not in dirs:
            continue
        b, a = pair["before"], pair["after"]
        name = f"{d}/…-{rest}"
        if not (a and b):
            why.append(f"{name}: no {'after' if b else 'before'} image")
            continue
        if a[0] not in REGULAR_MODES or b[0] not in REGULAR_MODES:
            why.append(f"{name}: not a regular file (symlink or submodule)")
            continue
        if a[1] in void or b[1] in void:
            why.append(f"{name}: a known void state ({VOID_DIR}/)")
            continue
        if a[1] in base_blobs:
            why.append(f"{name}: the after image is not new in this push")
            continue
        if len(blob_keys[(d, a[1])]) > 1 or len(blob_keys[(d, b[1])]) > 1:
            why.append(f"{name}: VOID — one image under several pair names")
            continue
        problem = structure_problem(data.get(a[1], b"")) or structure_problem(data.get(b[1], b""))
        if problem:
            why.append(f"{name}: {problem}")
            continue
        if a[1] == b[1] and not allow_identical:
            why.append(f"{name}: before and after are identical — nobody reviews that here; "
                       f"add `ui-check: n/a — <reason>` if the change is not visible")
            continue
        return True, []
    return False, why


def _plan_tier(text: str) -> int:
    from check_review import plan_tier  # noqa: PLC0415

    return plan_tier(text) or 0


def d8_findings(root: Path, base: str, tip: str = "HEAD") -> tuple[list[str], list[str]]:
    """(findings, notes) of DoD D8 on the pushed range `base..tip`, read from git trees
    (what counts as UI also from the work trees' config, see `ui_globs_at`).
    Each finding is a presence finding: the caller makes it hard on the merge push."""
    import check_review  # noqa: PLC0415
    import check_ui  # noqa: PLC0415
    from process_git import path_matches  # noqa: PLC0415

    findings: list[str] = []
    try:
        globs, declared, notes = ui_globs_at(root, [base, tip])
    except ValueError as exc:
        return [f"D8: cannot read what is UI — {exc}"], []
    if not declared:
        return [], [*notes, "D8 unarmed: no UI declared (`areas.ui` in testing.local.json, or a design "
                            "contract's `paths`); `\"ui\": []` says there is none"]
    if not globs:
        return [], notes
    try:
        leg_list = legs(root, base, tip)
        for frm, to, label in leg_list:
            findings += _leg_findings(root, frm, to, label, globs, check_review, check_ui, path_matches)
    except GitFailed as exc:
        return [f"D8: cannot read the pushed range ({exc}) — unknown is no pass"], notes
    return findings, notes


def _leg_findings(root, frm, to, label, globs, check_review, check_ui, path_matches) -> list[str]:
    paths = _changed(root, frm, to)
    ui = [p for p in paths if not check_ui._is_non_ui_path(p) and any(path_matches(g, p) for g in globs)]
    if not ui:
        return []
    regs = {r["surface"]: r for t in (frm, to) for r in check_ui.registries(root, ref=t)}
    base_blobs = {sha for _m, sha, _p in tree_entries(root, frm, None)}
    tip_entries = tree_entries(root, to)
    void = _void_blobs(root, [frm, to])
    shown = ", ".join(f"`{p}`" for p in ui[:5]) + (" …" if len(ui) > 5 else "")
    owing: list[tuple[str, str, int]] = []
    exempt = 0
    for rel, (status, src) in sorted(check_review.plan_moves(root, frm, to).items()):
        if not check_review._judged_plan_path(rel):
            continue
        if rel.startswith(check_review.PLANS_ARCHIVE + "/") and src and src.startswith(check_review.PLANS_ARCHIVE + "/"):
            continue  # history edited in place reopens nothing
        raw = _show(root, to, rel)
        if raw is None:
            continue
        text = check_ui._readable(raw)
        blocks, opt_outs = check_ui.parse_blocks(text)
        contracts = check_ui.declared_contracts(text, list(regs.values()))
        if opt_outs and not blocks and not contracts and any(re.search(r"\w", r) for _l, r in opt_outs):
            # an exemption counts only when this push wrote it
            old = None if status == "A" else _show(root, frm, src or rel)
            old_na = bool(old) and bool(check_ui.parse_blocks(check_ui._readable(old))[1])
            if not old_na:
                exempt += 1
            continue  # a stale n/a: the plan is not this push's, the planless rule decides
        owing.append((rel, raw, _plan_tier(raw)))
    out: list[str] = []
    for rel, raw, tier in owing:
        dirs = [f"{EVIDENCE_DIR}/{s}" for s in plan_slugs(rel)]
        ok, why = _qualifying_pairs(root, tip_entries, dirs, base_blobs, void, allow_identical=tier >= 2)
        if not ok:
            out.append(f"D8 ({label}): `{rel}` changes UI ({shown}) without a fresh before/after pair in "
                       f"`{dirs[0]}/` (`before-<story>-<viewport>-<theme>.png` and `after-…`)"
                       + (f" — {'; '.join(why[:3])}" if why else "")
                       + "; or write `ui-check: n/a — <reason>` in the plan if its UI is only carried along")
    if owing or exempt:
        return out
    ok, why = _qualifying_pairs(root, tip_entries, None, base_blobs, void, allow_identical=False)
    if ok:
        return out
    log = _git(root, "log", "--format=%B%x00", f"{frm}..{to}") or b""
    if _has_reasoned_na(log.decode("utf-8", "replace")):
        return out
    out.append(f"D8 ({label}): UI changed ({shown}) without a fresh before/after pair — add one under "
               f"`{EVIDENCE_DIR}/<branch-leaf>/` (`before-<story>-<viewport>-<theme>.png` and `after-…`)"
               + (f" — {'; '.join(why[:3])}" if why else "")
               + ", or a commit line `ui-check: n/a — <reason>` if nothing visible changed")
    return out


def gate(root: Path) -> tuple[list[str], list[str]]:
    """D8 for HEAD against its integration fork point: (findings, notes)."""
    import check_review  # noqa: PLC0415

    try:
        base = check_review.merge_base(root)
    except check_review.GitReadError as exc:
        return [f"D8: cannot bound the pushed range: {exc}"], []
    if base is None:
        try:
            forkless = check_review.forkless_refs(root)
        except check_review.GitUnavailable:
            return [], []
        if forkless:
            return [f"D8: no fork point with {', '.join(forkless)} — the pushed range is unknown, "
                    f"and unknown is no pass"], []
        return [], []  # on the integration ref, nothing ahead, or no integration ref at all
    return d8_findings(root, base)


# --- CLI ------------------------------------------------------------------------------

def _worktree_branches(root: Path) -> list[str]:
    out = _git(root, "worktree", "list", "--porcelain") or b""
    found = [ln[len("branch refs/heads/"):] for ln in out.decode("utf-8", "replace").splitlines()
             if ln.startswith("branch refs/heads/")]
    ref = integration_ref(root)
    return [b for b in found if b not in (ref, ref.split("/", 1)[-1])]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="UI evidence: the D8 gate and the owner's daily line")
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("check", help="D8 for this branch (findings are hard here)")
    c.add_argument("--base")
    t = sub.add_parser("today", help="one line for the owner, at most once a day")
    t.add_argument("--mark", action="store_true", help="remember that the line was sent")
    t.add_argument("--url", default="http://127.0.0.1:8765/")
    ap.add_argument("--root", default=".")
    a = ap.parse_args(argv)
    root = Path(a.root).resolve()
    if a.cmd == "today":
        line = today_line(root, _worktree_branches(root), a.url)
        if line:
            if sys.stdout is None:  # no stdout at all: print() would drop the line silently
                return 1
            sys.stdout.write(line + "\n")
            sys.stdout.flush()
            if a.mark:  # only once the line is out: a failed print leaves it untold (U4)
                mark_told(root)
        return 0
    if a.base:
        findings, notes = d8_findings(root, a.base)
    else:
        findings, notes = gate(root)
    try:
        import check_review  # noqa: PLC0415
        base = a.base or check_review.merge_base(root)
        globs, declared, _notes = ui_globs_at(root, [t for t in (base, "HEAD") if t])
    except Exception as exc:  # noqa: BLE001
        print(f"D8: cannot read what is UI — {exc}")
        return 1
    print(f"D8: armed ({len(globs)} globs)" if globs else
          "D8: no UI in this repository" if declared else "D8 unarmed: no UI declared")
    for n in notes:
        print(f"note: {n}")
    for f in findings:
        print(f"FAILED: {f}")
    return 1 if findings else 0


if __name__ == "__main__":
    raise SystemExit(main())
