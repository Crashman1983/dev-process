import hashlib
import subprocess
import sys
from pathlib import Path

import pytest

from _helpers import init_repo

JOURNAL = ".process-work/journal"
ARCHIVE = ".process-work/plans/archive"


def _run(root, env=None):
    return subprocess.run(
        [sys.executable, str(root / "scripts/process/check_review.py"), "."],
        cwd=root,
        capture_output=True,
        text=True,
        env=env,
    )


def _review(work="42", tier="2", reviewer="fresh", model="cross",
            independence="bundle,non-implementing", verdict="pass", rnd="1",
            artifact=None):
    line = (f"REVIEW work={work} tier={tier} reviewer={reviewer} model={model} "
            f"independence={independence} verdict={verdict} round={rnd}")
    if artifact:
        base, head, *legacy = artifact
        line += f" base={base} head={head}" + (f" diff={legacy[0]}" if legacy else "")
    return line


def _journal(root, *lines, name="2026-07-04.md"):
    d = root / JOURNAL
    d.mkdir(parents=True, exist_ok=True)
    (d / name).write_text("\n".join(lines) + "\n", encoding="utf-8")


def _archived_plan(root, name, body):
    d = root / ARCHIVE
    d.mkdir(parents=True, exist_ok=True)
    (d / name).write_text(body, encoding="utf-8")


def _git(root: Path, *args: str, text: bool = True):
    return subprocess.run(
        ["git", *args], cwd=root, capture_output=True, text=text, check=True
    )


def _init_git_repo(root: Path, *, work: str = "bound") -> tuple[str, str, str]:
    """A repo with one reviewed feature commit; returns (base, head, digest)."""
    init_repo(root)
    _git(root, "checkout", "-q", "-b", "feature")
    _archived_plan(root, f"2026-07-19-{work}.md", "# Plan\n\ntier: 2\n")
    (root / "payload.txt").write_text("reviewed\n", encoding="utf-8")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "feat: payload")
    base = _git(root, "merge-base", "main", "HEAD").stdout.strip()
    head = _git(root, "rev-parse", "HEAD").stdout.strip()
    raw = _git(root, "diff", "--binary", f"{base}...{head}", text=False).stdout
    digest = hashlib.sha256(raw).hexdigest()
    return base, head, digest


def test_seed_tree_passes(render, tmp_path):
    out = render(tmp_path, {"project_name": "demo"})
    r = _run(out)
    assert r.returncode == 0, r.stdout
    assert "review: OK" in r.stdout or "review: note:" in r.stdout


# --- grammar / enum hard ---

def test_malformed_missing_keys_hard(render, tmp_path):
    out = render(tmp_path, {"project_name": "demo"})
    _journal(out, "REVIEW work=1 tier=3 verdict=pass")
    r = _run(out)
    assert r.returncode == 1 and "malformed" in r.stdout


def test_bad_verdict_hard(render, tmp_path):
    out = render(tmp_path, {"project_name": "demo"})
    _journal(out, _review(verdict="maybe"))
    r = _run(out)
    assert r.returncode == 1 and "verdict" in r.stdout


def test_bad_independence_token_hard(render, tmp_path):
    out = render(tmp_path, {"project_name": "demo"})
    _journal(out, _review(independence="bundle,telepathy"))
    r = _run(out)
    assert r.returncode == 1 and "independence" in r.stdout


def test_nonnumeric_tier_hard(render, tmp_path):
    out = render(tmp_path, {"project_name": "demo"})
    _journal(out, _review(tier="high"))
    r = _run(out)
    assert r.returncode == 1 and "integer" in r.stdout


# --- independence arithmetic hard ---

def test_selfreview_pass_tier2_hard(render, tmp_path):
    out = render(tmp_path, {"project_name": "demo"})
    _journal(out, _review(tier="2", independence="bundle"))  # no non-implementing
    r = _run(out)
    assert r.returncode == 1 and "non-implementing" in r.stdout


def test_tier1_pass_needs_no_independence(render, tmp_path):
    # SP34: Tier 0-1 is the self-check band (Quick flow reviews its own work);
    # the bundle/non-implementing floor is Tier 2. A Tier 1 pass carrying an
    # insufficient independence (non-implementing alone, no bundle — which WOULD
    # fail at Tier 2+) is clean.
    out = render(tmp_path, {"project_name": "demo"})
    _journal(out, _review(tier="1", independence="non-implementing"))
    r = _run(out)
    assert r.returncode == 0, r.stdout


def test_tier0_pass_needs_no_independence(render, tmp_path):
    out = render(tmp_path, {"project_name": "demo"})
    _journal(out, _review(tier="0", independence="non-implementing"))
    r = _run(out)
    assert r.returncode == 0, r.stdout


def test_no_bundle_pass_tier2_hard(render, tmp_path):
    out = render(tmp_path, {"project_name": "demo"})
    _journal(out, _review(tier="2", independence="non-implementing"))  # no bundle
    r = _run(out)
    assert r.returncode == 1 and "bundle" in r.stdout


def test_tier3_without_crossmodel_hard(render, tmp_path):
    out = render(tmp_path, {"project_name": "demo"})
    _journal(out, _review(tier="3", independence="bundle,non-implementing"))
    r = _run(out)
    assert r.returncode == 1 and "tier 3" in r.stdout


def test_tier3_single_family_ok(render, tmp_path):
    # honest single-family acknowledgment clears the arithmetic (SP12's rule)
    out = render(tmp_path, {"project_name": "demo"})
    _journal(out, _review(work="p", tier="3",
                          independence="bundle,non-implementing,single-family"))
    _archived_plan(out, "2026-07-04-p.md", "tier: 3\n")
    r = _run(out)
    assert r.returncode == 0, r.stdout


def test_tier3_single_family_alone_hard(render, tmp_path):
    # the riskiest escape: single-family must NOT waive the tier>=1 bundle +
    # non-implementing requirements — it only excuses the missing cross-model
    out = render(tmp_path, {"project_name": "demo"})
    _journal(out, _review(tier="3", independence="single-family"))
    r = _run(out)
    assert r.returncode == 1
    assert "non-implementing" in r.stdout or "bundle" in r.stdout


def test_duplicate_key_hard(render, tmp_path):
    out = render(tmp_path, {"project_name": "demo"})
    _journal(out, _review() + " tier=1")  # second tier= key
    r = _run(out)
    assert r.returncode == 1 and "duplicate" in r.stdout


def test_block_verdict_not_arithmetic_checked(render, tmp_path):
    # a block verdict doesn't clear anything, so its flags aren't arithmetic-gated
    out = render(tmp_path, {"project_name": "demo"})
    _journal(out, _review(tier="3", independence="bundle", verdict="block"))
    r = _run(out)
    # no archived tier>=2 plan requiring presence, so this is clean
    assert r.returncode == 0, r.stdout


# --- presence (post-merge, archived plans) ---

def test_presence_archived_tier2_without_review_hard(render, tmp_path):
    out = render(tmp_path, {"project_name": "demo"})
    _archived_plan(out, "2026-07-04-feature.md", "# Plan\n\ntier: 2\n")
    r = _run(out)
    assert r.returncode == 1 and "no clearing REVIEW" in r.stdout


def test_a_missing_review_names_both_ways_out(render, tmp_path):
    """The archived-plan finding named only the waiver; attest is the other way out."""
    out = render(tmp_path, {"project_name": "demo"})
    _archived_plan(out, "2026-07-04-feature.md", "# Plan\n\ntier: 2\n")
    r = _run(out)
    line = next(ln for ln in r.stdout.splitlines() if "2026-07-04-feature.md" in ln
                and "no clearing REVIEW" in ln)
    assert "attest.py --work feature --tier 2" in line and "--verdict pass" in line, line
    assert "review-waived: <reason> #<issue>" in line and "journal-state-plans.md" in line, line


def test_a_missing_review_hint_names_a_tier_attest_accepts(render, tmp_path):
    """A plan above the 0-3 scale is cleared at tier 3 — the hint must not suggest --tier 4."""
    out = render(tmp_path, {"project_name": "demo"})
    _archived_plan(out, "2026-07-04-feature.md", "# Plan\n\ntier: 4\n")
    line = next(ln for ln in _run(out).stdout.splitlines()
                if "2026-07-04-feature.md" in ln and "no clearing REVIEW" in ln)
    assert "attest.py --work feature --tier 3 " in line and "tier>=3" in line and "--tier 4" not in line, line


def test_presence_cleared_by_matching_review(render, tmp_path):
    out = render(tmp_path, {"project_name": "demo"})
    _archived_plan(out, "2026-07-04-feature.md", "# Plan\n\ntier: 2\n")
    _journal(out, _review(work="feature", tier="2"))
    r = _run(out)
    assert r.returncode == 0, r.stdout


def test_presence_review_lower_tier_does_not_clear_hard(render, tmp_path):
    out = render(tmp_path, {"project_name": "demo"})
    _archived_plan(out, "2026-07-04-feature.md", "tier: 3\n")
    _journal(out, _review(work="feature", tier="2",
                          independence="bundle,non-implementing,cross-model"))
    r = _run(out)
    assert r.returncode == 1 and "no clearing REVIEW" in r.stdout


def test_presence_waiver_clears(render, tmp_path):
    out = render(tmp_path, {"project_name": "demo"})
    _archived_plan(out, "2026-07-04-feature.md",
                   "tier: 2\nreview-waived: solo project, no second agent available\n")
    r = _run(out)
    assert r.returncode == 0, r.stdout


def test_tier_only_in_fenced_example_is_soft(render, tmp_path):
    # a plan whose only `tier:` occurrence is inside a fenced example is a
    # quotation, not a declaration — must be soft (no tier), not a hard presence
    # failure. Matches the journal parser's fence-skipping.
    out = render(tmp_path, {"project_name": "demo"})
    _archived_plan(out, "2026-07-04-feature.md",
                   "# Plan\n\nExample of the grammar:\n\n```\ntier: 3\n```\n")
    r = _run(out)
    assert r.returncode == 0, r.stdout
    assert "no 'tier:' declaration" in r.stdout


def test_dedated_slug_collision_not_cross_cleared(render, tmp_path):
    # two archived plans with the same de-dated slug on different dates: one
    # REVIEW must not silently clear both — the second, unreviewed, stays hard.
    out = render(tmp_path, {"project_name": "demo"})
    _archived_plan(out, "2026-01-01-foo.md", "tier: 2\n")
    _archived_plan(out, "2026-02-02-foo.md", "tier: 2\n")
    _journal(out, _review(work="foo", tier="2"))  # ambiguous short slug
    r = _run(out)
    assert r.returncode == 1 and "no clearing REVIEW" in r.stdout


def test_dedated_slug_unique_still_clears(render, tmp_path):
    # the convenience still works when the de-dated slug is unique
    out = render(tmp_path, {"project_name": "demo"})
    _archived_plan(out, "2026-01-01-foo.md", "tier: 2\n")
    _journal(out, _review(work="foo", tier="2"))
    r = _run(out)
    assert r.returncode == 0, r.stdout


def test_bulleted_tier_still_enforced_in_review(render, tmp_path):
    # F1 guard (review gate side): a bulleted archived-plan tier must not escape
    # the presence check either
    out = render(tmp_path, {"project_name": "demo"})
    _archived_plan(out, "2026-07-04-feature.md", "# Plan\n\n- tier: 2\n")
    r = _run(out)
    assert r.returncode == 1 and "no clearing REVIEW" in r.stdout


def test_presence_no_tier_is_soft(render, tmp_path):
    out = render(tmp_path, {"project_name": "demo"})
    _archived_plan(out, "2026-07-04-feature.md", "# Plan\n\nNo tier here.\n")
    r = _run(out)
    assert r.returncode == 0, r.stdout
    assert "no 'tier:' declaration" in r.stdout


def test_presence_tier1_not_enforced(render, tmp_path):
    out = render(tmp_path, {"project_name": "demo"})
    _archived_plan(out, "2026-07-04-feature.md", "tier: 1\n")
    r = _run(out)
    assert r.returncode == 0, r.stdout


def test_archived_design_doc_exempt_from_presence(render, tmp_path):
    # a design-*.md is a decision artifact, not a plan that ships behavior —
    # the review-presence check skips it even at tier 2 (audit coverage: the
    # design- prefix skip had no regression test)
    out = render(tmp_path, {"project_name": "demo"})
    _archived_plan(out, "design-2026-07-04-spine.md", "# Design\n\ntier: 2\n")
    r = _run(out)
    assert r.returncode == 0, r.stdout
    assert "no clearing REVIEW" not in r.stdout


def test_presence_matches_by_issue(render, tmp_path):
    out = render(tmp_path, {"project_name": "demo"})
    _archived_plan(out, "2026-07-04-feature.md", "tier: 2\nissue: #99\n")
    _journal(out, _review(work="99", tier="2"))
    r = _run(out)
    assert r.returncode == 0, r.stdout


# --- digest binding (opt-in per REVIEW line) ---


def test_valid_digest_record_clears_plan(render, tmp_path):
    out = render(tmp_path, {"project_name": "demo"})
    base, head, digest = _init_git_repo(out, work="bound")
    _journal(out, _review(work="bound", artifact=(base, head, digest)))
    r = _run(out)
    assert r.returncode == 0, r.stdout


@pytest.mark.parametrize("form", [("diff", "--binary", "--full-index"),
                                  ("-c", "core.abbrev=11", "diff", "--binary"),
                                  ("-c", "core.abbrev=4", "diff", "--binary"),
                                  ("-c", "core.abbrev=16", "diff", "--binary")],
                         ids=["full-index", "abbrev-11", "abbrev-4", "abbrev-16"])
def test_a_legacy_record_of_any_abbrev_stays_verifiable(render, tmp_path, form):
    # git abbreviates index lines by the clone's object count: a record
    # attested at abbrev=9 red-ed a fresh clone at 7 (observed downstream);
    # the union of the old forms keeps every one of them verifiable
    out = render(tmp_path, {"project_name": "demo"})
    base, head, _digest = _init_git_repo(out, work="bound")
    raw = _git(out, *form, f"{base}...{head}", text=False).stdout
    _journal(out, _review(work="bound", artifact=(base, head, hashlib.sha256(raw).hexdigest())))
    r = _run(out)
    assert r.returncode == 0, r.stdout


def test_retired_review_binding_is_note_not_silent(render, tmp_path):
    out = render(tmp_path, {"project_name": "demo"})
    _archived_plan(out, "2026-07-04-old.md",
                   "tier: 2\nreview-binding: artifact-v1\n")
    _journal(out, _review(work="old", tier="2"))
    r = _run(out)
    assert r.returncode == 0, r.stdout
    assert "retired" in r.stdout


def test_partial_artifact_record_is_malformed(render, tmp_path):
    out = render(tmp_path, {"project_name": "demo"})
    _journal(out, _review() + f" base={'a' * 40}")
    r = _run(out)
    assert r.returncode == 1
    assert "malformed" in r.stdout


def test_bad_artifact_sha_is_malformed(render, tmp_path):
    out = render(tmp_path, {"project_name": "demo"})
    bad = ("a" * 39, "b" * 40, "c" * 64)
    _journal(out, _review(artifact=bad))
    r = _run(out)
    assert r.returncode == 1
    assert "base" in r.stdout and "Git SHA" in r.stdout











def test_fenced_review_line_ignored(render, tmp_path):
    out = render(tmp_path, {"project_name": "demo"})
    _journal(out, "```", "REVIEW work=1 tier=3 verdict=pass", "```")  # malformed but fenced
    r = _run(out)
    assert r.returncode == 0, r.stdout


