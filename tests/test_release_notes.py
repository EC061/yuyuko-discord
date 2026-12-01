"""Unit tests for scripts/release_notes.py (no network calls)."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from typing import Any

import pytest

_SCRIPT_PATH = Path(__file__).resolve().parents[1] / "scripts" / "release_notes.py"
_SPEC = importlib.util.spec_from_file_location("release_notes", _SCRIPT_PATH)
assert _SPEC and _SPEC.loader
rn = importlib.util.module_from_spec(_SPEC)
sys.modules[_SPEC.name] = rn
_SPEC.loader.exec_module(rn)


class FakeGitHubHTTP:
    """Deterministic in-memory GitHub REST transport for tests."""

    def __init__(self, routes: dict[str, tuple[dict[str, str], Any] | Exception]) -> None:
        self.routes = routes
        self.calls: list[str] = []

    def __call__(self, url: str, headers: dict[str, str]) -> tuple[dict[str, str], Any]:
        self.calls.append(url)
        # Strip base URL for matching
        path = url.removeprefix("https://api.github.com")
        if path in self.routes:
            result = self.routes[path]
        else:
            # Also allow matching without query params when no exact match exists
            base_path = path.split("?", 1)[0]
            if base_path in self.routes:
                result = self.routes[base_path]
            else:
                raise rn.GitHubAPIError(f"HTTP 404: Not Found ({path})", status=404)
        if isinstance(result, Exception):
            raise result
        return result


def _make_commit(
    sha: str,
    subject: str,
    *,
    author_login: str = "EC061",
    author_name: str = "Edward",
) -> dict[str, Any]:
    return {
        "sha": sha,
        "commit": {
            "message": subject,
            "author": {"name": author_name},
        },
        "author": {"login": author_login},
    }


def _make_pr(
    number: int,
    title: str,
    *,
    body: str = "",
    author: str = "EC061",
    merged_at: str | None = "2026-11-30T12:00:00Z",
    base_ref: str = "dev",
    head_ref: str = "feat/demo",
    repo: str = "EC061/yuyuko-discord",
) -> dict[str, Any]:
    return {
        "number": number,
        "title": title,
        "html_url": f"https://github.com/{repo}/pull/{number}",
        "user": {"login": author},
        "merged_at": merged_at,
        "body": body,
        "base": {"ref": base_ref},
        "head": {"ref": head_ref},
    }


# ---------------------------------------------------------------------------
# Summary extraction tests
# ---------------------------------------------------------------------------


def test_extract_summary_strips_comments_footer_coauthor_and_test_sections() -> None:
    body = """
<!-- hidden PR template comment
multiline -->
## Summary
- Added **adaptive post-game layout** with foldable narrow cards.
- Removed horizontal overflow in `PostGameView.tsx`.

## Test plan
- [x] `npm test` passes
### Visual checks
- Checked 1920px and 420px

## Validation
- Ran pytest

