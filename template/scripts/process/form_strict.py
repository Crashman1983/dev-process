#!/usr/bin/env python3
"""Check marked plans and review reports from a pinned Git comparison."""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path

sys.dont_write_bytecode = True
from attest_evidence import _regular_blob_at, plan_form_path, riding_report_path  # noqa: E402
from check_review import DATE_PREFIX, integration_refs, plan_stem, report_header  # noqa: E402
from form import Finding, contract_findings, form_findings, form_observation, required_marker  # noqa: E402
from gate_modes_core import base_ref  # noqa: E402
from process_git import fork_point, git_environment, git_out  # noqa: E402

RECEIPT_ENV = "PROCESS_FORM_GATE_RECEIPT"
NO_BASE = "none"


def mode_report(mode: str, base: str) -> str:
    return f"form-strict: mode={mode} base={base or NO_BASE}"


def comparison_base(root: Path, head: str, integration: str | None = None) -> str:
    """Resolve the unique merge base. Empty means the range cannot be judged."""
    if not head:
        return ""
    ref = integration or base_ref(root)
    if ref is None:
        ref = next((name for name in integration_refs(root)
                    if git_out(root, "rev-parse", "--verify", "-q", f"{name}^{{commit}}")), None)
    if ref is None:
        return ""
    try:
        return fork_point(root, ref, head)
    except (OSError, ValueError):
        return ""


def _git(root: Path, *args: str) -> bytes:
    return subprocess.run(["git", *args], cwd=root, env=git_environment(),
                          capture_output=True, check=True).stdout


def _changes(root: Path, base: str, head: str):
    """Both modes, blob IDs and paths from git diff --raw -z, following renames."""
    tokens = iter(_git(root, "diff", "--raw", "-z", "--no-abbrev", "--find-renames",
                       base, head, "--").rstrip(b"\0").split(b"\0"))
    for entry in tokens:
        if not entry:
            continue
        old_mode, new_mode, old_oid, new_oid, status = entry.removeprefix(b":").split()
        before = os.fsdecode(next(tokens, b""))
        after = os.fsdecode(next(tokens, b"")) if status.startswith((b"R", b"C")) else before
        if not before or not after:
            raise ValueError("unreadable path in git diff")
        yield (before, old_mode, old_oid), (after, new_mode, new_oid)


def _record(path: str) -> bool:
    return plan_form_path(path) or riding_report_path(path)


def _blob(root: Path, mode: bytes, oid: bytes, rel: str) -> bytes:
    if mode == b"000000" or not _record(rel):
        return b""
    if mode not in (b"100644", b"100755"):
        raise ValueError(f"{rel} is not a regular Git blob")
    return _git(root, "cat-file", "blob", oid.decode("ascii"))


def _work(rel: str, data: bytes) -> str | None:
    if plan_form_path(rel):
        return DATE_PREFIX.sub("", plan_stem(rel)) + "-plan"
    fields = report_header(data.decode("utf-8", errors="replace"), strict=True)
    work = next(iter(fields.get("work", [])), None)
    return f"{work}-plan" if work and fields.get("phase") == ["plan"] else work


def _show(root: Path, head: str, mode: str, rel: str, work: str | None, findings: list[str],
          *, once: bool = False) -> None:
    for finding in findings:
        rule, _, message = finding.removeprefix(f"{rel}: ").partition(": ")
        print(f"{rule}: {rel}: {message}")
    form_observation(root, entry="push", mode=mode, work=work, head=head or None,
                     eligible=True, findings=findings, rel=rel, once=once)


def check(root: Path, base: str, head: str, mode: str) -> int:
    if not head and not git_out(root, "rev-parse", "--verify", "-q", "HEAD"):
        print("form-strict: no commit to check")
        return 0
    if not base:
        rel = "<pushed tree>"
        finding = Finding("form.base-unavailable", rel, "no unique comparison base with the integration ref",
                          "fetch the integration ref and verify the pushed objects with git")
        _show(root, head, mode, rel, None, [str(finding)], once=mode == "shadow")
        return 1
    failed = False
    try:
        for (old, old_mode, old_oid), (rel, new_mode, new_oid) in _changes(root, base, head):
            if new_mode == b"000000" or not (_record(old) or _record(rel)):
                continue
            before = _blob(root, old_mode, old_oid, old)
            data = _blob(root, new_mode, new_oid, rel)
            marked = required_marker(rel, data)
            if marked:
                findings = form_findings(rel, data) + contract_findings(
                    rel, data, read=lambda path: _regular_blob_at(root, head, path))
            elif required_marker(old, before):
                findings = [str(Finding("form.marker-removed", rel, "required form marker removed",
                                        "restore the marker or archive the file with git mv"))]
            else:
                findings = []
            if findings:
                identity_path, identity_data = (rel, data) if marked else (old, before)
                _show(root, head, mode, rel, _work(identity_path, identity_data), findings)
                failed = True
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        rel = "<pushed tree>"
        finding = Finding("form.blob-unreadable", rel, str(exc),
                          "fetch the integration ref and verify the pushed objects with git")
        _show(root, head, mode, rel, None, [str(finding)])
        failed = True
    return int(failed)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", required=True)
    parser.add_argument("--head", required=True)
    parser.add_argument("--mode", choices=("shadow", "armed"), required=True)
    args = parser.parse_args()
    return check(Path(__file__).resolve().parents[2],
                 "" if args.base == NO_BASE else args.base, args.head, args.mode)


if __name__ == "__main__":
    sys.exit(main())