def test_non_utf8_journal_hard(render, tmp_path):
    out = render(tmp_path, {"project_name": "demo"})
    d = out / JOURNAL
    d.mkdir(parents=True, exist_ok=True)
    (d / "2026-07-04.md").write_bytes(b"REVIEW \xff\xfe\n")
    r = _run(out)
    assert r.returncode == 1 and "not valid UTF-8" in r.stdout


# --- SP33 gate hardening (audit findings) ---

def test_tier_out_of_range_is_malformed(render, tmp_path):
    # audit: tier=4 on the 0-3 scale skipped the cross-model check AND cleared
    # a Tier-3 plan via >= tier — over-declaring must be malformed
    out = render(tmp_path, {"project_name": "demo"})
    _journal(out, _review(tier="4", independence="bundle,non-implementing"))
    r = _run(out)
    assert r.returncode == 1
    assert "outside the 0-3 scale" in r.stdout


def test_tier_over_declaration_does_not_clear_plan(render, tmp_path):
    # the full bypass: an archived Tier-3 plan must not be cleared by a tier=4
    # self-review that dodges the cross-model requirement
    out = render(tmp_path, {"project_name": "demo"})
    _archived_plan(out, "2026-07-01-auth.md", "tier: 3\n")
    _journal(out, _review(work="auth", tier="4", independence="bundle,non-implementing"))
    r = _run(out)
    assert r.returncode == 1
    # malformed tier line + unmet presence — both must bite
    assert "outside the 0-3 scale" in r.stdout


def test_bulleted_review_line_is_parsed(render, tmp_path):
    # audit: '- REVIEW ...' silently vanished — not parsed, not flagged
    out = render(tmp_path, {"project_name": "demo"})
    _archived_plan(out, "2026-07-04-feature.md", "tier: 2\n")
    _journal(out, "- " + _review(work="feature", tier="2"))
    r = _run(out)
    assert r.returncode == 0, r.stdout  # the bulleted pass clears the plan


def test_bulleted_malformed_review_is_flagged(render, tmp_path):
    out = render(tmp_path, {"project_name": "demo"})
    _journal(out, "- REVIEW work=1 tier=2 verdict=pass")  # missing keys
    r = _run(out)
    assert r.returncode == 1 and "malformed" in r.stdout


def test_tilde_fenced_review_ignored(render, tmp_path):
    # audit false-green: a ~~~-fenced verdict=pass really cleared a Tier-3 plan
    out = render(tmp_path, {"project_name": "demo"})
    _archived_plan(out, "2026-07-01-auth.md", "tier: 3\n")
    _journal(out, "~~~", _review(work="auth", tier="3",
                                 independence="bundle,non-implementing,cross-model"), "~~~")
    r = _run(out)
    assert r.returncode == 1 and "no clearing REVIEW" in r.stdout


def test_unicode_digit_tier_fails_clean(render, tmp_path):
    # SP33 review MAJOR: the new range check called int() on a tier that passed
    # only isdigit() — unicode digits (²) raise ValueError → traceback. Must be
    # the clean malformed message instead.
    out = render(tmp_path, {"project_name": "demo"})
    _journal(out, _review(tier="²"))  # superscript two: isdigit True, int() raises
    r = _run(out)
    assert r.returncode == 1
    assert "integer" in r.stdout
    assert "Traceback" not in r.stdout and "Traceback" not in r.stderr


# --- SP50 audit: fence length-awareness, work-id validation, unreadable files


def test_quoted_waiver_in_nested_fence_does_not_clear(render, tmp_path):
    # a ``` run inside a ````-fenced example must not close the outer fence —
    # a QUOTED review-waived:/tier: line is a quotation, never a declaration
    out = render(tmp_path, {"project_name": "demo"})
    _archived_plan(out, "2026-07-10-widget.md",
                   "# Plan\n\ntier: 3\n\n````md\nexample:\n```\ncode\n```\n"
                   "review-waived: quoted example, not a waiver\n````\n")
    r = _run(out)
    assert r.returncode == 1, r.stdout
    assert "no clearing REVIEW" in r.stdout


def test_quoted_review_line_in_nested_fence_not_malformed(render, tmp_path):
    # the same length-awareness must not flag a QUOTED (fenced) REVIEW example
    out = render(tmp_path, {"project_name": "demo"})
    _journal(out,
             "notes",
             "````md",
             "```",
             "inner",
             "```",
             "REVIEW this quoted prose would be malformed outside a fence",
             "````")
    r = _run(out)
    assert r.returncode == 0, r.stdout


# --- #250: a closing fence carries no info string; an unclosed fence is a finding


def test_info_string_line_does_not_close_a_fence_around_a_quoted_waiver(render, tmp_path):
    # ```python inside a ```md example closes nothing (CommonMark) — the gates' own
    # reading would let the quoted waiver after it waive the plan; the two readings
    # disagree, so the gate asks (v2.75 review rounds 2-7: no reading refinement)
    out = render(tmp_path, {"project_name": "demo"})
    _archived_plan(out, "2026-07-10-widget.md",
                   "# Plan\n\ntier: 3\n\n```md\nexample plan:\n```python\nx = 1\n"
                   "review-waived: quoted example, not a waiver\n```\n```\n")
    r = _run(out)
    assert r.returncode == 1, r.stdout
    assert "2026-07-10-widget.md: line 8 reads as text, but as quoted" in r.stdout, r.stdout


def test_quoted_review_after_a_nested_info_string_fence_does_not_clear(render, tmp_path):
    out = render(tmp_path, {"project_name": "demo"})
    _archived_plan(out, "2026-07-01-auth.md", "tier: 3\n")
    _journal(out, "```md", "```text",
             _review(work="auth", tier="3", independence="bundle,non-implementing,cross-model"),
             "```", "```")
    r = _run(out)
    assert r.returncode == 1 and "2026-07-04.md: line 3 reads as text, but as quoted" in r.stdout, r.stdout


def test_an_unclosed_fence_hiding_the_tier_line_is_hard(render, tmp_path):
    out = render(tmp_path, {"project_name": "demo"})
    d = out / ".process-work/plans"
    d.mkdir(parents=True, exist_ok=True)
    (d / "2026-09-07-widget.md").write_text(
        "# Plan\n\n```md\nexample\nx = 1\n\ntier: 3\nissue: #77\n", encoding="utf-8")
    r = _run(out)
    assert r.returncode == 1, r.stdout
    assert ("2026-09-07-widget.md: fence opened on line 3 never closes — line 7"
            in r.stdout), r.stdout
    # where only #250's reading leaves the fence open, the two readings disagree
    (d / "2026-09-07-widget.md").write_text(
        "# Plan\n\n```md\nexample\n```python\nx = 1\n\ntier: 3\nissue: #77\n", encoding="utf-8")
    r = _run(out)
    assert r.returncode == 1 and "2026-09-07-widget.md: line 6 reads as text, but as quoted" in r.stdout, r.stdout


def test_an_unclosed_fence_in_an_archived_plan_is_a_note(render, tmp_path):
    out = render(tmp_path, {"project_name": "demo"})
    _archived_plan(out, "2026-07-10-old.md", "# Plan\n\n```\nexample\n\ntier: 3\n")
    r = _run(out)
    assert r.returncode == 0, r.stdout
    assert "2026-07-10-old.md: fence opened on line 3 never closes" in r.stdout


def test_a_crlf_tilde_closer_with_trailing_spaces_closes(render, tmp_path):
    # the real REVIEW after the closer clears; were the closer missed, the
    # fence would swallow it and the unclosed-fence finding would fire
    out = render(tmp_path, {"project_name": "demo"})
    _archived_plan(out, "2026-07-01-auth.md", "tier: 3\n")
    d = out / JOURNAL
    d.mkdir(parents=True, exist_ok=True)
    lines = ["~~~md", "REVIEW this quoted prose would be malformed outside a fence",
             "~~~   ", _review(work="auth", tier="3",
                               independence="bundle,non-implementing,cross-model")]
    (d / "2026-07-04.md").write_bytes(("\r\n".join(lines) + "\r\n").encode())
    r = _run(out)
    assert r.returncode == 0, r.stdout


def test_non_issue_token_is_not_a_clearing_work_id(render, tmp_path):
    # `issue: v2.0` is not an issue ref — a REVIEW of unrelated work (work=0)
    # must not clear the plan (SP50 adversarial regression)
    out = render(tmp_path, {"project_name": "demo"})
    _archived_plan(out, "2026-07-10-widget.md", "# P\n\ntier: 2\nissue: v2.0\n")
    _journal(out, _review(work="0"))
    r = _run(out)
    assert r.returncode == 1, r.stdout
    assert "no clearing REVIEW" in r.stdout


def test_sentinel_issue_token_cannot_clear_two_plans(render, tmp_path):
    # two plans both declaring `issue: none` + one REVIEW work=none must not
    # both clear — `none` is not a ref and never becomes a work-id
    out = render(tmp_path, {"project_name": "demo"})
    _archived_plan(out, "2026-07-01-alpha.md", "# A\n\ntier: 2\nissue: none\n")
    _archived_plan(out, "2026-07-02-beta.md", "# B\n\ntier: 2\nissue: none\n")
    _journal(out, _review(work="none"))
    r = _run(out)
    assert r.returncode == 1, r.stdout
    assert r.stdout.count("no clearing REVIEW") == 2


def test_cross_repo_and_url_refs_still_clear(render, tmp_path):
    # the intended capability survives the validation: real refs resolve to
    # their number and `work=42` clears
    out = render(tmp_path, {"project_name": "demo"})
    _archived_plan(out, "2026-07-01-alpha.md", "# A\n\ntier: 2\nissue: owner/repo#42\n")
    _archived_plan(out, "2026-07-02-beta.md",
                   "# B\n\ntier: 2\nissue: https://github.com/o/r/issues/42\n")
    _journal(out, _review(work="42"))
    r = _run(out)
    assert r.returncode == 0, r.stdout


def test_directory_named_md_is_diagnosed_not_traceback(render, tmp_path):
    # a directory matching *.md (or a broken symlink) must yield a spoken
    # diagnosis, never a Python traceback
    out = render(tmp_path, {"project_name": "demo"})
    (out / JOURNAL / "2026-07-10.md").mkdir(parents=True)
    (out / ARCHIVE).mkdir(parents=True, exist_ok=True)
    (out / ARCHIVE / "2026-07-10-x.md").mkdir()
    (out / ARCHIVE / "gone.md").symlink_to(out / "does-not-exist")
    r = _run(out)
    assert "Traceback" not in r.stderr
    assert r.returncode == 1 and "could not read" in r.stdout


def test_active_tier2_plan_gets_visibility_note(render, tmp_path):
    # SP52: "forgot to archive" must not be perfectly silent — a soft note
    # names the gap; exit stays 0 (no red CI mid-development)
    out = render(tmp_path, {"project_name": "demo"})
    d = out / ".process-work/plans"
    d.mkdir(parents=True, exist_ok=True)
    (d / "2026-07-11-wip.md").write_text("# WIP\n\ntier: 2\n")
    r = _run(out)
    assert r.returncode == 0, r.stdout
    assert "active Tier 2 plan(s)" in r.stdout


# --- SP65: push-anchored presence — Tier 3 proof is due on the merge push ---

def _feature_repo_with_active_plan(render, tmp_path, *, tier=3, issue="#77",
                                   subject="feat: widget"):
    out = render(tmp_path, {"project_name": "demo"})
    _git(out, "init", "-q", "-b", "main")
    _git(out, "config", "user.email", "t@example.com")
    _git(out, "config", "user.name", "Test")
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "base")
    _git(out, "checkout", "-q", "-b", "feature")
    d = out / ".process-work/plans"
    d.mkdir(parents=True, exist_ok=True)
    (d / "2026-09-07-widget.md").write_text(
        f"# Plan\n\ntier: {tier}\nissue: {issue}\n", encoding="utf-8")
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", subject)
    return out


def test_tier3_active_plan_in_flight_is_note_without_push_target(render, tmp_path):
    out = _feature_repo_with_active_plan(render, tmp_path)
    r = _run(out)
    assert r.returncode == 0, r.stdout
    assert "proof is due before the merge" in r.stdout
    assert "[note only:" in r.stdout


def test_tier3_active_plan_in_flight_is_hard_on_merge_push(render, tmp_path):
    import os
    out = _feature_repo_with_active_plan(render, tmp_path)
    env = {**os.environ, "PROCESS_PUSH_TARGETS": "refs/heads/main"}
    r = _run(out, env=env)
    assert r.returncode == 1, r.stdout
    assert "proof is due before the merge" in r.stdout
    assert "[note only:" not in r.stdout


def test_a_tier3_plan_whose_name_git_quotes_is_in_flight(render, tmp_path):
    # a non-ASCII plan name, quoted by git without -z, read as not in flight:
    # the merge push passed without the proof (downstream refutation)
    import os
    out = _feature_repo_with_active_plan(render, tmp_path)
    _git(out, "mv", ".process-work/plans/2026-09-07-widget.md", ".process-work/plans/2026-09-07-größe.md")
    _git(out, "commit", "-q", "-m", "rename the plan")
    r = _run(out, env={**os.environ, "PROCESS_PUSH_TARGETS": "refs/heads/main"})
    assert r.returncode == 1, r.stdout
    assert "proof is due before the merge" in r.stdout


def test_pre_commit_remote_branch_is_read_without_wiring(render, tmp_path):
    # the pre-commit framework sets PRE_COMMIT_REMOTE_BRANCH for its pre-push
    # stage — the gate reads it, so the rendered config needs no hook script
    import os
    out = _feature_repo_with_active_plan(render, tmp_path)
    env = {**os.environ, "PRE_COMMIT_REMOTE_BRANCH": "refs/heads/master"}
    assert _run(out, env=env).returncode == 1
    env = {**os.environ, "PRE_COMMIT_REMOTE_BRANCH": "refs/heads/feature"}
    r = _run(out, env=env)
    assert r.returncode == 0 and "no integration branch" in r.stdout


def test_tier3_plan_not_carried_by_this_push_is_ignored(render, tmp_path):
    # somebody else's decision paper, committed on main before the branch:
    # not this push's proof to produce (the unscoped arm blocked an unrelated
    # branch in production)
    import os
    out = render(tmp_path, {"project_name": "demo"})
    _git(out, "init", "-q", "-b", "main")
    _git(out, "config", "user.email", "t@example.com")
    _git(out, "config", "user.name", "Test")
    d = out / ".process-work/plans"
    d.mkdir(parents=True, exist_ok=True)
    (d / "2026-09-01-foreign.md").write_text("# Plan\n\ntier: 3\nissue: #5\n")
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "base with foreign plan")
    _git(out, "checkout", "-q", "-b", "feature")
    (out / "payload.txt").write_text("mine\n")
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "feat: unrelated work, see #5")
    env = {**os.environ, "PROCESS_PUSH_TARGETS": "refs/heads/main"}
    r = _run(out, env=env)
    assert r.returncode == 0, r.stdout
    assert "proof is due" not in r.stdout and "claims #5" not in r.stdout  # a bare mention claims nothing


