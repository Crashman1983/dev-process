"""Time `train.py plan --json` on a synthetic large repo (#398, v2.91 M0).

uv run python tools/bench_train_plan.py --branches 600 --runs 3
uv run python tools/bench_train_plan.py --branches 600 --source <dir with copier.yml + template/>
uv run python tools/bench_train_plan.py --branches 120 --stale-ahead 200
uv run python tools/bench_train_plan.py --branches 120 --report-arm 30

Renders the template (default: this repo's working tree), then builds a
project history like a busy downstream clone: `--plans` main commits, each
adding one plan (most archived) and a journal shard with REVIEW passes;
`--branches` local branches, one in twelve ahead of main with its own
archived plan and a REVIEW pass, the rest merged; dispatch records for the
ahead branches and for stale merged ones; and a bare origin carrying main.
`--stale-ahead N` adds N branches ahead of main that cannot board (#426): own
commits with an active plan, no archived plan, no report.
`--report-arm N` adds N reviewed branches with reports and one held branch.
Prints JSON: the seconds of each `plan --json` run, their median, the
seconds of each section of `candidates()` (its profile line, median over the
runs), and how many candidates the plan saw and found eligible. The time is
the runner's; compare runs on one host, never against a fixed number.
"""
import argparse
import json
import os
import random
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import copier

ROOT = Path(__file__).resolve().parents[1]
ENV = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
       "GIT_COMMITTER_EMAIL": "t@t", "GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "commit.gpgsign",
       "GIT_CONFIG_VALUE_0": "false"}
REVIEW = "REVIEW work={work} tier=2 reviewer=fresh model=cross independence=bundle,non-implementing"