## Verification
- Verified on Windows

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
🤖 Generated with [Claude Code](https://claude.com/claude-code)
"""
    summary = rn.extract_pr_summary(body)
    assert summary == (
        "- Added **adaptive post-game layout** with foldable narrow cards.\n"
        "- Removed horizontal overflow in `PostGameView.tsx`."
    )
    assert "hidden PR template" not in summary
    assert "Test plan" not in summary
    assert "Visual checks" not in summary
    assert "Validation" not in summary
    assert "Verification" not in summary
    assert "Co-Authored-By" not in summary
    assert "Claude Code" not in summary


def test_extract_summary_without_summary_heading_uses_first_block_and_bullets() -> None:
    body = """
Review follow-up to #53, fixing two gaps:

- Mark player `unavailable` on unexpected retry error.
- Mark player `unavailable` when no WG app id is configured.

`uv run pytest -q`: 77 passed.

🤖 Generated with [Claude Code](https://claude.com/claude-code)
"""
    summary = rn.extract_pr_summary(body)
    assert "Review follow-up to #53, fixing two gaps:" in summary
    assert "- Mark player `unavailable` on unexpected retry error." in summary
    assert "- Mark player `unavailable` when no WG app id is configured." in summary
    assert "77 passed" not in summary
    assert "Claude Code" not in summary


def test_extract_summary_caps_lines_and_characters_cleanly() -> None:
    many_bullets = "\n".join(
        f"- Bullet item number {i} with clear description." for i in range(1, 15)
    )
    summary = rn.extract_pr_summary(f"## Summary\n{many_bullets}")
    lines = [line for line in summary.splitlines() if line.strip()]
    assert len(lines) <= 6
    assert summary.endswith("…")

    long_para = "## Summary\n" + ("word " * 200) + "`unclosed_code_token_here`"
    capped = rn.extract_pr_summary(long_para, max_chars=120)
    assert len(capped) <= 120
    assert capped.endswith("…")
    assert capped.count("`") % 2 == 0


def test_extract_summary_empty_or_only_test_plan() -> None:
    assert rn.extract_pr_summary(None) == ""
    assert rn.extract_pr_summary("") == ""
    assert rn.extract_pr_summary("<!-- comment only -->\n## Test plan\n- ran tests") == ""


# ---------------------------------------------------------------------------
# Grouping & title cleaning tests
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("title", "expected_group", "expected_clean"),
    [
        ("feat(desktop): modern installer UI", rn.GROUP_FEATURES, "modern installer UI"),
        ("fix(radar): retry 504 errors", rn.GROUP_FIXES, "retry 504 errors"),
        ("security: tighten session cookie flags", rn.GROUP_FIXES, "tighten session cookie flags"),
        ("fix(security): validate replay uploader", rn.GROUP_FIXES, "validate replay uploader"),
        ("perf: parallelize WG stats requests", rn.GROUP_PERF, "parallelize WG stats requests"),
        ("ci: pin GitHub Actions to commit SHAs", rn.GROUP_CI, "pin GitHub Actions to commit SHAs"),
        ("build(docker): shrink runtime image", rn.GROUP_CI, "shrink runtime image"),
        ("docs: rewrite README for self-hosters", rn.GROUP_DOCS, "rewrite README for self-hosters"),
        ("refactor: split route handlers", rn.GROUP_OTHER, "split route handlers"),
        ("Update splash screen artwork", rn.GROUP_OTHER, "Update splash screen artwork"),
    ],
)
def test_type_grouping_and_title_cleaning(
    title: str, expected_group: str, expected_clean: str
) -> None:
    assert rn.classify_pr_group(title) == expected_group
    assert rn.clean_pr_title(title) == expected_clean


def test_group_ordering_by_merged_at() -> None:
    prs = [
        rn.PullRequestInfo(
            number=12,
            title="fix: second fix",
            url="https://github.com/o/r/pull/12",
            author="dev",
            merged_at="2026-11-30T15:00:00Z",
            body="Second fix summary.",
            base_ref="dev",
            head_ref="fix/2",
        ),
        rn.PullRequestInfo(
            number=10,
            title="fix: first fix",
            url="https://github.com/o/r/pull/10",
            author="dev",
            merged_at="2026-11-30T10:00:00Z",
            body="First fix summary.",
            base_ref="dev",
            head_ref="fix/1",
        ),
        rn.PullRequestInfo(
            number=11,
            title="feat: new widget",
            url="https://github.com/o/r/pull/11",
            author="dev",
            merged_at="2026-11-30T12:00:00Z",
            body="Widget summary.",
            base_ref="dev",
            head_ref="feat/widget",
        ),
    ]
    md = rn.render_release_notes(
        repo="o/r",
        channel="prod",
        version="1.0.0",
        compare_base="v0.9.0",
        compare_head="v1.0.0",
        short_sha="abcdef1",
        main_result=rn.CollectionResult(prs=prs),
    )
    assert md.index(rn.GROUP_FEATURES) < md.index(rn.GROUP_FIXES)
    assert md.index("first fix") < md.index("second fix")
    assert "## 水表警察 · WoWS Stats Police Desktop `v1.0.0`" in md
    assert "**Full diff:** https://github.com/o/r/compare/v0.9.0...v1.0.0" in md


# ---------------------------------------------------------------------------
# Promotion PR expansion, dedup, filtering, pagination tests
# ---------------------------------------------------------------------------


def test_promotion_pr_expansion_dedup_filtering_and_pagination() -> None:
    repo = "EC061/yuyuko-discord"
    # v0.0.4...v0.0.6 has two squash promotion commits: #49 (release/* -> main) and #51 (dev -> main).
    routes: dict[str, tuple[dict[str, str], Any]] = {
        f"/repos/{repo}/compare/v0.0.4...v0.0.6?per_page=100&page=1": (
            {},
            {
                "total_commits": 2,
                "commits": [
                    _make_commit("aaa4900", "release: promote dev to main (#49)"),
                    _make_commit("bbb5100", "ci: manual dev build trigger (#50) (#51)"),
                ],
            },
        ),
        # Squash commit -> promotion PR #49
        f"/repos/{repo}/commits/aaa4900/pulls": (
            {},
            [
                _make_pr(
                    49,
                    "release: promote dev to main",
                    base_ref="main",
                    head_ref="release/dev-to-main-2026-11-30",
                    merged_at="2026-11-30T20:00:00Z",
                ),
            ],
        ),
        # Squash commit -> promotion PR #51
        f"/repos/{repo}/commits/bbb5100/pulls": (
            {},
            [
                _make_pr(
                    51,
                    "release: promote dev to main",
                    base_ref="main",
                    head_ref="dev",
                    merged_at="2026-11-30T23:00:00Z",
                ),
            ],
        ),
        # PR #49 commits paginated across 2 pages!
        f"/repos/{repo}/pulls/49/commits?per_page=100": (
            {
                "Link": f'<https://api.github.com/repos/{repo}/pulls/49/commits?per_page=100&page=2>; rel="next"'
            },
            [
                _make_commit("c370000", "fix: retry WG 504 (#37)"),
                _make_commit("c37dup0", "fix: retry WG 504 follow-up (#37)"),  # duplicate PR #37
                _make_commit(
                    "cdep000",
                    "build(deps): bump actions/checkout (#99)",
                    author_login="dependabot[bot]",
                ),
                _make_commit(
                    "cbot000",
                    "chore(release): bump version [skip ci]",
                    author_login="github-actions[bot]",
                ),
            ],
        ),
        f"/repos/{repo}/pulls/49/commits?per_page=100&page=2": (
            {},
            [
                _make_commit("c460000", "fix(security): harden API rate limits (#46)"),
                # Self-referencing merge commit inside PR #49 (must NOT loop infinitely)
                _make_commit("cmerge0", "Merge origin/main into release/dev-to-main-2026-11-30"),
            ],
        ),
        # PR #51 commits (one commit whose /pulls returns empty -> tests (#50) fallback!)
        f"/repos/{repo}/pulls/51/commits?per_page=100": (
            {},
            [
                _make_commit("c500000", "ci: manual dev build trigger + key rotation docs (#50)"),
            ],
        ),
        # Leaf commit -> PR mappings
        f"/repos/{repo}/commits/c370000/pulls": (
            {},
            [
                # Include an unmerged closed PR that must be ignored
                _make_pr(999, "fix: abandoned attempt", merged_at=None),
                _make_pr(
                    37,
                    "fix: retry WG 504",
                    body="## Summary\nRetries WG 504 errors with backoff.",
                    merged_at="2026-11-30T10:00:00Z",
                ),
            ],
        ),
        f"/repos/{repo}/commits/c37dup0/pulls": (
            {},
            [
                _make_pr(
                    37,
                    "fix: retry WG 504",
                    body="## Summary\nRetries WG 504 errors with backoff.",
                    merged_at="2026-11-30T10:00:00Z",
                ),
            ],
        ),
        f"/repos/{repo}/commits/c460000/pulls": (
            {},
            [
                _make_pr(
                    46,
                    "fix(security): harden API rate limits",
                    body="## Summary\nAdds request body caps and rate limiting.",
                    merged_at="2026-11-30T11:00:00Z",
                ),
            ],
        ),
        f"/repos/{repo}/commits/cmerge0/pulls": (
            {},
            [
                _make_pr(
                    49,
                    "release: promote dev to main",
                    base_ref="main",
                    head_ref="release/dev-to-main-2026-11-30",
                    merged_at="2026-11-30T20:00:00Z",
                ),
            ],
        ),
        # Empty /pulls for c500000 -> exercises (#50) fallback via GET /pulls/50
        f"/repos/{repo}/commits/c500000/pulls": ({}, []),
        f"/repos/{repo}/pulls/50": (
            {},
            _make_pr(
                50,
                "ci: manual dev build trigger + key rotation docs",
                body="## Summary\nAllows manual workflow_dispatch on dev.",
                merged_at="2026-11-30T22:30:00Z",
            ),
        ),
    }

    fake = FakeGitHubHTTP(routes)
    client = rn.GitHubClient(repo=repo, token="test-token", http_get=fake)

    md = rn.generate_release_notes(
        repo=repo,
        base="v0.0.4",
        head="v0.0.6",
        channel="prod",
        version="0.0.6",
        client=client,
        git_runner=lambda args: "bbb5100" if "--short" in args else None,
    )

    # All leaf PRs present, deduplicated, grouped correctly
    assert md.count("[#37]") == 1
    assert "[#46]" in md
    assert "[#50]" in md
    assert "Retries WG 504 errors with backoff." in md
    assert "Adds request body caps and rate limiting." in md
    assert "Allows manual workflow_dispatch on dev." in md

    # Filtered items absent
    assert "#99" not in md
    assert "#999" not in md
    assert "bump version" not in md

    # Promotion footer mentions both #49 and #51
    assert "Promoted via [#49]" in md
    assert "[#51]" in md
    assert "**Full diff:** https://github.com/EC061/yuyuko-discord/compare/v0.0.4...v0.0.6" in md


def test_promotion_expansion_respects_depth_limit() -> None:
    repo = "o/r"
    # Chain of 4 nested promotions: P1 -> P2 -> P3 -> P4 -> Leaf5
    # With depth limit 3: P1 (depth 0) -> P2 (1) -> P3 (2) -> P4 (3, NOT expanded further)
    routes: dict[str, tuple[dict[str, str], Any]] = {
        f"/repos/{repo}/compare/a...b?per_page=100&page=1": (
            {},
            {"total_commits": 1, "commits": [_make_commit("sha1", "promo 1 (#1)")]},
        ),
        f"/repos/{repo}/commits/sha1/pulls": (
            {},
            [_make_pr(1, "release: p1", base_ref="main", head_ref="release/1", repo=repo)],
        ),
        f"/repos/{repo}/pulls/1/commits?per_page=100": (
            {},
            [_make_commit("sha2", "promo 2 (#2)")],
        ),
        f"/repos/{repo}/commits/sha2/pulls": (
            {},
            [_make_pr(2, "release: p2", base_ref="main", head_ref="release/2", repo=repo)],
        ),
        f"/repos/{repo}/pulls/2/commits?per_page=100": (
            {},
            [_make_commit("sha3", "promo 3 (#3)")],
        ),
        f"/repos/{repo}/commits/sha3/pulls": (
            {},
            [_make_pr(3, "release: p3", base_ref="main", head_ref="release/3", repo=repo)],
        ),
        f"/repos/{repo}/pulls/3/commits?per_page=100": (
            {},
            [_make_commit("sha4", "promo 4 (#4)")],
        ),
        f"/repos/{repo}/commits/sha4/pulls": (
            {},
            [_make_pr(4, "release: p4", base_ref="main", head_ref="release/4", repo=repo)],
        ),
    }

    client = rn.GitHubClient(repo=repo, http_get=FakeGitHubHTTP(routes))
    res = rn.collect_release_prs(client, "a", "b")
    assert [p.number for p in res.promotion_prs] == [1, 2, 3]
    assert [p.number for p in res.prs] == [4]


# ---------------------------------------------------------------------------
# Dev channel --since-prod, collapsing, and size truncation tests
# ---------------------------------------------------------------------------


def test_dev_channel_since_prod_section() -> None:
    repo = "EC061/yuyuko-discord"
    routes: dict[str, tuple[dict[str, str], Any]] = {
        # Delta since previous dev tag: only PR #54
        f"/repos/{repo}/compare/prevdev...deadbeef?per_page=100&page=1": (
            {},
            {
                "total_commits": 1,
                "commits": [_make_commit("deadbeef", "fix(desktop): responsive boards (#54)")],
            },
        ),
        # Everything since prod v0.0.6: PR #52 and PR #54
        f"/repos/{repo}/compare/v0.0.6...deadbeef?per_page=100&page=1": (
            {},
            {
                "total_commits": 2,
                "commits": [
                    _make_commit("1111111", "ci: reset dev counter (#52)"),
                    _make_commit("deadbeef", "fix(desktop): responsive boards (#54)"),
                ],
            },
        ),
        f"/repos/{repo}/commits/deadbeef/pulls": (
            {},
            [
                _make_pr(
                    54,
                    "fix(desktop): responsive boards",
                    body="## Summary\nBoards adapt cleanly to container width.",
                    merged_at="2026-12-01T03:45:00Z",
                )
            ],
        ),
        f"/repos/{repo}/commits/1111111/pulls": (
            {},
            [
                _make_pr(
                    52,
                    "ci: reset dev counter",
                    body="## Summary\nResets -dev.N per version.",
                    merged_at="2026-11-30T23:30:00Z",
                )
            ],
        ),
    }

    client = rn.GitHubClient(repo=repo, http_get=FakeGitHubHTTP(routes))
    md = rn.generate_release_notes(
        repo=repo,
        base="prevdev",
        head="deadbeef",
        channel="dev",
        version="0.0.7-dev.4",
        since_prod="v0.0.6",
        client=client,
        git_runner=lambda args: "deadbee" if "--short" in args else None,
    )

    assert "## 水表警察 Dev (`0.0.7-dev.4`)" in md
    assert "### 尚未发布到正式版 / Not yet in production" in md
    assert "Boards adapt cleanly to container width." in md
    # Compact since-prod section has both PR titles, without PR #52's body summary
    since_prod_block = md.split("### 尚未发布到正式版 / Not yet in production", 1)[1]
    assert "[#52]" in since_prod_block
    assert "[#54]" in since_prod_block
    assert "Resets -dev.N per version." not in since_prod_block
    assert "commit `deadbee`" in md


def test_long_output_collapses_summaries_while_keeping_titles_visible() -> None:
    prs = [
        rn.PullRequestInfo(
            number=i,
            title=f"feat: feature number {i}",
            url=f"https://github.com/o/r/pull/{i}",
            author="dev",
            merged_at=f"2026-11-30T{10 + i:02d}:00:00Z",
            body="## Summary\n" + "\n".join(f"- Detail line {j} for PR {i}." for j in range(1, 6)),
            base_ref="dev",
            head_ref=f"feat/{i}",
        )
        for i in range(1, 10)
    ]
    md = rn.render_release_notes(
        repo="o/r",
        channel="prod",
        version="0.1.0",
        compare_base="v0.0.9",
        compare_head="v0.1.0",
        short_sha="1234567",
        main_result=rn.CollectionResult(prs=prs),
    )

    assert "<details>" in md
    assert "</details>" in md
    # Every title appears BEFORE <details> so titles always stay visible
    before_details = md.split("<details>", 1)[0]
    for i in range(1, 10):
        assert f"feature number {i}" in before_details


def test_release_body_truncation_respects_max_body_chars() -> None:
    prs = [
        rn.PullRequestInfo(
            number=i,
            title=f"feat: feature number {i}",
            url=f"https://github.com/o/r/pull/{i}",
            author="dev",
            merged_at=f"2026-11-30T00:{i:02d}:00Z",
            body="## Summary\n" + ("Long summary description text. " * 25),
            base_ref="dev",
            head_ref=f"feat/{i}",
        )
        for i in range(1, 30)
    ]
    md = rn.render_release_notes(
        repo="o/r",
        channel="prod",
        version="0.2.0",
        compare_base="v0.1.0",
        compare_head="v0.2.0",
        short_sha="1234567",
        main_result=rn.CollectionResult(prs=prs),
        max_body_chars=1200,
    )
    assert len(md) <= 1200
    assert "self-hosters can configure their Server URL" in md


# ---------------------------------------------------------------------------
# Fallback behavior tests
# ---------------------------------------------------------------------------


def test_api_error_falls_back_to_git_commit_subjects() -> None:
    repo = "EC061/yuyuko-discord"
    fake = FakeGitHubHTTP(
        {
            f"/repos/{repo}/compare/v0.0.5...v0.0.6?per_page=100&page=1": rn.GitHubAPIError(
                "HTTP 403: API rate limit exceeded", status=403
            )
        }
    )
    client = rn.GitHubClient(repo=repo, http_get=fake)

    def fake_git(args: list[str]) -> str | None:
        if "log" in args:
            return "- fix: retry WG 504 (1234567)\n- docs: update README (abcdef0)"
        if "--short" in args:
            return "abcdef0"
        return None

    md = rn.generate_release_notes(
        repo=repo,
        base="v0.0.5",
        head="v0.0.6",
        channel="prod",
        version="0.0.6",
        client=client,
        git_runner=fake_git,
    )

    assert "Fallback changelog" in md
    assert "403" in md
    assert "- fix: retry WG 504 (1234567)" in md
    assert "- docs: update README (abcdef0)" in md
    assert "## 水表警察 · WoWS Stats Police Desktop `v0.0.6`" in md
    assert "self-hosters can configure their Server URL" in md


def test_compare_250_commit_cap_is_noted() -> None:
    repo = "o/r"
    routes: dict[str, tuple[dict[str, str], Any]] = {
        f"/repos/{repo}/compare/v0.1.0...v0.2.0?per_page=100&page=1": (
            {},
            {
                "total_commits": 310,
                "commits": [_make_commit("abc1234", "feat: something (#1)")],
            },
        ),
        f"/repos/{repo}/commits/abc1234/pulls": (
            {},
            [_make_pr(1, "feat: something", body="Summary text.", repo=repo)],
        ),
    }
    client = rn.GitHubClient(repo=repo, http_get=FakeGitHubHTTP(routes))
    md = rn.generate_release_notes(
        repo=repo,
        base="v0.1.0",
        head="v0.2.0",
        channel="prod",
        version="0.2.0",
        client=client,
        git_runner=lambda args: "abc1234",
    )
    assert "250 commits" in md
    assert "1 of 310 commits" in md