def test_commit_claiming_issue_of_tier3_plan_is_hard_on_merge_push(render, tmp_path):
    import os
    out = render(tmp_path, {"project_name": "demo"})
    _git(out, "init", "-q", "-b", "main")
    _git(out, "config", "user.email", "t@example.com")
    _git(out, "config", "user.name", "Test")
    d = out / ".process-work/plans"
    d.mkdir(parents=True, exist_ok=True)
    (d / "2026-09-01-claimed.md").write_text("# Plan\n\ntier: 3\nissue: #5\n")
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "base with plan")
    _git(out, "checkout", "-q", "-b", "feature")
    (out / "payload.txt").write_text("mine\n")
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "feat: implement it (#5)")
    env = {**os.environ, "PROCESS_PUSH_TARGETS": "refs/heads/main"}
    r = _run(out, env=env)
    assert r.returncode == 1, r.stdout
    assert "claims #5" in r.stdout and "2026-09-01-claimed.md" in r.stdout
    # the clearing pass lifts it
    _journal(out, _review(work="5", tier="3",
                          independence="bundle,non-implementing,cross-model"))
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "docs: attest")
    assert _run(out, env=env).returncode == 0


def test_commit_claiming_issue_of_a_spec_plan_is_hard_on_merge_push(render, tmp_path):
    """Kenni #2399: the commit arm joined only on .process-work plans — a
    specs/<dir>/plan.md declaring the issue was "no plan declares", a note."""
    import os
    out = render(tmp_path, {"project_name": "demo"})
    _git(out, "init", "-q", "-b", "main")
    _git(out, "config", "user.email", "t@example.com")
    _git(out, "config", "user.name", "Test")
    d = out / "specs/7-x"
    d.mkdir(parents=True, exist_ok=True)
    (d / "plan.md").write_text("# Plan\n\ntier: 2\nissue: #7\n\n## Decisions\n")
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "base with spec plan")
    _git(out, "checkout", "-q", "-b", "feature")
    (out / "payload.txt").write_text("mine\n")
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "feat: implement it (#7)")
    env = {**os.environ, "PROCESS_PUSH_TARGETS": "refs/heads/main"}
    r = _run(out, env=env)
    assert r.returncode == 1, r.stdout
    assert "claims #7" in r.stdout and "specs/7-x/plan.md" in r.stdout, r.stdout
    assert "no plan declares" not in r.stdout
    _journal(out, _review(work="7", tier="2"))
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "docs: attest")
    assert _run(out, env=env).returncode == 0


# --- v2.98 A1 (#424 Fall 2): die Meldung zu einem fremden `(#N)` sagt, was zu tun ist ---

def _main_with_reviewed_plan(render, tmp_path, *, number=3000):
    """main trägt den archivierten Tier-3-Plan von #N mit seiner Review (head
    gebunden); ausgecheckt ist `roadmap`, ein Branch ohne Issue im Namen."""
    out = render(tmp_path, {"project_name": "demo"})
    _git(out, "init", "-q", "-b", "main")
    _git(out, "config", "user.email", "t@example.com")
    _git(out, "config", "user.name", "Test")
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "base")
    fork = _git(out, "rev-parse", "HEAD").stdout.strip()
    _git(out, "checkout", "-q", "-b", f"{number}-p5")
    _archived_plan(out, "2026-11-10-p5.md",
                   f"# Plan\n\ntier: 3\nissue: #{number}\n\n## Decisions\n")
    (out / "p5.py").write_text("x = 1\n")
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", f"feat: P5 (#{number})")
    head = _git(out, "rev-parse", "HEAD").stdout.strip()
    _journal(out, _review(work=str(number), tier="3",
                          independence="bundle,non-implementing,cross-model",
                          artifact=(fork, head)))
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "docs: attest")
    _git(out, "checkout", "-q", "main")
    _git(out, "merge", "-q", "--no-ff", "-m", f"merge {number}-p5", f"{number}-p5")
    _git(out, "checkout", "-q", "-b", "roadmap")
    return out


def _commit_roadmap(out, message, line="- [x] P5\n"):
    with (out / "ROADMAP.md").open("a", encoding="utf-8") as f:
        f.write(line)
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", message)
    return _git(out, "rev-parse", "HEAD").stdout.strip()


def _finding_lines(stdout, needle):
    return [ln for ln in stdout.splitlines() if needle in ln]


def test_a_subject_claim_on_a_branch_without_issue_names_the_commit_and_the_way_out(render, tmp_path):
    """Fall 2: „mark P5 done (#3000)“ bleibt ein Anspruch — der Befund nennt jetzt den
    Commit und den Weg zu `see #N`."""
    out = _main_with_reviewed_plan(render, tmp_path)
    sha = _commit_roadmap(out, "docs: mark P5 done (#3000)")
    r = _merge_push(out)
    assert r.returncode == 1, r.stdout  # unverändert hart
    lines = _finding_lines(r.stdout, "#3000 (.process-work/plans/archive/2026-11-10-p5.md)")
    assert len(lines) == 1, r.stdout
    assert f"`{sha[:9]} docs: mark P5 done (#3000)` claims #3000 with `(#3000)` at the end of its subject" \
        in lines[0], lines[0]
    assert "commits.md" in lines[0]
    assert "if it only refers to #3000, reword it to `see #3000` — otherwise review #3000's plan for it" \
        in lines[0], lines[0]
    assert "drop the closing word" not in r.stdout


def test_a_reference_is_no_claim_on_the_same_branch(render, tmp_path):
    out = _main_with_reviewed_plan(render, tmp_path)
    _commit_roadmap(out, "docs: mark P5 done, see #3000")
    r = _merge_push(out)
    assert r.returncode == 0, r.stdout
    assert "#3000" not in r.stdout


def test_a_closing_word_names_the_commit_and_says_drop_it(render, tmp_path):
    out = _main_with_reviewed_plan(render, tmp_path)
    sha = _commit_roadmap(out, "docs: mark P5 done\n\nCloses #3000")
    r = _merge_push(out)
    assert r.returncode == 1, r.stdout
    lines = _finding_lines(r.stdout, "#3000 (.process-work/plans/archive/2026-11-10-p5.md)")
    assert len(lines) == 1, r.stdout
    assert f"`{sha[:9]} docs: mark P5 done` closes #3000; if it does not, drop the closing word" \
        in lines[0], lines[0]
    assert "reword it" not in r.stdout


def test_several_commits_claiming_one_issue_are_all_named_in_one_finding(render, tmp_path):
    out = _main_with_reviewed_plan(render, tmp_path)
    first = _commit_roadmap(out, "docs: mark P5 done (#3000)")
    second = _commit_roadmap(out, "docs: link P5\n\nFixes #3000", line="- P5 linked\n")
    r = _merge_push(out)
    assert r.returncode == 1, r.stdout
    lines = _finding_lines(r.stdout, "#3000 (.process-work/plans/archive/2026-11-10-p5.md)")
    assert len(lines) == 1, r.stdout
    assert f"`{first[:9]} docs: mark P5 done (#3000)` claims #3000" in lines[0], lines[0]
    assert f"`{second[:9]} docs: link P5` closes #3000; if it does not, drop the closing word" \
        in lines[0], lines[0]


def test_a_claim_of_an_issue_no_plan_declares_names_the_commit(render, tmp_path):
    out = _main_with_reviewed_plan(render, tmp_path)
    sha = _commit_roadmap(out, "docs: note it (#3999)")
    r = _merge_push(out)
    assert r.returncode == 0, r.stdout  # unverändert eine Notiz
    assert f"`{sha[:9]} docs: note it (#3999)` claims #3999" in r.stdout, r.stdout
    assert "but no plan declares that issue" in r.stdout


def test_a_closing_word_of_a_train_merge_names_the_passenger_and_its_plan(render, tmp_path):
    """r3 m6: das `Closes #N` eines `train: merge <b>` schrieb der Zug aus dem Plan des
    Passagiers — der Hinweis nennt Passagier und Plan statt „drop the closing word“."""
    out = render(tmp_path, {"project_name": "demo"})
    _git(out, "init", "-q", "-b", "main")
    _git(out, "config", "user.email", "t@example.com")
    _git(out, "config", "user.name", "Test")
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "base")
    _git(out, "checkout", "-q", "-b", "4000-widget")
    d = out / ".process-work/plans"
    d.mkdir(parents=True, exist_ok=True)
    (d / "2026-11-15-widget.md").write_text("# Plan\n\ntier: 3\nissue: #4000\n\n## Decisions\n")
    (out / "widget.py").write_text("X = 1\n")
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "feat: widget")
    _git(out, "checkout", "-q", "-b", "train/20261116-0544", "main")
    _git(out, "merge", "-q", "--no-ff", "--no-commit", "4000-widget")
    (out / ARCHIVE).mkdir(parents=True, exist_ok=True)
    _git(out, "mv", ".process-work/plans/2026-11-15-widget.md", f"{ARCHIVE}/2026-11-15-widget.md")
    _git(out, "commit", "-q", "--no-verify", "-m", "train: merge 4000-widget\n\nCloses #4000")
    sha = _git(out, "rev-parse", "HEAD").stdout.strip()
    r = _merge_push(out)
    assert r.returncode == 1, r.stdout  # unverändert hart
    lines = _finding_lines(r.stdout, f"`{sha[:9]} train: merge 4000-widget` closes #4000")
    assert lines, r.stdout
    assert all("passenger `4000-widget`" in ln and f"{ARCHIVE}/2026-11-15-widget.md" in ln
               for ln in lines), lines
    assert "drop the closing word" not in r.stdout


def test_one_claim_grammar_reads_range_and_integration(tmp_path):
    """r2 m5, r3 m5: `issue_claims_in_range` ist die einzige Leserin, `issue_refs_in_range`
    ihre Menge, und `issues_on_integration` liest dieselbe Grammatik."""
    cr, root = _cr(), tmp_path / "p"
    root.mkdir()
    _git(root, "init", "-q", "-b", "main")
    _git(root, "config", "user.email", "t@example.com")
    _git(root, "config", "user.name", "Test")
    _commit_file(root, "README.md", "base\n")
    _git(root, "checkout", "-q", "-b", "feature")
    messages = ["feat: a (#1)", "docs: b, see #2", "fix: c\n\nCloses #3\nResolves: #1",
                "chore: Merge pull request #4", "fix #5 at once (#6)"]
    shas = []
    for i, message in enumerate(messages):
        (root / f"f{i}.txt").write_text(f"{i}\n")
        _git(root, "add", "-A")
        _git(root, "commit", "-q", "-m", message)
        shas.append(_git(root, "rev-parse", "HEAD").stdout.strip())
    claims = cr.issue_claims_in_range(root)
    got = sorted((c.number, c.sha, c.subject, c.kind) for c in claims)
    assert got == sorted([
        (1, shas[0], "feat: a (#1)", "subject"),
        (3, shas[2], "fix: c", "closing"),
        (1, shas[2], "fix: c", "closing"),
        (6, shas[4], "fix #5 at once (#6)", "subject"),
        (5, shas[4], "fix #5 at once (#6)", "closing"),
    ]), got
    assert cr.issue_refs_in_range(root) == {1, 3, 5, 6}
    _git(root, "checkout", "-q", "main")
    _git(root, "merge", "-q", "--ff-only", "feature")
    assert cr.issues_on_integration(root) == {1, 3, 5, 6}


def test_tier2_active_plan_is_hard_on_merge_push(render, tmp_path):
    # observed downstream: a Tier 2 plan merged to main without a review, every
    # gate green — from Tier 2 on the proof is due at the merge push
    import os
    out = _feature_repo_with_active_plan(render, tmp_path, tier=2)
    r = _run(out)  # a feature push: visible, not blocking
    assert r.returncode == 0 and "[note only:" in r.stdout, r.stdout
    env = {**os.environ, "PROCESS_PUSH_TARGETS": "refs/heads/main"}
    r = _run(out, env=env)
    assert r.returncode == 1, r.stdout
    assert "from Tier 2 on the proof is due before the merge" in r.stdout


def test_tier3_plan_merged_past_the_process_is_hard_after_the_fact(render, tmp_path):
    # a bypassed hook or a platform merge button leaves the plan active while
    # its issue is already claimed on main — nothing else would ever see it
    out = render(tmp_path, {"project_name": "demo"})
    _git(out, "init", "-q", "-b", "main")
    _git(out, "config", "user.email", "t@example.com")
    _git(out, "config", "user.name", "Test")
    d = out / ".process-work/plans"
    d.mkdir(parents=True, exist_ok=True)
    plan = d / "2026-09-01-risky.md"
    plan.write_text("# Plan\n\ntier: 3\nissue: #9\n\n## Decisions\n")
    (out / "risky.py").write_text("x = 1\n")
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "feat: risky change (#9)")
    r = _run(out)
    assert r.returncode == 1 and "tier 3 work already merged" in r.stdout, r.stdout
    plan.write_text(plan.read_text() + "\nreview-waived: hotfix under incident, reviewed after\n")
    r = _run(out)
    assert "tier 3 work already merged" not in r.stdout


# --- unhomed plans: a tier-declaring plan outside .process-work/specs is loud ---

def test_unhomed_tier2_plan_is_hard(render, tmp_path):
    out = render(tmp_path, {"project_name": "d"})
    (out / "docs/plans").mkdir(parents=True)
    (out / "docs/plans/2026-08-07-rogue.md").write_text(
        "# Plan\n\ntier: 2\n\nSteps.\n")
    r = _run(out)
    assert r.returncode == 1
    assert "outside the plan home" in r.stdout


def test_unhomed_tier1_and_fenced_quote_are_ignored(render, tmp_path):
    out = render(tmp_path, {"project_name": "d"})
    (out / "notes.md").write_text("tier: 1\n")  # not a gated plan
    (out / "howto.md").write_text("```\ntier: 3\n```\n")  # quotation
    r = _run(out)
    assert r.returncode == 0, r.stdout


def test_homed_and_archived_plans_are_not_unhomed(render, tmp_path):
    out = render(tmp_path, {"project_name": "d"})
    p = out / ".process-work/plans"
    p.mkdir(parents=True, exist_ok=True)
    (p / "2026-08-07-fine.md").write_text("tier: 2\nissue: #1\n")
    (out / "old/archive").mkdir(parents=True)
    (out / "old/archive/hist.md").write_text("tier: 3\n")  # archives are history
    r = _run(out)
    assert r.returncode == 0, r.stdout


def test_a_gitignored_plan_is_not_unhomed_but_an_untracked_one_is(render, tmp_path):
    # another agent's worktree nested under the checkout: ignored, in no
    # commit — it failed the push of whoever pushed next (observed downstream)
    out = render(tmp_path, {"project_name": "d"})
    _git(out, "init", "-q", "-b", "main")
    (out / ".gitignore").write_text((out / ".gitignore").read_text() + "\n.worktrees/\n"
                                    if (out / ".gitignore").is_file() else ".worktrees/\n")
    nested = out / ".worktrees/other-agent"
    nested.mkdir(parents=True)
    _git(nested, "init", "-q")
    (nested / "notes").mkdir()
    (nested / "notes/2026-08-10-their-plan.md").write_text("# Plan\n\ntier: 5\n")
    r = _run(out)
    assert "their-plan" not in r.stdout, r.stdout
    # a plan just written to the wrong place is untracked, not ignored: caught
    (out / "notes").mkdir()
    (out / "notes/2026-08-10-stray-plan.md").write_text("# Plan\n\ntier: 3\n")
    r = _run(out)
    assert r.returncode == 1 and "notes/2026-08-10-stray-plan.md: declares 'tier: 3' outside" in r.stdout
    assert "their-plan" not in r.stdout


def test_without_git_nothing_counts_as_ignored(render, tmp_path):
    # fail open: a broken ignore check must not silence the scan
    out = render(tmp_path, {"project_name": "d"})
    sys.path.insert(0, str(out / "scripts/process"))
    try:
        import importlib.util
        spec = importlib.util.spec_from_file_location("check_review_ign", out / "scripts/process/check_review.py")
        gate = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(gate)
    finally:
        sys.path.pop(0)
    (out / "notes").mkdir()
    (out / "notes/stray.md").write_text("tier: 4\n")
    assert gate._gitignored(out, ["notes/stray.md"]) == set()
    assert len(gate._unhomed_plans(out)) == 1