def render(source: Path, work: Path) -> Path:
    """The template rendered from a git-free snapshot (as tests/conftest.py does):
    copier copies the tree as it is, not the last release tag."""
    snap = work / "source"
    snap.mkdir()
    shutil.copy2(source / "copier.yml", snap / "copier.yml")
    shutil.copytree(source / "template", snap / "template",
                    ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    project = work / "project"
    modules = dict.fromkeys(("speckit", "doc_drift_gate", "arch_onboarding", "feature_registry",
                             "github_issues", "git_hooks", "sbom", "telemetry", "design_contracts",
                             "sim_pool", "tower_ui", "optimization", "inventories"), False)
    data = {"project_name": "d", "harnesses": {"claude": True, "copilot": False, "agents_md": False},
            "modules": modules, "ci": {"github": True}}
    copier.run_copy(str(snap), str(project), data=data, defaults=True, unsafe=True, quiet=True)
    return project


def _blob(data: str) -> str:
    return f"data {len(data.encode())}\n{data}\n"


class Builder:
    def __init__(self, root: Path, *, branches: int, plans: int, stale: int = 0, report_arm: int = 0):
        self.root = root
        self.ahead = max(1, round(branches / 12))
        self.merged = branches - self.ahead
        self.stale = stale
        self.report_arm = report_arm
        self.plans = plans
        self.archived = round(plans * 230 / 250)
        self.t0 = int(time.time()) - 200 * 86400
        random.seed(398)

    def git(self, *args: str, inp: bytes | None = None) -> str:
        r = subprocess.run(["git", "-C", str(self.root), *args], input=inp, capture_output=True, env=ENV)
        if r.returncode:
            raise SystemExit(f"git {' '.join(args[:3])}: {r.stderr.decode()}")
        return r.stdout.decode().strip()

    def fast_import(self, stream: list[str], marks: Path | None = None) -> dict[int, str]:
        argv = ["fast-import", "--quiet", "--force"] + ([f"--export-marks={marks}"] if marks else [])
        self.git(*argv, inp="".join(stream).encode())
        if marks is None:
            return {}
        return {int(m[1:]): s for m, s in (line.split() for line in marks.read_text().splitlines())}

    def day(self, k: int) -> str:
        return time.strftime("%Y-%m-%d", time.gmtime(self.t0 + k * 3600 * 18))

    def build(self) -> None:
        self.git("init", "-q", "-b", "main")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "base")
        chain = self._main_history()
        self._merged_branches(chain)
        self._ahead_branches(chain)
        self._stale_branches(chain)
        if self.report_arm:
            self._report_branches(chain)
        self._dispatch_records()
        origin = self.root.parent / "origin.git"
        subprocess.run(["git", "init", "-q", "--bare", str(origin)], check=True, env=ENV)
        self.git("remote", "add", "origin", str(origin))
        self.git("push", "-q", "origin", "main")
        self.git("fetch", "-q", "origin")
        self.git("checkout", "-q", "-f", "main")
        self.git("reset", "-q", "--hard", "main")
        for branch in self._report_names():
            self._report(branch, "review-pass")
        if self.report_arm:
            self._report("held-1", "blocked", "--note", "benchmark hold")

    def _report_names(self) -> list[str]:
        return [f"rep-{n}" for n in range(1, self.report_arm + 1)]

    def _report(self, branch: str, state: str, *args: str) -> None:
        result = subprocess.run([sys.executable, "scripts/process/report.py", state, "--worker", branch, *args],
                                cwd=self.root, env=ENV, capture_output=True, text=True)
        if result.returncode:
            raise SystemExit(f"report.py {state} --worker {branch}: {result.stderr}")

    def _report_branches(self, chain: list[str]) -> None:
        """Report candidates and a held branch fork independently from the main tip."""
        base = chain[-1]
        now = int(time.time())
        stream = []
        for mark, branch in enumerate([*self._report_names(), "held-1"], start=1):
            name = branch.replace("-", "_")
            stream.append(f"commit refs/heads/{branch}\nmark :{mark}\ncommitter t <t@t> {now} +0000\n"
                          + _blob(f"feat: {branch}") + f"from {base}\n"
                          + f"M 100644 inline src/{name}.py\n" + _blob(f"VALUE = {mark}\n") + "\n")
        heads = self.fast_import(stream, self.root.parent / "marks_report")
        attest = []
        for mark, branch in enumerate(self._report_names(), start=1):
            head = heads[mark]
            fields = f" verdict=pass round=1 base={base} head={head}\n"
            lines = REVIEW.format(work=branch) + fields
            if mark == 1:  # exercise the lazy plan lookup for the plan named 1-feat-1 on main
                lines += REVIEW.format(work="1-feat-1-plan") + fields
            attest.append(f"commit refs/heads/{branch}\ncommitter t <t@t> {now} +0000\n"
                          + _blob(f"docs: attest {branch}") + f"from {head}\n"
                          + f"M 100644 inline .process-work/journal/{self.day(300)}-{branch}.md\n"
                          + _blob(lines) + "\n")
        self.fast_import(attest)

    def check_report_arm(self, result: dict) -> None:
        rows = {row["branch"]: row for row in result["candidates"]}
        boarded = {branch for branch, row in rows.items()
                   if row["eligible"] and (row["by"] or "").startswith("worker report review-pass")}
        expected = set(self._report_names())
        if boarded != expected:
            print(f"report-arm fixture: expected {sorted(expected)}, boarded {sorted(boarded)}", file=sys.stderr)
            for branch in sorted(expected - boarded):
                print(rows.get(branch, branch), file=sys.stderr)
            raise SystemExit(2)
        head = self.git("rev-parse", "--verify", "refs/heads/held-1")
        held = rows.get("held-1")
        if (not held or held["eligible"] or held["sha"] != head
                or not any("latest report `blocked`" in reason and "benchmark hold" in reason
                           for reason in held["reasons"])):
            print(f"report-arm fixture: held-1 at {head} did not retain its hold: {held}", file=sys.stderr)
            raise SystemExit(2)

    def _main_history(self) -> list[str]:
        """One commit per plan (code + plan), then one commit with a journal shard
        per plan, each REVIEW naming the plan's real base and head."""
        base0 = self.git("rev-parse", "HEAD")
        stream = []
        for k in range(1, self.plans + 1):
            slug = f"{k}-feat-{k}"
            where = ".process-work/plans/archive" if k <= self.archived else ".process-work/plans"
            plan = f"# {slug}\n\ntier: 2\nissue: #{k}\n\n## Decisions\n\n- none\n\n## Steps\n\n" + "- [x] step\n" * 20
            stream.append(f"commit refs/heads/main\nmark :{k}\ncommitter t <t@t> {self.t0 + k * 3600} +0000\n"
                          + _blob(f"feat: {slug} (#{k})") + (f"from {base0}\n" if k == 1 else "")
                          + f"M 100644 inline src/mod_{k}.py\n" + _blob(f"VALUE_{k} = {k}\n" * 30)
                          + f"M 100644 inline {where}/{self.day(k)}-{slug}.md\n" + _blob(plan) + "\n")
        sha = {0: base0, **self.fast_import(stream, self.root.parent / "marks_main")}
        stream = [f"commit refs/heads/main\nmark :999999\ncommitter t <t@t> {self.t0 + 300 * 3600} +0000\n"
                  + _blob("docs: journal") + f"from {sha[self.plans]}\n"]
        for k in range(1, self.plans + 1):
            lines = [f"# Journal {self.day(k)}\n", "Some notes about the day. " * 10 + "\n",
                     REVIEW.format(work=f"{k}-feat-{k}") + f" verdict=pass round=1 base={sha[k - 1]} head={sha[k]}\n"]
            if k % 3 == 0:
                lines.append(REVIEW.format(work=k) + f" verdict=block round=1 base={sha[k - 1]} head={sha[k]}\n")
            stream.append(f"M 100644 inline .process-work/journal/{self.day(k)}-s{k}.md\n" + _blob("".join(lines)))
        self.fast_import(stream + ["\n"])
        return [sha[k] for k in range(self.plans + 1)] + [self.git("rev-parse", "main")]

    def _merged_branches(self, chain: list[str]) -> None:
        refs = "".join(f"create refs/heads/{n}-feature-x {random.choice(chain)}\n"
                       for n in range(1, self.merged + 1))
        self.git("update-ref", "--stdin", inp=refs.encode())

    def _ahead_names(self) -> list[str]:
        first = 1001 if self.merged < 1001 else self.merged + 1
        return [f"{first + i}-feature-x" for i in range(self.ahead)]

    def _ahead_branches(self, chain: list[str]) -> None:
        """One commit with code and the branch's archived plan; every other branch
        carries a headless pass in that commit, the rest a second commit with a
        pass naming the first commit as its head."""
        now = int(time.time())
        first, attest = [], []
        for i, b in enumerate(self._ahead_names()):
            n = int(b.split("-")[0])
            fork = random.choice(chain[-40:])
            mark = 20001 + 2 * i
            commit = (f"commit refs/heads/{b}\nmark :{mark}\ncommitter t <t@t> {now - 3600 * (i + 1)} +0000\n"
                      + _blob(f"feat: {b} (#{n})") + f"from {fork}\n"
                      + f"M 100644 inline src/feature_{n}.py\n" + _blob(f"F = {n}\n" * 40)
                      + f"M 100644 inline .process-work/plans/archive/2026-10-20-{b}.md\n"
                      + _blob(f"# {b}\n\ntier: 2\nissue: #{n}\n\n## Decisions\n\n- none\n"))
            if i % 2:
                commit += (f"M 100644 inline .process-work/journal/2026-10-20-{b}.md\n"
                           + _blob(REVIEW.format(work=b) + " verdict=pass round=1\n"))
            else:
                attest.append((b, mark, fork))
            first.append(commit + "\n")
        sha = self.fast_import(first, self.root.parent / "marks_ahead")
        # fast-import cannot put a mark's SHA into content: the attestations come second
        self.fast_import([
            f"commit refs/heads/{b}\ncommitter t <t@t> {now - 60} +0000\n" + _blob(f"chore: attest {b}")
            + f"from {sha[mark]}\nM 100644 inline .process-work/journal/2026-10-21-{b}.md\n"
            + _blob(REVIEW.format(work=b) + f" verdict=pass round=1 base={fork} head={sha[mark]}\n") + "\n"
            for b, mark, fork in attest])

    def _stale_names(self) -> list[str]:
        first = int(self._ahead_names()[-1].split("-")[0]) + 1
        return [f"{first + i}-stale-x" for i in range(self.stale)]

    def _stale_branches(self, chain: list[str]) -> None:
        """Branches that cannot board (#426): one commit with code and an active plan —
        no archived plan, no REVIEW pass, no report."""
        now = int(time.time())
        stream = []
        for i, b in enumerate(self._stale_names()):
            n = int(b.split("-")[0])
            stream.append(f"commit refs/heads/{b}\ncommitter t <t@t> {now - 86400 * (i + 2)} +0000\n"
                          + _blob(f"wip: {b}") + f"from {random.choice(chain[-40:])}\n"
                          + f"M 100644 inline src/stale_{n}.py\n" + _blob(f"S = {n}\n" * 40)
                          + f"M 100644 inline .process-work/plans/2026-10-22-{b}.md\n"
                          + _blob(f"# {b}\n\ntier: 2\nissue: #{n}\n\n## Decisions\n\n- none\n") + "\n")
        if stream:
            self.fast_import(stream)

    def _dispatch_records(self) -> None:
        records = Path(self.git("rev-parse", "--absolute-git-dir")) / "process-dispatch"
        records.mkdir(exist_ok=True)
        now = int(time.time())
        issues = {}
        for b in self._ahead_names():
            n = int(b.split("-")[0])
            rec = {"branch": b, "issue": n, "phase": "implement", "tier": 2, "model": "m", "effort": "high",
                   "remote": True, "started": now - 7200, "ts": "2026-11-04T10:00:00", "runner": "remote",
                   "plan_review": False}
            (records / f"{b}.json").write_text(json.dumps(rec, indent=2))
            issues[str(n)] = b
        for n in range(1, min(100, self.merged) + 1):  # stale records of merged branches
            b = f"{n}-feature-x"
            rec = {"branch": b, "issue": n, "phase": "implement", "tier": 2, "remote": True,
                   "started": now - 86400 * 30, "ts": "2026-10-01T10:00:00"}
            (records / f"{b}.json").write_text(json.dumps(rec, indent=2))
            issues[str(n)] = ""
        (records / "issues.json").write_text(json.dumps(issues, indent=2))