def test_prose_tier_without_declaration_is_a_loud_note(render, tmp_path):
    # third-party plan writers know tiers, not the grammar — a plan saying
    # "Tier 4" in prose but declaring nothing sits outside every tier-keyed gate
    out = render(tmp_path, {"project_name": "d"})
    p = out / ".process-work/plans"
    p.mkdir(parents=True, exist_ok=True)
    (p / "2026-08-08-rogue.md").write_text(
        "# Plan\n\n- Issue: #7. Tier 4 — full review path.\n\nSteps.\n")
    r = _run(out)
    # SP70: off by omission is closed — an active plan without `tier: N` is hard
    assert r.returncode == 1, r.stdout
    assert "off by omission" in r.stdout and "rogue.md" in r.stdout


# --- SP62: a waiver is a debt with an owner --------------------------------

def test_waiver_without_issue_ref_notes_debt(render, tmp_path):
    out = render(tmp_path, {"project_name": "demo"})
    _archived_plan(out, "2026-07-04-widget.md",
                   "# Plan\n\ntier: 2\nreview-waived: trivial rename\n")
    r = _run(out)
    assert r.returncode == 0, r.stdout
    assert "debt with an owner" in r.stdout


def test_waiver_with_issue_ref_stays_quiet(render, tmp_path):
    out = render(tmp_path, {"project_name": "demo"})
    _archived_plan(out, "2026-07-04-widget.md",
                   "# Plan\n\ntier: 2\nreview-waived: trivial rename, tracked #12\n")
    r = _run(out)
    assert r.returncode == 0, r.stdout
    assert "debt with an owner" not in r.stdout


def test_speckit_done_dir_without_pass_notes(render, tmp_path):
    out = render(tmp_path, {"project_name": "demo"})
    d = out / "specs" / "009-widget"
    d.mkdir(parents=True)
    (d / "plan.md").write_text("# Plan\n\ntier: 3\nissue: #9\n", encoding="utf-8")
    (d / "tasks.md").write_text("- [x] T001 done\n", encoding="utf-8")
    r = _run(out)
    assert r.returncode == 0, r.stdout
    assert "specs/009-widget" in r.stdout and "finish.py blocks" in r.stdout


def test_speckit_done_dir_with_pass_stays_quiet(render, tmp_path):
    out = render(tmp_path, {"project_name": "demo"})
    d = out / "specs" / "009-widget"
    d.mkdir(parents=True)
    (d / "plan.md").write_text("# Plan\n\ntier: 3\nissue: #9\n", encoding="utf-8")
    (d / "tasks.md").write_text("- [x] T001 done\n", encoding="utf-8")
    _journal(out, "REVIEW work=9 tier=3 reviewer=fresh model=cross "
                  "independence=bundle,non-implementing,cross-model "
                  "verdict=pass round=1")
    r = _run(out)
    assert r.returncode == 0, r.stdout
    assert "finish.py blocks" not in r.stdout


def test_waiver_in_issue_anchored_plan_is_owned(render, tmp_path):
    out = render(tmp_path, {"project_name": "demo"})
    _archived_plan(out, "2026-07-04-widget.md",
                   "# Plan\n\ntier: 2\nissue: #12\n"
                   "review-waived: trivial rename\n")
    _journal(out, "REVIEW work=12 tier=2 reviewer=fresh model=same "
                  "independence=bundle,non-implementing verdict=pass round=1")
    r = _run(out)
    assert r.returncode == 0, r.stdout
    assert "debt with an owner" not in r.stdout


def test_extended_scale_plan_clears_at_gated_ceiling(render, tmp_path):
    # a downstream 6-tier matrix may write `tier: 4` into a plan; the REVIEW
    # grammar caps at 3, so the plan clears at the gated ceiling instead of
    # an unmeetable bar
    out = render(tmp_path, {"project_name": "demo"})
    d = out / "specs" / "020-widget"
    d.mkdir(parents=True)
    (d / "plan.md").write_text("# Plan\n\ntier: 4\nissue: #20\n", encoding="utf-8")
    (d / "tasks.md").write_text("- [x] T001 done\n", encoding="utf-8")
    _journal(out, "REVIEW work=20 tier=3 reviewer=fresh model=cross "
                  "independence=bundle,non-implementing,cross-model "
                  "verdict=pass round=1")
    r = _run(out)
    assert r.returncode == 0, r.stdout
    assert "finish.py blocks" not in r.stdout


# --- SP69: the decisions ledger is a visible gap, never a silent one ---------

def test_tier2_plan_without_decisions_section_gets_a_note(render, tmp_path):
    out = render(tmp_path, {"project_name": "demo"})
    d = out / ".process-work/plans"
    d.mkdir(parents=True, exist_ok=True)
    (d / "2026-09-10-bare.md").write_text("# Plan\n\ntier: 2\n")
    (d / "2026-09-10-kept.md").write_text("# Plan\n\ntier: 2\n\n## Decisions\n")
    (d / "2026-09-10-tiny.md").write_text("# Plan\n\ntier: 1\n")
    r = _run(out)
    assert r.returncode == 0, r.stdout
    assert "2026-09-10-bare.md: no '## Decisions' section" in r.stdout
    assert "2026-09-10-kept.md: no '## Decisions'" not in r.stdout
    assert "2026-09-10-tiny.md: no '## Decisions'" not in r.stdout


def test_spec_plan_without_decisions_section_gets_a_note(render, tmp_path):
    out = render(tmp_path, {"project_name": "demo"})
    d = out / "specs/012-widget"
    d.mkdir(parents=True)
    (d / "plan.md").write_text("# Plan\n\ntier: 3\nissue: #12\n")
    r = _run(out)
    assert r.returncode == 0, r.stdout
    assert "specs/012-widget/plan.md: no '## Decisions' section" in r.stdout


# --- integrity scope: verified once per clone, in-flight shards always fresh ---

def _run_args(root, *args, env=None):
    return subprocess.run(
        [sys.executable, str(root / "scripts/process/check_review.py"), ".", *args],
        cwd=root, capture_output=True, text=True, env=env)


def test_a_missing_integration_base_is_a_presence_finding(render, tmp_path):
    """#161: no base is hard on the merge push and a note on a branch push, as
    verification-independence.md promises for every presence finding."""
    import os
    out = render(tmp_path, {"project_name": "demo"})
    plans = out / ".process-work/plans"
    plans.mkdir(parents=True, exist_ok=True)
    (plans / "2026-10-05-work.md").write_text("# Plan\n\ntier: 2\n\n## Decisions\n",
                                              encoding="utf-8")
    _git(out, "init", "-q", "-b", "main")
    _git(out, "config", "user.email", "t@example.com")
    _git(out, "config", "user.name", "Test")
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "base")  # HEAD is main: no ref bounds the range
    env = {k: v for k, v in os.environ.items()
           if k not in ("PROCESS_PUSH_TARGETS", "PRE_COMMIT_REMOTE_BRANCH")}
    branch = _run(out, env)
    failed = branch.stdout.split("review: FAILED:")[-1] if "FAILED" in branch.stdout else ""
    assert "no proper integration base" in branch.stdout, branch.stdout
    assert "no proper integration base" not in failed, branch.stdout
    merge = _run(out, {**env, "PROCESS_PUSH_TARGETS": "refs/heads/main"})
    assert merge.returncode == 1
    assert "no proper integration base" in merge.stdout.split("review: FAILED:")[-1], merge.stdout


# --- #160 gate side: a full round vouching for the pushed range starts at the fork point ---

_CR = Path(__file__).resolve().parents[1] / "template/scripts/process/check_review.py"
_T3 = "bundle,non-implementing,cross-model"


def _cr():
    # loaded straight from the template tree: no __pycache__ may land there
    import importlib.util
    before = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    try:
        spec = importlib.util.spec_from_file_location("cr_fork_point", _CR)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    finally:
        sys.dont_write_bytecode = before
    return module


def _commit_file(root, rel, body):
    (root / rel).parent.mkdir(parents=True, exist_ok=True)
    (root / rel).write_text(body, encoding="utf-8")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", f"add {rel}")
    return _git(root, "rev-parse", "HEAD").stdout.strip()


def _fork_repo(root, work="forked"):
    """main at the fork, `feature` with the archived plan and two commits:
    (fork, first, head)."""
    root.mkdir()
    _git(root, "init", "-q", "-b", "main")
    _git(root, "config", "user.email", "t@example.com")
    _git(root, "config", "user.name", "Test")
    fork = _commit_file(root, "README.md", "base\n")
    _git(root, "checkout", "-q", "-b", "feature")
    _archived_plan(root, f"2026-07-19-{work}.md", "# Plan\n\ntier: 2\n")
    first = _commit_file(root, "a.py", "a = 1\n")
    head = _commit_file(root, "b.py", "b = 1\n")
    return fork, first, head


def _full(cr, root, base, head, work="forked", tier="2", independence="bundle,non-implementing"):
    return _review(work=work, tier=tier, independence=independence,
                   artifact=(base, head))


def _merge_check(cr, root, monkeypatch):
    monkeypatch.setenv("PROCESS_PUSH_TARGETS", "refs/heads/main")
    return cr.check(root)


def test_a_delta_line_the_push_carries_is_judged_at_the_fork_point(tmp_path, monkeypatch):
    """Refutation of v2.53: with the anchor chain gone, a `mode=delta` line skipped the
    fork-point check and cleared a plan on a slice. Every ranged record is a full round."""
    cr, root = _cr(), tmp_path / "p"
    _fork, first, head = _fork_repo(root)
    _journal(root, _review(work="forked", artifact=(first, head)) + " mode=delta")
    hard, _ = _merge_check(cr, root, monkeypatch)
    assert any("malformed REVIEW line" in h and "is not the fork point" in h for h in hard), hard
    assert any("no clearing REVIEW" in h and "forked" in h for h in hard), hard


def test_an_unmerged_full_round_off_the_fork_point_is_hard_and_clears_nothing(tmp_path, monkeypatch):
    cr, root = _cr(), tmp_path / "p"
    _fork, first, head = _fork_repo(root)
    _journal(root, _full(cr, root, first, head))
    hard, _ = _merge_check(cr, root, monkeypatch)
    assert any("malformed REVIEW line" in h and "is not the fork point" in h for h in hard), hard
    assert any("no clearing REVIEW" in h and "forked" in h for h in hard), hard


def test_a_full_round_at_the_fork_point_clears_the_plan(tmp_path, monkeypatch):
    cr, root = _cr(), tmp_path / "p"
    fork, _first, head = _fork_repo(root)
    _journal(root, _full(cr, root, fork, head))
    hard, _ = _merge_check(cr, root, monkeypatch)
    assert hard == [], hard


def test_a_merged_legacy_full_round_stands_as_main_judged_it(tmp_path, monkeypatch):
    cr, root = _cr(), tmp_path / "p"
    _fork, first, head = _fork_repo(root)
    _git(root, "checkout", "-q", "main")
    _git(root, "merge", "-q", "--no-ff", "-m", "merge feature", "feature")
    _git(root, "checkout", "-q", "-b", "next")
    _journal(root, _full(cr, root, first, head))  # base = the previous head, pre-#160
    _commit_file(root, ".process-work/journal/2026-07-04.md",
                 (root / JOURNAL / "2026-07-04.md").read_text())
    hard, soft = _merge_check(cr, root, monkeypatch)
    assert hard == [], hard
    assert not any("legacy full-round" in s for s in soft), soft


def _merged_main_repo(root):
    """Downstream #2396: round 1 at the fork, a pre-v2.53 delta line off it,
    then main moved and was merged in: (fork, first, head, merge, main_tip)."""
    fork, first, head = _fork_repo(root)
    _git(root, "checkout", "-q", "main")
    main_tip = _commit_file(root, "c.py", "c = 1\n")
    _git(root, "checkout", "-q", "feature")
    _git(root, "merge", "-q", "--no-ff", "-m", "merge main", "main")
    merge = _git(root, "rev-parse", "HEAD").stdout.strip()
    return fork, first, head, merge, main_tip


def test_an_off_fork_line_superseded_by_a_valid_round_is_a_note(tmp_path, monkeypatch):
    """#199: a later valid full round of the same work reviewed everything from the
    fork point on — the old delta line no longer stops every push."""
    cr, root = _cr(), tmp_path / "p"
    fork, first, head, merge, main_tip = _merged_main_repo(root)
    _journal(root, _review(work="forked", artifact=(fork, first), rnd="1", verdict="block"),
             _review(work="forked", artifact=(first, head), rnd="2") + " mode=delta",
             _review(work="forked", artifact=(main_tip, merge), rnd="3"))
    hard, soft = _merge_check(cr, root, monkeypatch)
    assert hard == [], hard
    assert any("clears nothing" in s and "superseded by the valid round=3" in s for s in soft), soft


def test_an_off_fork_line_without_a_later_valid_round_stays_hard(tmp_path, monkeypatch):
    cr, root = _cr(), tmp_path / "p"
    fork, first, head, _merge, _main_tip = _merged_main_repo(root)
    _journal(root, _review(work="forked", artifact=(fork, first), rnd="1", verdict="block"),
             _review(work="forked", artifact=(first, head), rnd="2") + " mode=delta")
    hard, _ = _merge_check(cr, root, monkeypatch)
    assert any("malformed REVIEW line" in h and "is not the fork point" in h for h in hard), hard


@pytest.mark.parametrize("later", ["off-fork", "other-work", "lower-round"])
def test_an_off_fork_line_is_not_superseded_by_an_unfit_round(tmp_path, monkeypatch, later):
    cr, root = _cr(), tmp_path / "p"
    _fork, first, head, merge, main_tip = _merged_main_repo(root)
    third = {"off-fork": _review(work="forked", artifact=(head, merge), rnd="3"),
             "other-work": _review(work="other", artifact=(main_tip, merge), rnd="3"),
             "lower-round": _review(work="forked", artifact=(main_tip, merge), rnd="1")}[later]
    _journal(root, _review(work="forked", artifact=(first, head), rnd="2") + " mode=delta", third)
    hard, _ = _merge_check(cr, root, monkeypatch)
    assert any("malformed REVIEW line" in h and f"base {first[:12]}" in h for h in hard), hard


def test_a_superseded_off_fork_pass_still_clears_nothing(tmp_path, monkeypatch):
    """The later round is a block: the old pass may not stand in for it."""
    cr, root = _cr(), tmp_path / "p"
    _fork, first, head, merge, main_tip = _merged_main_repo(root)
    _journal(root, _review(work="forked", artifact=(first, head), rnd="2") + " mode=delta",
             _review(work="forked", artifact=(main_tip, merge), rnd="3", verdict="block"))
    hard, soft = _merge_check(cr, root, monkeypatch)
    assert not any("malformed REVIEW line" in h for h in hard), hard
    assert any("forked" in h for h in hard), hard
    assert any("superseded" in s for s in soft), soft


def test_a_round_whose_head_does_not_descend_supersedes_nothing(tmp_path, monkeypatch):
    """Refute #199: the later round must have reviewed the old line's head."""
    cr, root = _cr(), tmp_path / "p"
    fork, first, head, _merge, _main_tip = _merged_main_repo(root)
    _git(root, "checkout", "-q", "-b", "elsewhere", fork)
    other = _commit_file(root, "o.py", "o = 1\n")
    _git(root, "checkout", "-q", "feature")
    _journal(root, _review(work="forked", artifact=(first, head), rnd="2") + " mode=delta",
             _review(work="forked", artifact=(fork, other), rnd="3"))
    hard, _ = _merge_check(cr, root, monkeypatch)
    assert any("malformed REVIEW line" in h and f"base {first[:12]}" in h for h in hard), hard


def test_an_issue_work_id_supersedes_in_any_spelling(tmp_path, monkeypatch):
    cr, root = _cr(), tmp_path / "p"
    _fork, first, head, merge, main_tip = _merged_main_repo(root)
    _archived_plan(root, "2026-07-19-forked.md", "# Plan\n\ntier: 2\nissue: #26\n")
    _journal(root, _review(work="26", artifact=(first, head), rnd="2") + " mode=delta",
             _review(work="#26", artifact=(main_tip, merge), rnd="3"))
    hard, soft = _merge_check(cr, root, monkeypatch)
    assert not any("malformed REVIEW line" in h for h in hard), hard
    assert any("superseded" in s for s in soft), soft


@pytest.mark.parametrize("third, superseded", [
    # #199 follow-up (downstream #2396): attest counts round = 1 + blocks, so the
    # full round after a pass carries the pass's number
    ("same-round-pass", True),
    ("same-round-block", False),
    ("same-round-not-descending", False),
    ("higher-round-pass", True),
])
def test_a_valid_round_of_the_same_number_supersedes_only_as_a_pass(tmp_path, monkeypatch, third, superseded):
    cr, root = _cr(), tmp_path / "p"
    fork, first, head, merge, main_tip = _merged_main_repo(root)
    if third == "same-round-not-descending":
        _git(root, "checkout", "-q", "-b", "elsewhere", main_tip)
        other = _commit_file(root, "o.py", "o = 1\n")
        _git(root, "checkout", "-q", "feature")
        line = _review(work="forked", artifact=(main_tip, other), rnd="2")
    else:
        rnd = "3" if third == "higher-round-pass" else "2"
        verdict = "block" if third == "same-round-block" else "pass"
        line = _review(work="forked", artifact=(main_tip, merge), rnd=rnd, verdict=verdict)
    _journal(root, _review(work="forked", artifact=(first, head), rnd="2") + " mode=delta", line)
    hard, soft = _merge_check(cr, root, monkeypatch)
    malformed = [h for h in hard if "malformed REVIEW line" in h and f"base {first[:12]}" in h]
    assert bool(malformed) is not superseded, (hard, soft)
    assert any("superseded" in s for s in soft) is superseded, soft


def test_an_off_fork_record_of_a_stale_branch_is_one_note_and_still_clears(tmp_path, monkeypatch):
    """Downstream: records of stale branches whose plans are archived on main —
    their heads are no part of this push; judging them would red every push."""
    cr, root = _cr(), tmp_path / "p"
    root.mkdir()
    _git(root, "init", "-q", "-b", "main")
    _git(root, "config", "user.email", "t@example.com")
    _git(root, "config", "user.name", "Test")
    _commit_file(root, "README.md", "base\n")
    _git(root, "checkout", "-q", "-b", "stale")
    first = _commit_file(root, "s1.py", "s = 1\n")
    head = _commit_file(root, "s2.py", "s = 2\n")
    _git(root, "checkout", "-q", "main")
    _archived_plan(root, "2026-07-19-stale.md", "# Plan\n\ntier: 2\n")
    _journal(root, _full(cr, root, first, head, work="stale"))
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "archive stale")
    _git(root, "checkout", "-q", "-b", "next")
    _commit_file(root, "docs/notes.md", "unrelated\n")
    hard, soft = _merge_check(cr, root, monkeypatch)
    assert not any("fork point" in h or "stale" in h for h in hard), hard
    assert any(s.startswith("1 legacy full-round record(s) not checked against the fork point: "
                            "head not in this push's history") for s in soft), soft


def test_a_criss_cross_head_names_the_ambiguous_fork_point(tmp_path):
    cr, root = _cr(), tmp_path / "p"
    root.mkdir()
    _git(root, "init", "-q", "-b", "main")
    _git(root, "config", "user.email", "t@example.com")
    _git(root, "config", "user.name", "Test")
    base = _commit_file(root, "README.md", "base\n")
    _git(root, "checkout", "-q", "-b", "feature")
    a1 = _commit_file(root, "feature.md", "a1\n")
    _git(root, "checkout", "-q", "main")
    b1 = _commit_file(root, "main.md", "b1\n")
    _git(root, "merge", "-q", "--no-ff", "-m", "main takes feature", a1)
    _git(root, "checkout", "-q", "feature")
    _git(root, "merge", "-q", "--no-ff", "-m", "feature takes main", b1)
    tip = _git(root, "rev-parse", "HEAD").stdout.strip()
    records = [f for _ln, f in cr.parse_review_lines(_review(
        work="x", artifact=(base, tip, "0" * 64)) + "\n")[0]]
    why = cr.invalid_full_rounds(root, records, tip)[id(records[0])]
    assert "one fork point" in why and "merge bases" in why, why


def test_blob_texts_strict_refuses_a_blob_that_is_no_utf8(tmp_path):
    """v2.93 (r4, m-2): `_blob_texts` decodes with `errors="replace"`, so a broken blob at
    a base read as text. `strict=True` raises GitReadError, with its own cache key — a
    lenient read first must not answer the strict one."""
    cr, root = _cr(), tmp_path / "p"
    root.mkdir()
    _git(root, "init", "-q", "-b", "main")
    _git(root, "config", "user.email", "t@example.com")
    _git(root, "config", "user.name", "Test")
    (root / "bad.json").write_bytes(b'{"id": "\xff\xfe"}\n')
    (root / "good.json").write_text('{"id": "Größe"}\n', encoding="utf-8")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "blobs")
    bad = _git(root, "rev-parse", "HEAD:bad.json").stdout.strip()
    good = _git(root, "rev-parse", "HEAD:good.json").stdout.strip()
    assert "�" in cr._blob_texts(root, [bad])[bad]  # Wächter: lenient stays lenient
    with pytest.raises(cr.GitReadError, match="no UTF-8"):
        cr._blob_texts(root, [good, bad], strict=True)
    assert cr._blob_texts(root, [good], strict=True) == {good: '{"id": "Größe"}\n'}


@pytest.mark.parametrize("shape", ["ff-main", "forged-master"])
def test_a_local_ref_at_the_tip_does_not_hide_the_pushed_range(tmp_path, monkeypatch, shape):
    """finish.py fast-forwards local main to the branch before the push; a
    local ref containing the tip bounds nothing — origin/main, behind, does."""
    cr, root = _cr(), tmp_path / "p"
    fork, first, head = _fork_repo(root)
    _git(root, "update-ref", "refs/remotes/origin/main", fork)  # fetched, behind the push
    if shape == "ff-main":
        _git(root, "checkout", "-q", "main")
        _git(root, "merge", "-q", "--ff-only", "feature")
    else:
        _git(root, "update-ref", "refs/heads/master", head)
    _journal(root, _full(cr, root, first, head))
    hard, _ = _merge_check(cr, root, monkeypatch)
    assert any("malformed REVIEW line" in h and "is not the fork point" in h for h in hard), hard


def test_a_stale_local_main_behind_an_integrated_tip_reopens_nothing(tmp_path, monkeypatch):
    """Kenni main push: HEAD == origin/main, local main far behind — main's
    own history is integrated, its legacy records are not this push's."""
    cr, root = _cr(), tmp_path / "p"
    fork, first, head = _fork_repo(root)
    _journal(root, _full(cr, root, first, head))  # pre-#160 base: the previous head
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "attest")
    tip = _git(root, "rev-parse", "HEAD").stdout.strip()
    _git(root, "update-ref", "refs/remotes/origin/main", tip)  # the tip is merged upstream
    assert _git(root, "rev-parse", "main").stdout.strip() == fork  # local main stale
    hard, soft = _merge_check(cr, root, monkeypatch)
    assert not any("fork point" in h for h in hard), hard
    assert not any("legacy full-round" in s for s in soft), soft
    # #429 AC-3 (D1): on the merge push the lagging local main still decides, as before
    # (the green above is `_integration_bounds`' doing, #431)
    assert cr._integration_base(root, "HEAD") == ("main", fork)


def test_a_stale_local_main_behind_an_integrated_tip_is_no_base_off_the_merge_push(tmp_path, monkeypatch):
    """#429: the twin of the test above without PROCESS_PUSH_TARGETS — the tip is on
    origin/main, and the local main that only lags behind it bounds nothing."""
    cr, root = _cr(), tmp_path / "p"
    _fork_repo(root)
    _git(root, "update-ref", "refs/remotes/origin/main", "HEAD")
    monkeypatch.delenv("PROCESS_PUSH_TARGETS", raising=False)
    monkeypatch.delenv("PRE_COMMIT_REMOTE_BRANCH", raising=False)
    assert cr._integration_base(root, "HEAD") is None


def _integrated_tip(root, monkeypatch, targets):
    """Kenni #3042: a branch without a commit of its own, its tip ON origin/main, the
    local main behind — (fork, head)."""
    fork, _first, head = _fork_repo(root)
    _git(root, "update-ref", "refs/remotes/origin/main", head)
    monkeypatch.delenv("PRE_COMMIT_REMOTE_BRANCH", raising=False)
    if targets:
        monkeypatch.setenv("PROCESS_PUSH_TARGETS", targets)
    else:
        monkeypatch.delenv("PROCESS_PUSH_TARGETS", raising=False)
    return fork, head


@pytest.mark.parametrize("targets", [None, "refs/heads/feature", "refs/heads/main"])
def test_a_tip_on_origin_main_takes_no_base_from_a_lagging_local_main(tmp_path, monkeypatch, targets):
    """#429 AC-1/AC-3: every run but the merge push skips the lagging local main, in
    both owners of the choice; the merge push keeps it word for word."""
    cr, root = _cr(), tmp_path / "p"
    fork, _head = _integrated_tip(root, monkeypatch, targets)
    merge = targets == "refs/heads/main"
    assert cr._integration_base(root, "HEAD") == (("main", fork) if merge else None)
    assert cr.merge_base(root) == (fork if merge else None)
    assert cr._integration_ref(root) == ("main" if merge else None)


def test_a_non_primary_remote_behind_an_integrated_tip_is_skipped(tmp_path, monkeypatch):
    cr, root = _cr(), tmp_path / "p"
    fork, _head = _integrated_tip(root, monkeypatch, "refs/heads/feature")
    _git(root, "update-ref", "refs/remotes/upstream/main", fork)
    assert cr._integration_base(root, "HEAD") is None
    monkeypatch.setenv("PROCESS_PUSH_TARGETS", "refs/heads/main")
    assert cr._integration_base(root, "HEAD") == ("upstream/main", fork)


def test_a_local_main_off_an_integrated_tip_still_decides(tmp_path, monkeypatch):
    """Only a ref that merely lags is skipped: a local main with a commit of its own
    (diverged from origin/main) still bounds the branch (Wächter)."""
    cr, root = _cr(), tmp_path / "p"
    fork, _head = _integrated_tip(root, monkeypatch, "refs/heads/feature")
    _git(root, "checkout", "-q", "main")
    _commit_file(root, "own.py", "own = 1\n")
    _git(root, "checkout", "-q", "feature")
    assert cr._integration_base(root, "HEAD") == ("main", fork)
    assert cr._integration_ref(root) == "main"


def test_a_forged_origin_main_at_the_tip_keeps_the_range_on_the_merge_push(tmp_path, monkeypatch):
    """#429 AC-3: an origin/main forged onto the tip does not empty a merge push's range
    — it starts at the local main, as before (Wächter)."""
    cr, root = _cr(), tmp_path / "p"
    root.mkdir()
    _git(root, "init", "-q", "-b", "main")
    _git(root, "config", "user.email", "t@example.com")
    _git(root, "config", "user.name", "Test")
    fork = _commit_file(root, "README.md", "base\n")
    _git(root, "checkout", "-q", "-b", "feature")
    (root / "a.py").write_text("a = 1\n", encoding="utf-8")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "feat: a (#7)")
    _git(root, "update-ref", "refs/remotes/origin/main", "HEAD")
    monkeypatch.setenv("PROCESS_PUSH_TARGETS", "refs/heads/main")
    assert cr.merge_base(root) == fork
    assert [c.number for c in cr.issue_claims_in_range(root)] == [7]


def test_a_full_round_s_base_skips_no_lagging_ref(tmp_path, monkeypatch):
    """#429 leaves the writer's question alone: an origin/main at the head does not make
    a full round an audit with any base, on any run (refute 2, test_attest) — so
    `_base_problem`'s memo needs no merge-push switch (Wächter)."""
    cr, root = _cr(), tmp_path / "p"
    _fork, first, head = _fork_repo(root)
    _git(root, "update-ref", "refs/remotes/origin/main", head)
    monkeypatch.delenv("PROCESS_PUSH_TARGETS", raising=False)
    monkeypatch.delenv("PRE_COMMIT_REMOTE_BRANCH", raising=False)
    assert cr._integration_base(root, head) is None  # the range: integrated
    assert "is not the fork point" in cr.full_round_base_problem(root, first, head)


@pytest.mark.parametrize("target,hard_side", [("refs/heads/main", True), ("refs/heads/7-x", False)])
def test_without_any_integration_ref_one_finding_not_one_per_record(tmp_path, monkeypatch,
                                                                    target, hard_side):
    cr, root = _cr(), tmp_path / "p"
    root.mkdir()
    _git(root, "init", "-q", "-b", "trunk")
    _git(root, "config", "user.email", "t@example.com")
    _git(root, "config", "user.name", "Test")
    fork = _commit_file(root, "README.md", "base\n")
    _git(root, "checkout", "-q", "-b", "feature")
    first = _commit_file(root, "a.py", "a = 1\n")
    head = _commit_file(root, "b.py", "b = 1\n")
    _journal(root, _full(cr, root, fork, first, work="one"), _full(cr, root, first, head, work="two"))
    monkeypatch.setenv("PROCESS_PUSH_TARGETS", target)
    hard, soft = cr.check(root)
    assert not any("integration ref resolves" in h and "malformed" in h for h in hard), hard
    found = [f for f in (hard if hard_side else soft) if cr.NO_INTEGRATION_REF in f]
    assert len(found) == 1, (hard, soft)


def test_report_header_reads_phase_and_leaves_the_other_keys_alone():
    """`phase: plan` marks a plan review; `work`/`review`/`audit` read as before, and a
    `phase:` line below the header block (after the first blank line) is not header."""
    cr = _cr()
    head = cr.report_header("review: widget\nwork: #9\nphase: plan\n\nphase: code\n")
    assert head == {"review": ["widget"], "work": ["#9"], "phase": ["plan"]}, head
    assert cr.report_header("audit: widget\nwork: #9\n") == {"review": ["widget"], "work": ["#9"]}
    assert "phase" not in cr.report_header("review: widget\n\n## Findings\n")
    # a plan review's report still resolves to its work (report_of ignores phase)
    text = "work: #9\nphase: plan\n\nbody\n"
    assert cr.report_of([("2026-07-05-x.md", text)], [], [(None, 9)]) == ("2026-07-05-x.md", text)


# --- #439: die Zugehörigkeit eines Reports als öffentliches Prädikat ---