PROFILE_ENV = "PROCESS_TRAIN_PLAN_PROFILE"  # train.py's: `candidates()` then prints its section times


def _profile(stderr: str) -> dict:
    """The section times of `candidates()`, from its JSON line on stderr; {} without one."""
    for line in stderr.splitlines():
        if line.startswith("{") and "train_plan_profile" in line:
            return json.loads(line)["train_plan_profile"]
    return {}


def time_plan(builder: Builder, runs: int) -> tuple[list[float], dict, list[dict]]:
    seconds, result, profiles = [], {}, []
    for run in range(runs):
        start = time.perf_counter()
        r = subprocess.run([sys.executable, "scripts/process/train.py", "plan", "--json"], cwd=builder.root,
                           capture_output=True, text=True, env={**ENV, PROFILE_ENV: "1"})
        seconds.append(round(time.perf_counter() - start, 2))
        if r.returncode:
            raise SystemExit(f"train.py plan failed ({r.returncode}):\n{r.stdout}{r.stderr}")
        result = json.loads(r.stdout)
        if run == 0 and builder.report_arm:
            builder.check_report_arm(result)
        profiles.append(_profile(r.stderr))
    return seconds, result, profiles


def _median_sections(profiles: list[dict]) -> dict:
    """Each section's median over the runs, and the counts of the last run."""
    timed = [k for k, v in (profiles[0] if profiles else {}).items() if isinstance(v, float)]
    counts = {k: v for k, v in (profiles[-1] if profiles else {}).items() if isinstance(v, int)}
    return {**{k: round(statistics.median(p.get(k, 0.0) for p in profiles), 3) for k in timed}, **counts}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--branches", type=int, default=600, help="local branches besides main (default 600)")
    parser.add_argument("--plans", type=int, default=250, help="plans and journal shards on main (default 250)")
    parser.add_argument("--stale-ahead", type=int, default=0,
                        help="branches ahead of main that cannot board: an active plan, no archived plan, "
                             "no report (default 0)")
    parser.add_argument("--report-arm", type=int, default=0,
                        help="reviewed branches with reports, plus one hold when positive (default 0)")
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--source", type=Path, default=ROOT, help="a directory with copier.yml and template/")
    parser.add_argument("--workdir", type=Path, help="build here and keep it (default: a temporary directory)")
    args = parser.parse_args(argv)
    if args.branches < 2 or args.plans < 1 or args.runs < 1 or min(args.stale_ahead, args.report_arm) < 0:
        parser.error("--branches must be at least 2, --plans and --runs positive, "
                     "--stale-ahead and --report-arm non-negative")
    if args.workdir and args.workdir.exists() and any(args.workdir.iterdir()):
        parser.error(f"--workdir {args.workdir} is not empty: a kept build is not rebuilt; name a new directory")
    with tempfile.TemporaryDirectory() as temp:
        work = args.workdir or Path(temp)
        work.mkdir(parents=True, exist_ok=True)
        project = render(args.source.resolve(), work)
        builder = Builder(project, branches=args.branches, plans=args.plans, stale=args.stale_ahead,
                          report_arm=args.report_arm)
        builder.build()
        seconds, result, profiles = time_plan(builder, args.runs)
    cands = result.get("candidates") or []
    print(json.dumps({"branches": args.branches, "ahead": builder.ahead, "merged": builder.merged,
                      "stale_ahead": args.stale_ahead, "report_arm": args.report_arm,
                      "plans": args.plans, "seconds": seconds,
                      "median_seconds": statistics.median(seconds), "sections": _median_sections(profiles),
                      "candidates": len(cands), "eligible": sum(1 for c in cands if c.get("eligible"))},
                     indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