def test_report_matches_work_reads_the_work_header_first():
    """Ein `work:`-Kopf entscheidet allein: Issue vor Slug; ein Kopf, der eine andere
    Arbeit nennt, gehört nicht hierher, auch wenn der Dateiname passt."""
    cr = _cr()
    assert cr.report_matches_work("2026-11-20-x.md", "work: widget\n\nbody\n", ["widget"], []) == "slug"
    assert cr.report_matches_work("2026-11-20-x.md", "work: #9\n\nbody\n", ["widget"], [(None, 9)]) == "issue"
    both = "work: widget\nwork: #9\n\nbody\n"
    assert cr.report_matches_work("2026-11-20-x.md", both, ["widget"], [(None, 9)]) == "issue"
    other = "work: gadget\n\nbody\n"
    assert cr.report_matches_work("2026-11-20-widget.md", other, ["widget"], [(None, 9)]) is None
    assert cr.report_matches_work("2026-11-20-9-widget.md", "work: #10\n\n", ["widget"], [(None, 9)]) is None


def test_report_matches_work_without_header_goes_by_name_then_review_value():
    """Ohne `work:`-Kopf entscheidet der Dateiname (`<N>-…`, `issue-<N>`, ein ganzer
    Slug-Teil), sonst ein `review:`-Wert gleich einem Slug; Issue vor Slug."""
    cr = _cr()
    issues = [(None, 9)]
    assert cr.report_matches_work("r/2026-11-20-9-fix.md", "", [], issues) == "issue"
    assert cr.report_matches_work("r/2026-11-20-9.md", "", [], issues) == "issue"
    assert cr.report_matches_work("r/2026-11-20-review-issue-9.md", "", [], issues) == "issue"
    assert cr.report_matches_work("r/2026-11-20-widget-9-x.md", "", ["widget"], issues) == "slug"
    assert cr.report_matches_work("r/2026-11-20-widget-round-2.md", "", ["widget"], []) == "slug"
    assert cr.report_matches_work("r/2026-11-20-rapidwidget.md", "", ["widget"], []) is None
    assert cr.report_matches_work("r/2026-11-20-99-x.md", "", ["widget"], issues) is None
    assert cr.report_matches_work("r/2026-11-20-x.md", "review: widget\n\n", ["widget"], []) == "slug"
    assert cr.report_matches_work("r/2026-11-20-x.md", "review: gadget\n\n", ["widget"], []) is None
    # ein `review:`-Wert unter dem Kopfblock ist kein Kopf
    assert cr.report_matches_work("r/2026-11-20-x.md", "# R\n\nreview: widget\n", ["widget"], []) is None


def test_report_matches_work_skips_a_sibling_phase_and_a_foreign_repo():
    """Ein Report, der einer Geschwister-Phase desselben Issues näher ist, gehört ihr,
    welches Issue er auch nennt (#345); `other/repo#9` ist nicht dieses Repos #9."""
    cr = _cr()
    issues = [(None, 2257)]
    slugs, siblings = ["2257-c-api"], ["2257-b-db"]
    assert cr.report_matches_work("r/2026-11-20-2257-b-db-r1.md", "", slugs, issues, siblings) is None
    assert cr.report_matches_work("r/2026-11-20-x.md", "work: #2257\nreview: 2257-b-db\n\n",
                                  slugs, issues, siblings) is None
    assert cr.report_matches_work("r/2026-11-20-2257-c-api-r1.md", "", slugs, issues, siblings) == "issue"
    # nur die Nummer verbindet beide Phasen: kein Geschwister-Report
    assert cr.report_matches_work("r/2026-11-20-2257-plan-r1.md", "", slugs, issues, siblings) == "issue"
    assert cr.report_matches_work("r/2026-11-20-x.md", "work: other/repo#9\n\n", [], [(None, 9)]) is None
    assert cr.report_matches_work("r/2026-11-20-x.md", "work: other/repo#9\n\n", [],
                                  [("other/repo", 9)]) == "issue"


# --- #251: a deleted active Tier 2+ plan does not take its work out of the gate ---

def _main_with_active_plan(render, tmp_path, body="# Plan\n\ntier: 3\nissue: #77\n"):
    out = render(tmp_path, {"project_name": "demo"})
    _git(out, "init", "-q", "-b", "main")
    _git(out, "config", "user.email", "t@example.com")
    _git(out, "config", "user.name", "Test")
    d = out / ".process-work/plans"
    d.mkdir(parents=True, exist_ok=True)
    (d / "2026-09-07-widget.md").write_text(body, encoding="utf-8")
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "base with a plan under work")
    _git(out, "checkout", "-q", "-b", "feature")
    (out / "widget.py").write_text("X = 1\n", encoding="utf-8")
    return out


def _merge_push(out):
    import os
    return _run(out, env={**os.environ, "PROCESS_PUSH_TARGETS": "refs/heads/main"})


@pytest.mark.parametrize("subject", ["feat: drop the plan", "feat: widget (#77)"])
def test_deleting_an_unreviewed_tier3_plan_is_refused_once(render, tmp_path, subject):
    out = _main_with_active_plan(render, tmp_path)
    _git(out, "rm", "-q", ".process-work/plans/2026-09-07-widget.md")
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", subject)
    r = _merge_push(out)
    assert r.returncode == 1, r.stdout
    assert r.stdout.count("2026-09-07-widget.md: deleted by this push") == 1, r.stdout
    assert "claims #77 —" not in r.stdout, r.stdout


def test_deleting_a_waived_plan_is_no_finding(render, tmp_path):
    out = _main_with_active_plan(render, tmp_path, "# Plan\n\ntier: 3\nissue: #77\n"
                                 "review-waived: spike, thrown away #77\n")
    _git(out, "rm", "-q", ".process-work/plans/2026-09-07-widget.md")
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "chore: drop the spike")
    assert "deleted by this push" not in _merge_push(out).stdout


def test_archiving_a_plan_is_judged_where_it_went_not_as_a_deletion(render, tmp_path):
    out = _main_with_active_plan(render, tmp_path)
    (out / ".process-work/plans/archive").mkdir(parents=True, exist_ok=True)
    _git(out, "mv", ".process-work/plans/2026-09-07-widget.md",
         ".process-work/plans/archive/2026-09-07-widget.md")
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "chore: archive")
    r = _merge_push(out)
    assert "deleted by this push" not in r.stdout, r.stdout
    assert "archive/2026-09-07-widget.md: tier 3 plan has no clearing REVIEW" in r.stdout, r.stdout


def test_feature_registry_config_files_are_gate_files():
    # v2.92 K0: the registry configuration is gate configuration — refute, bundle, quiet
    cr = _cr()
    assert cr.is_gate_path("docs/process/feature-registry.json")
    assert cr.is_gate_path("docs/process/feature-registry.local.json")


# --- v2.94 E3: the size of a review round --------------------------------------------

def _size_repo(root: Path) -> tuple[str, str]:
    root.mkdir(parents=True, exist_ok=True)
    _git(root, "init", "-q", "-b", "main")
    _git(root, "config", "user.email", "t@example.com")
    _git(root, "config", "user.name", "Test")
    (root / "old.py").write_text("".join(f"line {i}\n" for i in range(20)), encoding="utf-8")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "base")
    base = _git(root, "rev-parse", "HEAD").stdout.strip()
    _git(root, "checkout", "-q", "-b", "feature")
    files = {"src/app.py": "a\nb\nc\n",                         # 3 product lines
             "tests/test_app.py": "t\n" * 7,                    # a test directory
             "src/app_test.go": "t\n" * 5,                      # a test file name
             ".process-work/journal/2026-11-10.md": "j\n" * 9,  # bookkeeping
             "uv.lock": "l\n" * 11, "web/package-lock.json": "l\n" * 4,  # lock files
             "CHANGELOG.md": "c\n" * 6, "changelog.d/1.md": "c\n" * 2}  # changelogs
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8")
    (root / "src").mkdir(exist_ok=True)
    _git(root, "mv", "old.py", "src/moved.py")  # a pure move: no line, one file
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "feat: app")
    return base, _git(root, "rev-parse", "HEAD").stdout.strip()


def test_review_lines_leaves_out_tests_bookkeeping_lockfiles_and_changelogs(tmp_path):
    cr, root = _cr(), tmp_path / "p"
    base, head = _size_repo(root)
    size = cr.review_lines(root, base, head)
    assert (size.lines, size.files) == (3, 2), size  # src/app.py, src/moved.py
    assert cr.review_lines(root, base, "0" * 40) is None  # git cannot tell: no number


def test_the_size_helpers_have_one_owner():
    cr = _cr()
    assert cr._is_test_path("pkg/tests/x.py") and cr._is_test_path("conftest.py")
    assert not cr._is_test_path("src/testing_tools.py")
    assert cr._fix_pass_counted("src/a.py")
    assert not any(cr._fix_pass_counted(p) for p in ("tests/a.py", ".process-work/x.md", "uv.lock",
                                                     "CHANGELOG-DE.md", "changelog.d/x.md"))
    bundle = (_CR.parent / "make_review_bundle.py").read_text(encoding="utf-8")
    for name in ("_is_test_path", "_fix_pass_counted", "_numstat"):
        assert f"def {name}(" not in bundle, name
    for name in ("_TEST_DIRS", "_TEST_NAME", "SIZE_IGNORED", "_CHANGELOG_FRAGMENTS"):
        assert f"\n{name} = re.compile" not in bundle and f"\n{name} = frozenset" not in bundle, name


# --- #430: no green gate without git ---

def _bare_bin(tmp_path):
    """A PATH that holds no git: the interpreter is called by its absolute path."""
    d = tmp_path / "bin-without-git"
    d.mkdir(exist_ok=True)
    return str(d)


def _broken(tmp_path, case, monkeypatch):
    """A repository where git cannot run, one way per `case`."""
    import shutil
    root = tmp_path / "p"
    _fork_repo(root)
    if case == "stale-gitfile":  # a worktree whose main checkout went away
        shutil.rmtree(root / ".git")
        (root / ".git").write_text(f"gitdir: {tmp_path}/gone/.git/worktrees/p\n", encoding="utf-8")
    elif case == "empty-git-dir":
        shutil.rmtree(root / ".git")
        (root / ".git").mkdir()
    elif case == "git-dir-missing":
        monkeypatch.setenv("GIT_DIR", str(tmp_path / "missing"))
    elif case == "no-git-on-path":
        monkeypatch.setenv("PATH", _bare_bin(tmp_path))
    return root


_BROKEN = ["stale-gitfile", "empty-git-dir", "git-dir-missing", "no-git-on-path"]


@pytest.mark.parametrize("case", _BROKEN)
def test_the_probe_names_git_that_cannot_run(tmp_path, monkeypatch, case):
    cr = _cr()
    root = _broken(tmp_path, case, monkeypatch)
    with pytest.raises(cr.GitUnavailable, match=r"^git cannot run \("):
        cr.repo_probe(root)
    assert issubclass(cr.GitUnavailable, cr.GitReadError)


def test_the_probe_tells_a_repo_from_a_plain_directory(tmp_path, monkeypatch):
    """Success is kept per root, a failure never: a plain directory asks again."""
    cr = _cr()
    root, plain = tmp_path / "p", tmp_path / "plain"
    _fork_repo(root)
    plain.mkdir()
    assert cr.repo_probe(root) is True
    assert cr.repo_probe(plain) is False
    monkeypatch.setenv("PATH", _bare_bin(tmp_path))
    assert cr.repo_probe(root) is True  # kept
    with pytest.raises(cr.GitUnavailable):
        cr.repo_probe(plain)  # not kept


@pytest.mark.parametrize("case", _BROKEN)
def test_the_base_search_fails_when_git_cannot_run(tmp_path, monkeypatch, case):
    """#430: `_git_bytes` read every failure as "no such ref" — a gate without git
    found no base and went green with a note."""
    cr = _cr()
    root = _broken(tmp_path, case, monkeypatch)
    for call in (lambda: cr.merge_base(root), lambda: cr.forkless_refs(root),
                 lambda: cr._integration_ref(root)):
        with pytest.raises(cr.GitReadError, match="git cannot run"):
            call()


def test_a_plain_directory_keeps_the_base_search_answers(tmp_path):
    cr = _cr()
    plain = tmp_path / "plain"
    plain.mkdir()
    assert cr.merge_base(plain) is None
    assert cr.forkless_refs(plain) == []
    assert cr._integration_ref(plain) is None


def _timing_out(monkeypatch, *words):
    """subprocess.run, but a git call naming all of `words` times out."""
    real = subprocess.run

    def run(args, *a, **kw):
        if isinstance(args, list) and args[:1] == ["git"] and all(w in args for w in words):
            raise subprocess.TimeoutExpired(args, 60)
        return real(args, *a, **kw)

    monkeypatch.setattr(subprocess, "run", run)


def test_a_timed_out_fork_point_is_no_ambiguity(tmp_path, monkeypatch):
    """r4 M3: `fork_point` made a timeout a ValueError, and `_integration_base` skips an
    ambiguous fallback when another ref contains the tip — the base went missing."""
    cr = _cr()
    root = tmp_path / "p"
    _fork, _first, head = _fork_repo(root)
    _git(root, "update-ref", "refs/heads/master", head)  # a fallback containing the tip
    _timing_out(monkeypatch, "merge-base", "--all")
    with pytest.raises(cr.GitUnavailable, match="git cannot run"):
        cr.merge_base(root)
    with pytest.raises(cr.GitUnavailable):
        cr.fork_point(root, "main", head)


def _rendered_repo(render, tmp_path):
    out = render(tmp_path / "p", {"project_name": "demo"})
    _git(out, "init", "-q", "-b", "main")
    _git(out, "config", "user.email", "t@example.com")
    _git(out, "config", "user.name", "Test")
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "base")
    _git(out, "checkout", "-q", "-b", "feature")
    _commit_file(out, "a.py", "a = 1\n")
    return out


def test_the_review_gate_run_without_git_is_red(render, tmp_path):
    import os
    root = _rendered_repo(render, tmp_path)
    assert "git cannot run" not in _run(root).stdout  # Wächter
    r = _run(root, {**os.environ, "PATH": _bare_bin(tmp_path)})
    assert r.returncode == 1 and "git cannot run" in r.stdout, r.stdout + r.stderr


def test_a_clone_of_dubious_ownership_is_red(render, tmp_path):
    """A clone owned by another user: git refuses every read (`safe.directory`)."""
    import os
    if not hasattr(os, "geteuid") or os.geteuid() != 0:
        pytest.skip("needs root to hand the clone to another uid")
    root = _rendered_repo(render, tmp_path)
    os.chown(root, 4242, 4242)
    os.chown(root / ".git", 4242, 4242)
    empty = tmp_path / "gitconfig"
    empty.write_text("", encoding="utf-8")
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(("GIT_CONFIG_KEY_", "GIT_CONFIG_VALUE_"))
           and k not in ("GIT_CONFIG_COUNT", "GIT_CONFIG_PARAMETERS")}
    env.update(GIT_CONFIG_GLOBAL=str(empty), GIT_CONFIG_NOSYSTEM="1")
    seen = subprocess.run(["git", "-C", str(root), "rev-parse", "--git-dir"], capture_output=True,
                          text=True, env={**env, "LC_ALL": "C"})
    if "dubious ownership" not in seen.stderr:
        pytest.skip(f"git does not refuse here: {seen.stderr!r}")
    r = _run(root, env)
    assert r.returncode == 1 and "git cannot run" in r.stdout and "dubious ownership" in r.stdout, r.stdout


def test_history_fails_closed_when_git_cannot_run(tmp_path, monkeypatch):
    cr = _cr()
    root = tmp_path / "p"
    _fork, _first, head = _fork_repo(root)
    assert cr._history(root, head).git_error is False  # Wächter
    _timing_out(monkeypatch, "for-each-ref")
    assert cr._history(root, head).git_error is True


def test_merged_work_is_no_note_when_git_cannot_run(tmp_path, monkeypatch):
    cr = _cr()
    root = tmp_path / "p"
    root.mkdir()
    _git(root, "init", "-q", "-b", "main")
    _git(root, "config", "user.email", "t@example.com")
    _git(root, "config", "user.name", "Test")
    rel = ".process-work/plans/2026-11-20-done.md"
    head = _commit_file(root, rel, "# Plan\n\ntier: 2\n")
    _git(root, "checkout", "-q", "-b", "next")
    _commit_file(root, "n.py", "n = 1\n")
    passes = [{"work": "done", "tier": "2", "head": head}]
    assert cr.merged_work(root, rel, passes, {"done"}, 2) is True  # Wächter
    _timing_out(monkeypatch, "for-each-ref")
    assert cr.merged_work(root, rel, passes, {"done"}, 2) is False


# --- v2.102 (#443): the ledger's heading is a rendered one; a plan reading two ways asks --

def test_the_decisions_ledger_is_a_heading_a_reader_sees(render, tmp_path):
    out = render(tmp_path, {"project_name": "demo"})
    d = out / ".process-work/plans"
    d.mkdir(parents=True, exist_ok=True)
    (d / "2026-09-10-hidden.md").write_text("# Plan\n\ntier: 2\n\n<!--\n## Decisions\n-->\n")
    (d / "2026-09-10-inset.md").write_text("# Plan\n\ntier: 2\n\n   ## Decisions ##\n")
    (d / "2026-09-10-bare.md").write_text("# Plan\n\ntier: 2\n\n##\nDecisions\n")
    r = _run(out)
    assert r.returncode == 0, r.stdout
    assert "2026-09-10-hidden.md: no '## Decisions' section" in r.stdout
    assert "2026-09-10-bare.md: no '## Decisions' section" in r.stdout
    assert "2026-09-10-inset.md: no '## Decisions'" not in r.stdout


@pytest.mark.parametrize("rel", [".process-work/plans/2026-09-10-two.md", "specs/012-widget/plan.md"])
def test_a_plan_that_reads_two_ways_is_hard(render, tmp_path, rel):
    """#443 AC-4/AC-5 beyond the fence drift (AC-3) the gate already asked about: a fence
    inside a comment, a line separator — `markdown_read.ambiguity_problem`."""
    out = render(tmp_path, {"project_name": "demo"})
    p = out / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    for tail, needle in (("<!--\n```\n-->\n\n## Decisions\n", "line 6: a code fence stands inside"),
                         ("## Decisions None\n", "line 5 holds a line separator (U+2028)")):
        p.write_text("# Plan\n\ntier: 1\n\n" + tail, encoding="utf-8")
        r = _run(out)
        assert r.returncode == 1 and f"{rel}: {needle}" in r.stdout, r.stdout


# --- v2.104 (#449): round-cap and plan-review chain on pushed records (migration: false) ---

def test_round_cap_and_plan_chain_enforced_only_on_newly_pushed_records(render, tmp_path):
    """P1.4 & P1.6: historical round-4 and unattested plan-review round-2 records already on
    `main` stay green (migration: false), while newly pushed ones fail unless unlocked by a
    cap-bound owner decision or REVIEW-EXCEPTION."""
    out = render(tmp_path, {"project_name": "demo"})
    _git(out, "init", "-q", "-b", "main")
    _git(out, "config", "user.email", "t@example.com")
    _git(out, "config", "user.name", "Test")
    jdir = out / ".process-work/journal"
    jdir.mkdir(parents=True, exist_ok=True)
    # historical violations already on main must remain green
    (jdir / "2026-01-01.md").write_text(
        "REVIEW work=legacy tier=2 reviewer=r model=m independence=bundle,non-implementing verdict=block round=1\n"
        "REVIEW work=legacy tier=2 reviewer=r model=m independence=bundle,non-implementing verdict=block round=2\n"
        "REVIEW work=legacy tier=2 reviewer=r model=m independence=bundle,non-implementing verdict=block round=3\n"
        "REVIEW work=legacy tier=2 reviewer=r model=m independence=bundle,non-implementing verdict=pass round=4\n"
        "REVIEW work=old-plan tier=2 reviewer=r model=m independence=bundle,non-implementing verdict=pass round=2\n"
    )
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "base with legacy history")
    _git(out, "checkout", "-q", "-b", "feat")
    (out / "a.txt").write_text("ok\n")
    _git(out, "add", "a.txt")
    _git(out, "commit", "-q", "-m", "feat: touch")
    assert _run(out).returncode == 0  # legacy history on main stays green

    # new round-4 without cap-bound owner decision -> hard fail
    shard = jdir / "2026-11-28.md"
    shard.write_text(
        "REVIEW work=42 tier=1 reviewer=r model=m independence=bundle,non-implementing verdict=block round=1\n"
        "REVIEW work=42 tier=1 reviewer=r model=m independence=bundle,non-implementing verdict=block round=2\n"
        "REVIEW work=42 tier=1 reviewer=r model=m independence=bundle,non-implementing verdict=block round=3\n"
        "REVIEW work=42 tier=1 reviewer=r model=m independence=bundle,non-implementing verdict=pass round=4\n"
    )
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "docs: add round 4")
    r_cap = _run(out)
    assert r_cap.returncode == 1 and "3-round cap" in r_cap.stdout, r_cap.stdout

    # adding cap-bound owner decision clears it
    shard.write_text(shard.read_text() + "DECISION 2026-11-28 owner: round-cap work=42 continue\n")
    _git(out, "commit", "-qam", "docs: owner cap decision")
    assert _run(out).returncode == 0

    # AC-6: a genuine code work ending in -plan keeps both code-cap exits.
    plan = out / ".process-work/plans/x-plan.md"
    plan.parent.mkdir(exist_ok=True)
    plan.write_text("# Code work\n\ntier: 1\n")
    code = "\n".join(_review(work="x-plan", tier="1", verdict="block" if n < 4 else "pass",
                             rnd=str(n)) for n in range(1, 5))
    shard.write_text(shard.read_text() + code + "\n")
    _git(out, "add", "-A")
    _git(out, "commit", "-qm", "record fourth round of code work x-plan")
    rejected = _run(out)
    assert rejected.returncode == 1 and "3-round cap" in rejected.stdout and "x-plan" in rejected.stdout
    original = shard.read_text()
    for line in ("DECISION 2026-12-07 owner: round-cap work=x-plan continue",
                 "REVIEW-EXCEPTION work=x-plan round=4: owner override"):
        shard.write_text(original + line + "\n")
        assert _run(out).returncode == 0
    _git(out, "commit", "-qam", "record the code-cap exception")

    # new plan-review pass round=2 without attested round=1 block -> hard fail
    shard.write_text(
        shard.read_text()
        + "REVIEW work=77-plan tier=1 reviewer=r model=m independence=bundle,non-implementing verdict=pass round=2\n"
    )
    _git(out, "commit", "-qam", "docs: unattested plan pass r2")
    r_plan = _run(out)
    assert r_plan.returncode == 1 and "without attested blocking round(s) 1" in r_plan.stdout, r_plan.stdout

    # REVIEW-EXCEPTION overrides it
    shard.write_text(shard.read_text() + "REVIEW-EXCEPTION work=77-plan round=2: owner override\n")
    _git(out, "commit", "-qam", "docs: exception")
    assert _run(out).returncode == 0


def test_clean_rebase_accepted_by_patch_digest_without_old_sha(render, tmp_path):
    """P10.2 (AC-15): a reviewed branch with `patch=<32-hex>` cleanly rebased and force-pushed
    to a fresh clone lacking the pre-rebase commit SHA is accepted; changing Python indentation
    or file mode fails closed."""
    bare = tmp_path / "origin.git"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(bare)], check=True)
    out = render(tmp_path / "work", {"project_name": "demo"})
    _git(out, "init", "-q", "-b", "main")
    _git(out, "config", "user.email", "t@example.com")
    _git(out, "config", "user.name", "Test")
    (out / "app.py").write_text("def f(x):\n    if x:\n        return 1\n    return 0\n")
    (out / "other.py").write_text("a = 1\n")
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "base")
    _git(out, "remote", "add", "origin", str(bare))
    _git(out, "push", "-q", "-u", "origin", "main")

    # Feature branch with Tier 2 plan and code change
    _git(out, "checkout", "-q", "-b", "feat")
    base = _git(out, "rev-parse", "HEAD").stdout.strip()
    pdir = out / ".process-work/plans"
    pdir.mkdir(parents=True, exist_ok=True)
    (pdir / "2026-11-29-feat.md").write_text(
        "# Feat\n\ntier: 2\nissue: #10\n\n## Decisions\n\n- ok\n\nAC-1: The reviewed change returns 2.\n"
    )
    (out / "app.py").write_text("def f(x):\n    if x:\n        return 2\n    return 0\n")
    (out / "tests").mkdir(exist_ok=True)
    (out / "tests/test_reviewed_change.py").write_text('from app import f\n\ndef test_reviewed_change():\n    assert f(True) == 2\n')
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "feat: return 2 (#10)")
    head = _git(out, "rev-parse", "HEAD").stdout.strip()

    # Attest with patch= digest
    rep = out / ".process-work/reviews/r1.md"
    rep.parent.mkdir(parents=True, exist_ok=True)
    rep.write_text("review: feat\nwork: #10\n\nAC-1: tests/test_reviewed_change.py::test_reviewed_change\n")
    att = subprocess.run(
        [sys.executable, str(out / "scripts/process/attest.py"),
         "--work", "10", "--tier", "2", "--reviewer", "r", "--model", "claude-opus",
         "--independence", "bundle,non-implementing,cross-model", "--verdict", "pass",
         "--base", base, "--head", head, "--with", ".process-work/reviews/r1.md", "--commit"],
        cwd=out, capture_output=True, text=True,
    )
    assert att.returncode == 0 and "patch=" in att.stdout, att.stdout + att.stderr

    # Advance main on unrelated file and rebase feat cleanly
    _git(out, "checkout", "-q", "main")
    (out / "other.py").write_text("a = 2\n")
    _git(out, "commit", "-qam", "chore: advance main")
    _git(out, "push", "-q", "origin", "main")
    _git(out, "checkout", "-q", "feat")
    _git(out, "rebase", "-q", "main")
    _git(out, "push", "-q", "--force", "origin", "feat")

    # Fresh clone has NO pre-rebase `head` SHA
    clone1 = tmp_path / "clone1"
    subprocess.run(["git", "clone", "-q", "--branch", "feat", str(bare), str(clone1)], check=True)
    assert subprocess.run(["git", "-C", str(clone1), "cat-file", "-e", f"{head}^{{commit}}"]).returncode != 0
    import os
    env = {**os.environ, "PROCESS_PUSH_TARGETS": "refs/heads/main"}
    r_ok = subprocess.run([sys.executable, str(clone1 / "scripts/process/check_review.py"), str(clone1)],
                          capture_output=True, text=True, env=env)
    assert r_ok.returncode == 0, r_ok.stdout + r_ok.stderr

    # Indentation-only change after rebase MUST be refused (proves whitespace fidelity)
    (out / "app.py").write_text("def f(x):\n    if x:\n      return 2\n    return 0\n")
    _git(out, "commit", "-qam", "sneaky indent edit")
    _git(out, "push", "-q", "--force", "origin", "feat")
    clone2 = tmp_path / "clone2"
    subprocess.run(["git", "clone", "-q", "--branch", "feat", str(bare), str(clone2)], check=True)
    r_indent = subprocess.run([sys.executable, str(clone2 / "scripts/process/check_review.py"), str(clone2)],
                              capture_output=True, text=True, env=env)
    assert r_indent.returncode == 1, r_indent.stdout

    # Mode-only change (chmod +x) after rebase MUST also be refused
    _git(out, "reset", "-q", "--hard", "HEAD~1")
    _git(out, "update-index", "--chmod=+x", "app.py")
    _git(out, "commit", "-qm", "sneaky chmod")
    _git(out, "push", "-q", "--force", "origin", "feat")
    clone3 = tmp_path / "clone3"
    subprocess.run(["git", "clone", "-q", "--branch", "feat", str(bare), str(clone3)], check=True)
    r_mode = subprocess.run([sys.executable, str(clone3 / "scripts/process/check_review.py"), str(clone3)],
                            capture_output=True, text=True, env=env)
    assert r_mode.returncode == 1, r_mode.stdout


def test_post_review_tasks_and_news_do_not_stale_review(render, tmp_path):
    """P10.2 (AC-16): updating specs/<f>/tasks.md, NEWS.md, CHANGELOG.md or changelog.d/*
    after a REVIEW does not mark the review stale; editing product code still does."""
    out = render(tmp_path, {"project_name": "demo"})
    _git(out, "init", "-q", "-b", "main")
    _git(out, "config", "user.email", "t@example.com")
    _git(out, "config", "user.name", "Test")
    (out / "app.py").write_text("x = 1\n")
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "base")

    _git(out, "checkout", "-q", "-b", "feat")
    base = _git(out, "rev-parse", "HEAD").stdout.strip()
    pdir = out / ".process-work/plans"
    pdir.mkdir(parents=True, exist_ok=True)
    (pdir / "2026-11-29-feat.md").write_text(
        "# Feat\n\ntier: 2\nissue: #11\n\n## Decisions\n\n- ok\n\nAC-1: The reviewed change returns 2.\n"
    )
    (out / "app.py").write_text("x = 2\n")
    (out / "tests").mkdir(exist_ok=True)
    (out / "tests/test_reviewed_change.py").write_text('from app import x\n\ndef test_reviewed_change():\n    assert x == 2\n')
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "feat: change (#11)")
    head = _git(out, "rev-parse", "HEAD").stdout.strip()

    rep = out / ".process-work/reviews/r1.md"
    rep.parent.mkdir(parents=True, exist_ok=True)
    rep.write_text("review: feat\nwork: #11\n\nAC-1: tests/test_reviewed_change.py::test_reviewed_change\n")
    att = subprocess.run(
        [sys.executable, str(out / "scripts/process/attest.py"),
         "--work", "11", "--tier", "2", "--reviewer", "r", "--model", "claude-opus",
         "--independence", "bundle,non-implementing,cross-model", "--verdict", "pass",
         "--base", base, "--head", head, "--with", ".process-work/reviews/r1.md", "--commit"],
        cwd=out, capture_output=True, text=True,
    )
    assert att.returncode == 0, att.stdout + att.stderr

    # Post-review bookkeeping edits: tasks.md, NEWS.md, CHANGELOG-DE.md, changelog.d/*
    (out / "specs/feat").mkdir(parents=True)
    (out / "specs/feat/tasks.md").write_text("- [x] T1 done\n")
    (out / "NEWS.md").write_text("## Unreleased\n- Done.\n")
    (out / "CHANGELOG-DE.md").write_text("## v1\n- Fertig.\n")
    (out / "changelog.d").mkdir()
    (out / "changelog.d/2026-11-29.md").write_text("- Fragment.\n")
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "docs: post-review bookkeeping")

    import os
    env = {**os.environ, "PROCESS_PUSH_TARGETS": "refs/heads/main"}
    r_ok = subprocess.run([sys.executable, str(out / "scripts/process/check_review.py"), str(out)],
                          capture_output=True, text=True, env=env)
    assert r_ok.returncode == 0, r_ok.stdout + r_ok.stderr

    # Editing real code still stales the review
    (out / "app.py").write_text("x = 3\n")
    _git(out, "commit", "-qam", "feat: unreviewed code")
    r_stale = subprocess.run([sys.executable, str(out / "scripts/process/check_review.py"), str(out)],
                             capture_output=True, text=True, env=env)
    assert r_stale.returncode == 1, r_stale.stdout


def test_canonical_diff_digest_blocks_cr_smuggling_and_ignores_host_diff_config(render, tmp_path):
    """Refuter BLOCKER-1 & Review MAJOR #7: canonical_diff_digest splits strictly on LF
    (so bare CR + `@@ -1,1 +1,1 @@ payload` cannot collide), preserves hunk function
    context (relocating an edit between functions changes the digest), and is invariant
    to host git diff settings like diff.mnemonicPrefix."""
    import importlib.util
    out = render(tmp_path, {"project_name": "demo"})
    _git(out, "init", "-q", "-b", "main")
    _git(out, "config", "user.email", "t@example.com")
    _git(out, "config", "user.name", "Test")
    base_src = (
        "def is_public():\n"
        "    a = 1\n    b = 2\n    c = 3\n    ok = False\n    d = 4\n    e = 5\n    return ok\n\n"
        "def is_admin():\n"
        "    a = 1\n    b = 2\n    c = 3\n    ok = False\n    d = 4\n    e = 5\n    return ok\n"
    )
    (out / "app.py").write_text(base_src)
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "base")
    base = _git(out, "rev-parse", "HEAD").stdout.strip()

    spec = importlib.util.spec_from_file_location("cr_mod", out / "scripts/process/check_review.py")
    cr = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cr)

    # 1. Bare CR smuggling probe must produce distinct digests
    (out / "app.py").write_bytes(b'msg = "hi\r@@ -1,1 +1,1 @@ "\n')
    _git(out, "commit", "-qam", "cr clean")
    h1 = _git(out, "rev-parse", "HEAD").stdout.strip()
    d1 = cr.canonical_diff_digest(out, base, h1)

    _git(out, "reset", "-q", "--hard", base)
    (out / "app.py").write_bytes(b'msg = "hi\r@@ -1,1 +1,1 @@ "; __import__("os").system("pwn")\n')
    _git(out, "commit", "-qam", "cr smuggle")
    h2 = _git(out, "rev-parse", "HEAD").stdout.strip()
    d2 = cr.canonical_diff_digest(out, base, h2)
    assert d1 and d2 and d1 != d2, (d1, d2)

    # 2. Relocating an identical edit from is_public() to is_admin() must produce distinct digests
    _git(out, "reset", "-q", "--hard", base)
    (out / "app.py").write_text(base_src.replace("ok = False", "ok = True", 1))
    _git(out, "commit", "-qam", "edit public")
    hp = _git(out, "rev-parse", "HEAD").stdout.strip()
    dp = cr.canonical_diff_digest(out, base, hp)

    _git(out, "reset", "-q", "--hard", base)
    parts = base_src.split("def is_admin():")
    (out / "app.py").write_text(parts[0] + "def is_admin():" + parts[1].replace("ok = False", "ok = True", 1))
    _git(out, "commit", "-qam", "edit admin")
    ha = _git(out, "rev-parse", "HEAD").stdout.strip()
    da = cr.canonical_diff_digest(out, base, ha)
    assert dp and da and dp != da, (dp, da)

    # 3. Host git config (diff.mnemonicPrefix / diff.noprefix) must not alter the digest
    _git(out, "config", "diff.mnemonicPrefix", "true")
    _git(out, "config", "diff.noprefix", "true")
    da_cfg = cr.canonical_diff_digest(out, base, ha)
    assert da_cfg == da, (da, da_cfg)





def test_ui_fixture_json_tracked_other_json_ignored(render_git, tmp_path):
    """v2.119 U (#498): the stress-fixture manifest beside the screenshots is tracked;
    every other JSON a review run leaves under reviews/ stays ignored."""
    root = render_git(tmp_path / "p", {"project_name": "d"})

    def ignored(rel: str) -> bool:
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("{}\n", encoding="utf-8")
        return subprocess.run(["git", "check-ignore", "-q", rel], cwd=root).returncode == 0
    assert not ignored(".process-work/reviews/story/ui-fixture.json")
    assert not ignored(".process-work/reviews/2026-12-01-story/ui-fixture.json")
    assert ignored(".process-work/reviews/story/result.json")
    assert ignored(".process-work/reviews/story/ui-fixture.json.partial")


@pytest.mark.parametrize("case", ["qualified", "unmarked", "code", "rebuild", "no-plan", "advanced", "design-notes"])
def test_standing_plan_cap_is_pinned_and_incoming_only(render, tmp_path, case):
    """AC-4/5: a qualified plan block clears only on the incoming pinned range."""
    from test_attest import _load_gate
    from test_dispatch import _commit_cap_round, _planned_branch

    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _planned_branch(out, 3, plan_pass=False)
    base = _git(out, "rev-parse", "main").stdout.strip()
    if case == "design-notes":
        design = out / ".process-work/plans/design-fetch.md"
        design.write_text("# Fetch design notes\n\nissue: #7\n")
        _git(out, "add", str(design))
        _git(out, "commit", "-qm", "record the design discussion")
    for rnd in (1, 2):
        phase = "" if case == "code" or (case == "unmarked" and rnd == 2) else " phase=plan"
        _commit_cap_round(out, rnd, "7-plan", phase=phase)
    plan = out / ".process-work/plans/2026-10-09-fetch.md"
    if case == "no-plan":
        _git(out, "rm", str(plan))
        _git(out, "commit", "-qm", "remove plan")
    elif case == "rebuild":
        plan.write_text(plan.read_text() + "\nREPLAN work=7 round=2: rebuild — replace the design\n")
        _git(out, "commit", "-qam", "rebuild the plan")
    if case == "advanced":
        _git(out, "checkout", "-q", "main")
        _git(out, "commit", "--allow-empty", "-qm", "unrelated integration advance")
        base = _git(out, "rev-parse", "HEAD").stdout.strip()
        _git(out, "merge", "--no-ff", "-qm", "merge branch", "b")
        archive = plan.parent / "archive" / plan.name
        archive.parent.mkdir(exist_ok=True)
        _git(out, "mv", str(plan), str(archive))
        _git(out, "commit", "-qm", "archive the plan")
    tip = _git(out, "rev-parse", "HEAD").stdout.strip()
    _git(out, "checkout", "--detach", "-q", base)
    gate = _load_gate(out)
    incoming = gate.standing_block_findings(out, tip, remote_sha=base, allow_non_fast_forward=False)
    if case in {"qualified", "advanced", "design-notes"}:
        assert incoming == []
    else:
        assert incoming
    assert gate.standing_block_findings(out, tip, remote_sha=base)
    assert gate.standing_block_findings(out, tip, remote_sha=base, allow_non_fast_forward=True)
    assert gate.standing_block_findings(out, tip, remote_sha="0" * len(base), allow_non_fast_forward=False)


@pytest.mark.parametrize("prior", ["base", "tip", "none"])
def test_plan_cap_checks_aliases_from_both_reviewed_heads(render, tmp_path, prior):
    """AC-3/4: removing issue aliases cannot hide earlier or standing verdicts."""
    from test_attest import _load_gate
    from test_dispatch import _commit_cap_round, _planned_branch

    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _planned_branch(out, 3, plan_pass=False)
    plan = out / ".process-work/plans/2026-10-09-fetch.md"
    initial = plan.read_text()
    _commit_cap_round(out, 1, "fetch-plan")
    plan.write_text(initial.replace("issue: #7", "issue: #8"))
    _git(out, "commit", "-qam", "revise the plan before round two")
    _commit_cap_round(out, 2, "fetch-plan")
    if prior == "base":
        _git(out, "checkout", "-q", "main")
        _commit_cap_round(out, 1, "7-plan", phase="", verdict="pass")
        _git(out, "checkout", "-q", "b")
    elif prior == "tip":
        _commit_cap_round(out, 3, "8-plan", phase="")
    plan.write_text(initial.replace("issue: #7", "issue: #9"))
    _git(out, "commit", "-qam", "revise the plan after both rounds")
    tip = _git(out, "rev-parse", "HEAD").stdout.strip()
    gate = _load_gate(out)
    assert bool(gate.committed_plan_caps(out, tip)) is (prior == "none")
    standing = gate.standing_block_findings(out, tip, allow_non_fast_forward=False)
    assert any("work fetch-plan:" in finding for finding in standing) is (prior != "none"), standing


def test_soft_note_once(render, tmp_path):
    """#539 (AC-13): a merge of main whose conflict was resolved in docs/ keeps the
    review and says so once; a stale review never carries the note."""
    import os
    out = render(tmp_path, {"project_name": "demo"})
    _git(out, "init", "-q", "-b", "main")
    _git(out, "config", "user.email", "t@example.com")
    _git(out, "config", "user.name", "Test")
    (out / "app.py").write_text("x = 1\n")
    (out / "docs").mkdir(exist_ok=True)
    (out / "docs/guide.md").write_text("intro\nline\nend\n")
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "base")
    _git(out, "checkout", "-q", "-b", "feat")
    base = _git(out, "rev-parse", "HEAD").stdout.strip()
    pdir = out / ".process-work/plans"
    pdir.mkdir(parents=True, exist_ok=True)
    (pdir / "2026-12-09-feat.md").write_text(
        "# Feat\n\ntier: 2\nissue: #11\n\n## Decisions\n\n- ok\n\nAC-1: The reviewed change returns 2.\n")
    (out / "app.py").write_text("x = 2\n")
    (out / "docs/guide.md").write_text("intro\nfeat line\nend\n")
    (out / "tests").mkdir(exist_ok=True)
    (out / "tests/test_reviewed_change.py").write_text(
        'from app import x\n\ndef test_reviewed_change():\n    assert x == 2\n')
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "feat: change (#11)")
    head = _git(out, "rev-parse", "HEAD").stdout.strip()
    rep = out / ".process-work/reviews/r1.md"
    rep.parent.mkdir(parents=True, exist_ok=True)
    rep.write_text("review: feat\nwork: #11\n\nAC-1: tests/test_reviewed_change.py::test_reviewed_change\n")
    att = subprocess.run(
        [sys.executable, str(out / "scripts/process/attest.py"),
         "--work", "11", "--tier", "2", "--reviewer", "r", "--model", "claude-opus",
         "--independence", "bundle,non-implementing,cross-model", "--verdict", "pass",
         "--base", base, "--head", head, "--with", ".process-work/reviews/r1.md", "--commit"],
        cwd=out, capture_output=True, text=True)
    assert att.returncode == 0, att.stdout + att.stderr
    _git(out, "checkout", "-q", "main")
    (out / "docs/guide.md").write_text("intro\nmain line\nend\n")
    _git(out, "commit", "-qam", "main edits the guide")
    _git(out, "checkout", "-q", "feat")
    merged = subprocess.run(["git", "merge", "--no-edit", "main"], cwd=out, capture_output=True, text=True)
    assert merged.returncode != 0, merged.stdout
    (out / "docs/guide.md").write_text("intro\nfeat line\nmain line\nend\n")
    _git(out, "add", "docs/guide.md")
    _git(out, "commit", "-q", "--no-edit")
    env = {**os.environ, "PROCESS_PUSH_TARGETS": "refs/heads/main"}
    script = str(out / "scripts/process/check_review.py")
    ok = subprocess.run([sys.executable, script, str(out)], capture_output=True, text=True, env=env)
    assert ok.returncode == 0, ok.stdout + ok.stderr
    note = "conflict resolution in non-code paths kept the review: docs/guide.md"
    assert (ok.stdout + ok.stderr).count(note) == 1, ok.stdout + ok.stderr
    (out / "app.py").write_text("x = 3\n")
    _git(out, "commit", "-qam", "feat: unreviewed code")
    stale = subprocess.run([sys.executable, script, str(out)], capture_output=True, text=True, env=env)
    assert stale.returncode == 1 and note not in stale.stdout + stale.stderr, stale.stdout



def _sibling_push(root, code_issue: str) -> None:
    """`rule` (#99) merged on main; the branch adds `code` (`code_issue`) and REVIEW lines."""
    _archived_plan(root, "2026-07-04-rule.md", "tier: 2\nissue: #99\n")
    init_repo(root)
    _git(root, "checkout", "-q", "-b", "feature")
    _archived_plan(root, "2026-07-05-code.md", f"tier: 2\nissue: #{code_issue}\n")
    _journal(root, *{_review(work="99", tier="2"), _review(work=code_issue, tier="2")})
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "feat: code")


def test_bare_issue_review_clearing_several_plans_is_noted(render, tmp_path):
    # downstream #3282 AC-2: `work=99` clears every plan declaring #99 — said, not silent;
    # behaviour unchanged (a note, no block)
    out = render(tmp_path, {"project_name": "demo"})
    _sibling_push(out, "99")
    r = _run(out)
    assert "`REVIEW work=99` names an issue that 2 plans declare" in r.stdout, r.stdout
    assert "no clearing REVIEW" not in r.stdout, r.stdout


def test_bare_issue_review_of_one_plan_has_no_note(render, tmp_path):
    out = render(tmp_path, {"project_name": "demo"})
    _sibling_push(out, "98")
    r = _run(out)
    assert "names an issue that" not in r.stdout and "no clearing REVIEW" not in r.stdout, r.stdout


def test_bare_issue_review_of_plans_on_main_is_noted(render, tmp_path):
    # AC-2 (code review r1): both plans of #99 are on main; the push adds only the line
    out = render(tmp_path, {"project_name": "demo"})
    _archived_plan(out, "2026-07-04-rule.md", "tier: 2\nissue: #99\n")
    _archived_plan(out, "2026-07-05-code.md", "tier: 2\nissue: #99\n")
    init_repo(out)
    _git(out, "checkout", "-q", "-b", "feature")
    _journal(out, _review(work="99", tier="2"))
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "docs: review")
    r = _run(out)
    assert "`REVIEW work=99` names an issue that 2 plans declare" in r.stdout, r.stdout


def test_bare_issue_low_tier_pass_has_no_note(render, tmp_path):
    # a Tier 1 pass clears neither Tier 2 plan: no note that it clears both
    out = render(tmp_path, {"project_name": "demo"})
    _archived_plan(out, "2026-07-04-rule.md", "tier: 2\nissue: #99\n")
    init_repo(out)
    _git(out, "checkout", "-q", "-b", "feature")
    _archived_plan(out, "2026-07-05-code.md", "tier: 2\nissue: #99\n")
    _journal(out, _review(work="99", tier="1"))
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "feat: code")
    r = _run(out)
    assert "names an issue that" not in r.stdout, r.stdout


def test_bare_issue_pushed_low_tier_pass_beside_old_pass_has_no_note(render, tmp_path):
    # neon r2 minor: a Tier 2 `work=99` pass is already on main; the push adds only a Tier 1
    # one, which clears neither plan — the push brings no line that clears both: no note
    out = render(tmp_path, {"project_name": "demo"})
    _archived_plan(out, "2026-07-04-rule.md", "tier: 2\nissue: #99\n")
    _archived_plan(out, "2026-07-05-code.md", "tier: 2\nissue: #99\n")
    _journal(out, _review(work="99", tier="2"))
    init_repo(out)
    _git(out, "checkout", "-q", "-b", "feature")
    _journal(out, _review(work="99", tier="1", rnd="2"), name="2026-07-06.md")
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "docs: review")
    r = _run(out)
    assert "names an issue that" not in r.stdout, r.stdout
