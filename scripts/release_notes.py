#!/usr/bin/env python3
"""Generate detailed GitHub release notes from PRs between two refs.

Uses only the Python standard library (Python 3.11+) so it runs in CI and locally
without extra dependencies.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

GROUP_FEATURES = "✨ 新功能 / Features"
GROUP_FIXES = "🐛 修复 / Fixes"
GROUP_PERF = "⚡ 性能 / Performance"
GROUP_CI = "🛠 构建与部署 / CI & Deploy"
GROUP_DOCS = "📝 文档 / Docs"
GROUP_OTHER = "其他 / Other"

GROUP_ORDER: tuple[str, ...] = (
    GROUP_FEATURES,
    GROUP_FIXES,
    GROUP_PERF,
    GROUP_CI,
    GROUP_DOCS,
    GROUP_OTHER,
)

COMPARE_COMMIT_CAP = 250
MAX_PROMOTION_DEPTH = 3
DEFAULT_SUMMARY_MAX_LINES = 6
DEFAULT_SUMMARY_MAX_CHARS = 600
COLLAPSE_LINE_THRESHOLD = 40
MAX_RELEASE_BODY_CHARS = 120_000

_CONVENTIONAL_TITLE_RE = re.compile(
    r"^(?P<type>[a-zA-Z][a-zA-Z0-9_-]*)(?:\((?P<scope>[^)]*)\))?(?P<breaking>!)?:\s*(?P<desc>.+)$"
)
_HEADING_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*#*$")
_EXCLUDED_HEADING_RE = re.compile(
    r"^(?:test(?:\s*plan|s|ing)?|validation|verification|how\s+to\s+test|not\s+verified)\b",
    re.IGNORECASE,
)
_SUMMARY_HEADING_RE = re.compile(r"^summary\b", re.IGNORECASE)
_CLAUDE_FOOTER_RE = re.compile(
    r"^\s*(?:🤖\s*)?Generated\s+with\s+\[?Claude\s+Code\]?.*$",
    re.IGNORECASE,
)
_CO_AUTHORED_RE = re.compile(r"^\s*Co-Authored-By:.*$", re.IGNORECASE)
_HR_RE = re.compile(r"^\s*(?:[-*_]\s*){3,}$")
_BULLET_RE = re.compile(r"^\s*(?:[-*+]|\d+\.)\s+")
_LINK_NEXT_RE = re.compile(r'<([^>]+)>;\s*rel="next"')
_PR_NUM_RE = re.compile(r"\(#(\d+)\)")
_TRAILING_PR_NUM_RE = re.compile(r"\(#(\d+)\)\s*$")
_WORKFLOW_BUMP_RE = re.compile(
    r"^(?:(?:chore|build)(?:\(release\))?:\s*(?:bump|release|update\s+version)\b"
    r"|bump\s+version\b"
    r"|release\s+v?\d+\.\d+\.\d+\b"
    r"|v?\d+\.\d+\.\d+(?:-[0-9A-Za-z.]+)?$)",
    re.IGNORECASE,
)
_MERGE_COMMIT_RE = re.compile(
    r"^Merge\s+(?:branch|remote-tracking\s+branch|pull\s+request|tag|origin/)",
    re.IGNORECASE,
)
_HEX_SHA_RE = re.compile(r"^[0-9a-fA-F]{7,40}$")

HttpGetFn = Callable[[str, dict[str, str]], tuple[dict[str, str], Any]]
GitRunnerFn = Callable[[list[str]], str | None]


class GitHubAPIError(RuntimeError):
    """Raised when a GitHub REST API request fails."""

    def __init__(self, message: str, *, status: int | None = None) -> None:
        super().__init__(message)
        self.status = status


@dataclass(frozen=True)
class CommitInfo:
    sha: str
    subject: str
    author_login: str = ""
    author_name: str = ""


@dataclass(frozen=True)
class PullRequestInfo:
    number: int
    title: str
    url: str
    author: str
    merged_at: str
    body: str
    base_ref: str
    head_ref: str


@dataclass
class CollectionResult:
    prs: list[PullRequestInfo] = field(default_factory=list)
    promotion_prs: list[PullRequestInfo] = field(default_factory=list)
    unmatched_commits: list[CommitInfo] = field(default_factory=list)
    compare_total_commits: int = 0
    compare_returned_commits: int = 0
    compare_capped: bool = False
    fallback_reason: str | None = None
    fallback_commits: list[str] = field(default_factory=list)


def _default_git_runner(args: list[str]) -> str | None:
    try:
        proc = subprocess.run(
            ["git", *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
            timeout=15,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode != 0:
        return None
    return proc.stdout.strip()


def _parse_next_link(link_header: str) -> str | None:
    if not link_header:
        return None
    match = _LINK_NEXT_RE.search(link_header)
    return match.group(1) if match else None


class GitHubClient:
    """Minimal stdlib GitHub REST client with pagination and injectable HTTP layer."""

    def __init__(
        self,
        repo: str,
        token: str | None = None,
        *,
        api_base: str = "https://api.github.com",
        http_get: HttpGetFn | None = None,
        timeout: float = 20.0,
    ) -> None:
        self.repo = repo.strip("/")
        self.token = token.strip() if token else None
        self.api_base = api_base.rstrip("/")
        self.timeout = timeout
        self._http_get = http_get or self._urllib_get
        self._commit_pulls_cache: dict[str, list[dict[str, Any]]] = {}
        self._pull_cache: dict[int, dict[str, Any]] = {}
        self._pull_commits_cache: dict[int, list[dict[str, Any]]] = {}

    def _headers(self) -> dict[str, str]:
        headers = {
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "yuyuko-discord-release-notes",
        }
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        return headers

    def _urllib_get(self, url: str, headers: dict[str, str]) -> tuple[dict[str, str], Any]:
        req = urllib.request.Request(url, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                resp_headers = {k.lower(): v for k, v in resp.headers.items()}
                raw = resp.read().decode("utf-8", errors="replace")
                data = json.loads(raw) if raw else None
                return resp_headers, data
        except urllib.error.HTTPError as exc:
            detail = ""
            try:
                err_body = exc.read().decode("utf-8", errors="replace")
                parsed = json.loads(err_body)
                if isinstance(parsed, dict) and parsed.get("message"):
                    detail = f": {parsed['message']}"
            except Exception:
                pass
            raise GitHubAPIError(f"HTTP {exc.code}{detail}", status=exc.code) from exc
        except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError) as exc:
            raise GitHubAPIError(str(exc)) from exc

    def _request(self, url: str) -> tuple[dict[str, str], Any]:
        try:
            headers, data = self._http_get(url, self._headers())
        except GitHubAPIError:
            raise
        except Exception as exc:
            raise GitHubAPIError(str(exc)) from exc
        normalized = {k.lower(): v for k, v in headers.items()}
        return normalized, data

    def _build_url(self, path: str, params: dict[str, str] | None = None) -> str:
        url = path if path.startswith(("http://", "https://")) else f"{self.api_base}{path}"
        if params:
            sep = "&" if "?" in url else "?"
            url = f"{url}{sep}{urllib.parse.urlencode(params)}"
        return url

    def get_json(self, path: str, params: dict[str, str] | None = None) -> Any:
        _, data = self._request(self._build_url(path, params))
        return data

    def get_paginated(
        self,
        path: str,
        params: dict[str, str] | None = None,
        *,
        max_pages: int = 50,
    ) -> list[Any]:
        query = {"per_page": "100", **(params or {})}
        url: str | None = self._build_url(path, query)
        items: list[Any] = []
        for _ in range(max_pages):
            if not url:
                break
            headers, data = self._request(url)
            if isinstance(data, list):
                items.extend(data)
            else:
                raise GitHubAPIError(f"Expected list response from {url}")
            url = _parse_next_link(headers.get("link", ""))
        return items

    def compare_commits(self, base: str, head: str) -> tuple[list[dict[str, Any]], int, bool]:
        base_q = urllib.parse.quote(base, safe="/")
        head_q = urllib.parse.quote(head, safe="/")
        path = f"/repos/{self.repo}/compare/{base_q}...{head_q}"
        url: str | None = self._build_url(path, {"per_page": "100", "page": "1"})

        commits: list[dict[str, Any]] = []
        total_commits = 0
        page = 1

        while url and page <= 10:
            headers, data = self._request(url)
            if not isinstance(data, dict):
                raise GitHubAPIError(f"Unexpected compare payload from {url}")
            batch = data.get("commits")
            if not isinstance(batch, list):
                batch = []
            if page == 1:
                total_commits = int(data.get("total_commits", len(batch)))
            commits.extend(batch)

            next_url = _parse_next_link(headers.get("link", ""))
            if next_url:
                url = next_url
                page += 1
            elif len(batch) == 100 and len(commits) < min(total_commits, COMPARE_COMMIT_CAP):
                page += 1
                url = self._build_url(path, {"per_page": "100", "page": str(page)})
            else:
                break

        capped = total_commits > len(commits)
        return commits, total_commits, capped

    def get_commit_pulls(self, sha: str) -> list[dict[str, Any]]:
        if sha not in self._commit_pulls_cache:
            self._commit_pulls_cache[sha] = self.get_paginated(
                f"/repos/{self.repo}/commits/{sha}/pulls"
            )
        return self._commit_pulls_cache[sha]

    def get_pull(self, number: int) -> dict[str, Any]:
        if number not in self._pull_cache:
            data = self.get_json(f"/repos/{self.repo}/pulls/{number}")
            if not isinstance(data, dict):
                raise GitHubAPIError(f"Unexpected pull payload for #{number}")
            self._pull_cache[number] = data
        return self._pull_cache[number]

    def get_pull_commits(self, number: int) -> list[dict[str, Any]]:
        if number not in self._pull_commits_cache:
            self._pull_commits_cache[number] = self.get_paginated(
                f"/repos/{self.repo}/pulls/{number}/commits"
            )
        return self._pull_commits_cache[number]


def _commit_from_api(raw: dict[str, Any]) -> CommitInfo:
    sha = str(raw.get("sha") or "")
    commit_obj = raw.get("commit") if isinstance(raw.get("commit"), dict) else {}
    message = str(commit_obj.get("message") or "")
    subject = message.splitlines()[0].strip() if message else ""
    author_obj = raw.get("author") if isinstance(raw.get("author"), dict) else {}
    author_login = str(author_obj.get("login") or "")
    commit_author = commit_obj.get("author") if isinstance(commit_obj.get("author"), dict) else {}
    author_name = str(commit_author.get("name") or "")
    return CommitInfo(
        sha=sha,
        subject=subject,
        author_login=author_login,
        author_name=author_name,
    )


def _pr_from_api(raw: dict[str, Any]) -> PullRequestInfo:
    user = raw.get("user") if isinstance(raw.get("user"), dict) else {}
    base = raw.get("base") if isinstance(raw.get("base"), dict) else {}
    head = raw.get("head") if isinstance(raw.get("head"), dict) else {}
    return PullRequestInfo(
        number=int(raw["number"]),
        title=str(raw.get("title") or "").strip(),
        url=str(raw.get("html_url") or ""),
        author=str(user.get("login") or ""),
        merged_at=str(raw.get("merged_at") or ""),
        body=str(raw.get("body") or ""),
        base_ref=str(base.get("ref") or ""),
        head_ref=str(head.get("ref") or ""),
    )


def is_promotion_pr(pr: PullRequestInfo) -> bool:
    """Return True if the PR promotes dev or a release/* branch into main."""
    return pr.base_ref == "main" and (pr.head_ref == "dev" or pr.head_ref.startswith("release/"))


def is_dependabot_pr(pr: PullRequestInfo) -> bool:
    login = pr.author.lower()
    if login in {"dependabot[bot]", "dependabot", "dependabot-preview[bot]"}:
        return True
    return pr.head_ref.lower().startswith("dependabot/")


def is_workflow_release_commit(commit: CommitInfo) -> bool:
    author_low = commit.author_login.lower()
    name_low = commit.author_name.lower()
    is_bot = author_low in {"github-actions[bot]", "github-actions"} or name_low in {
        "github-actions[bot]",
        "github-actions",
    }
    subject = commit.subject.strip()
    if is_bot and ("[skip ci]" in subject.lower() or _WORKFLOW_BUMP_RE.match(subject)):
        return True
    return bool(
        re.match(r"^chore\(release\):\s*(?:bump|release|auto-?bump)\b", subject, re.IGNORECASE)
    )


def is_ignored_pr(pr: PullRequestInfo) -> bool:
    if is_dependabot_pr(pr):
        return True
    return bool(
        pr.author.lower() in {"github-actions[bot]", "github-actions"}
        and _WORKFLOW_BUMP_RE.match(pr.title)
    )


def is_merge_commit_subject(subject: str) -> bool:
    return bool(_MERGE_COMMIT_RE.match(subject.strip()))


def extract_pr_numbers_from_subject(subject: str) -> list[int]:
    """Extract PR numbers referenced as (#NN) in a commit subject, trailing one first."""
    ordered: list[int] = []
    trailing = _TRAILING_PR_NUM_RE.search(subject)
    if trailing:
        ordered.append(int(trailing.group(1)))
    for match in reversed(list(_PR_NUM_RE.finditer(subject))):
        num = int(match.group(1))
        if num not in ordered:
            ordered.append(num)
    return ordered


def resolve_github_ref(ref: str, *, git_runner: GitRunnerFn = _default_git_runner) -> str:
    """Convert local-only git refs (e.g. origin/dev, HEAD) into refs GitHub understands."""
    cleaned = ref.strip()
    if not cleaned:
        return ""
    if cleaned == "HEAD":
        sha = git_runner(["rev-parse", "--verify", "HEAD"])
        return sha or cleaned
    if cleaned.startswith(("refs/remotes/origin/", "origin/")):
        sha = git_runner(["rev-parse", "--verify", f"{cleaned}^{{commit}}"])
        if sha:
            return sha
        if cleaned.startswith("refs/remotes/origin/"):
            return cleaned.removeprefix("refs/remotes/origin/")
        return cleaned.removeprefix("origin/")
    return cleaned


def resolve_short_sha(
    head: str,
    *,
    commits: list[CommitInfo] | None = None,
    git_runner: GitRunnerFn = _default_git_runner,
) -> str:
    if commits:
        last_sha = commits[-1].sha
        if last_sha:
            return last_sha[:7]
    if head:
        short = git_runner(["rev-parse", "--short", head])
        if short:
            return short
        if _HEX_SHA_RE.match(head):
            return head[:7]
    short = git_runner(["rev-parse", "--short", "HEAD"])
    return short or (head[:7] if head else "unknown")


def _fallback_git_commits(
    base: str,
    head: str,
    *,
    git_runner: GitRunnerFn = _default_git_runner,
    limit: int = 40,
) -> list[str]:
    if base and head:
        out = git_runner(
            ["log", "--no-merges", "--pretty=format:- %s (%h)", f"{base}..{head}", "-n", str(limit)]
        )
        if out:
            return [line for line in out.splitlines() if line.strip()]
    if head:
        out = git_runner(
            ["log", "--no-merges", "--pretty=format:- %s (%h)", head, "-n", str(min(limit, 20))]
        )
        if out:
            return [line for line in out.splitlines() if line.strip()]
    out = git_runner(["log", "--no-merges", "--pretty=format:- %s (%h)", "-n", "20"])
    if out:
        return [line for line in out.splitlines() if line.strip()]
    return []


def _resolve_commit_prs(
    client: GitHubClient,
    commit: CommitInfo,
) -> tuple[list[PullRequestInfo], bool]:
    """Return (merged PRs for commit, api_error_occurred)."""
    api_failed = False
    merged_prs: list[PullRequestInfo] = []

    if commit.sha:
        try:
            raw_prs = client.get_commit_pulls(commit.sha)
            merged_prs = [_pr_from_api(p) for p in raw_prs if p.get("merged_at")]
        except GitHubAPIError as exc:
            api_failed = True
            print(
                f"Warning: failed to query PRs for commit {commit.sha[:7]}: {exc}",
                file=sys.stderr,
            )

    if merged_prs:
        return merged_prs, False

    for pr_num in extract_pr_numbers_from_subject(commit.subject):
        try:
            raw_pr = client.get_pull(pr_num)
        except GitHubAPIError as exc:
            api_failed = True
            print(
                f"Warning: failed to fetch fallback PR #{pr_num}: {exc}",
                file=sys.stderr,
            )
            continue
        if raw_pr.get("merged_at"):
            return [_pr_from_api(raw_pr)], False

    return [], api_failed


def collect_release_prs(
    client: GitHubClient,
    base: str,
    head: str,
    *,
    raw_base: str | None = None,
    raw_head: str | None = None,
    max_promotion_depth: int = MAX_PROMOTION_DEPTH,
    git_runner: GitRunnerFn = _default_git_runner,
) -> CollectionResult:
    """Collect leaf PRs between base and head, expanding promotion PRs recursively."""
    result = CollectionResult()
    if not base or not head:
        result.fallback_reason = "missing base or head ref"
        result.fallback_commits = _fallback_git_commits(
            raw_base or base, raw_head or head, git_runner=git_runner
        )
        return result

    try:
        raw_commits, total_commits, capped = client.compare_commits(base, head)
    except GitHubAPIError as exc:
        print(
            f"Warning: GitHub compare API failed ({exc}); using git log fallback.", file=sys.stderr
        )
        result.fallback_reason = f"GitHub API unavailable: {exc}"
        result.fallback_commits = _fallback_git_commits(
            raw_base or base, raw_head or head, git_runner=git_runner
        )
        return result

    commits = [_commit_from_api(c) for c in raw_commits]
    result.compare_total_commits = total_commits
    result.compare_returned_commits = len(commits)
    result.compare_capped = capped

    leaf_prs: dict[int, PullRequestInfo] = {}
    promotion_prs: dict[int, PullRequestInfo] = {}
    visited_prs: set[int] = set()
    unmatched_commits: list[CommitInfo] = []
    top_level_api_failures = 0
    top_level_candidates = 0

    def process_commits(commit_list: list[CommitInfo], depth: int) -> None:
        nonlocal top_level_api_failures, top_level_candidates
        for commit in commit_list:
            if is_workflow_release_commit(commit):
                continue
            if commit.author_login.lower() in {"dependabot[bot]", "dependabot"}:
                continue

            if depth == 0:
                top_level_candidates += 1

            prs, api_failed = _resolve_commit_prs(client, commit)
            if api_failed and depth == 0:
                top_level_api_failures += 1

            if not prs:
                if depth == 0 and not is_merge_commit_subject(commit.subject):
                    unmatched_commits.append(commit)
                continue

            for pr in prs:
                if pr.number in visited_prs:
                    continue
                visited_prs.add(pr.number)

                if is_promotion_pr(pr) and depth < max_promotion_depth:
                    promotion_prs[pr.number] = pr
                    try:
                        child_raw_commits = client.get_pull_commits(pr.number)
                    except GitHubAPIError as exc:
                        print(
                            f"Warning: failed to list commits for promotion PR #{pr.number}: {exc}",
                            file=sys.stderr,
                        )
                        if not is_ignored_pr(pr):
                            leaf_prs[pr.number] = pr
                        continue
                    child_commits = [_commit_from_api(c) for c in child_raw_commits]
                    process_commits(child_commits, depth + 1)
                else:
                    if not is_ignored_pr(pr):
                        leaf_prs[pr.number] = pr

    process_commits(commits, depth=0)

    if (
        top_level_candidates > 0
        and not leaf_prs
        and not promotion_prs
        and top_level_api_failures == top_level_candidates
    ):
        result.fallback_reason = "GitHub PR lookup API failed for all commits"
        result.fallback_commits = [
            f"- {c.subject} ({c.sha[:7]})"
            for c in commits
            if c.subject and not is_merge_commit_subject(c.subject)
        ]
        return result

    result.prs = sorted(leaf_prs.values(), key=lambda p: (p.merged_at or "", p.number))
    result.promotion_prs = sorted(promotion_prs.values(), key=lambda p: p.number)
    result.unmatched_commits = unmatched_commits
    return result


def parse_conventional_title(title: str) -> tuple[str | None, str | None, str]:
    """Return (type, scope, description) parsed from a conventional-commit PR title."""
    stripped = title.strip()
    match = _CONVENTIONAL_TITLE_RE.match(stripped)
    if not match:
        return None, None, stripped
    commit_type = match.group("type").lower()
    scope = (match.group("scope") or "").strip().lower() or None
    desc = match.group("desc").strip()
    return commit_type, scope, desc


def classify_pr_group(title: str) -> str:
    """Map a PR title to its release-notes category."""
    commit_type, scope, _ = parse_conventional_title(title)
    if commit_type == "feat":
        return GROUP_FEATURES
    if commit_type in {"fix", "security"}:
        return GROUP_FIXES
    if scope and "security" in scope and commit_type == "fix":
        return GROUP_FIXES
    if commit_type == "perf":
        return GROUP_PERF
    if commit_type in {"ci", "build"}:
        return GROUP_CI
    if commit_type == "docs":
        return GROUP_DOCS
    return GROUP_OTHER


def clean_pr_title(title: str, pr_number: int | None = None) -> str:
    """Return PR title without conventional-commit type prefix or redundant (#NN)."""
    _, _, desc = parse_conventional_title(title)
    if pr_number is not None:
        desc = re.sub(rf"\s*\(#{pr_number}\)\s*$", "", desc).strip()
    return desc or title.strip()


def _truncate_text(text: str, max_chars: int) -> str:
    if len(text) <= max_chars:
        return text
    if max_chars <= 1:
        return "…"
    cut = text[: max_chars - 1].rstrip()
    # Prefer breaking on whitespace when there's a nearby space (good for English prose)
    last_space = cut.rfind(" ")
    if last_space > max(20, int(len(cut) * 0.65)):
        cut = cut[:last_space].rstrip()
    # Avoid leaving unclosed inline markdown spans (`code` or **bold**)
    if cut.count("`") % 2 == 1:
        idx = cut.rfind("`")
        if idx > 0:
            cut = cut[:idx].rstrip()
    if cut.count("**") % 2 == 1:
        idx = cut.rfind("**")
        if idx > 0:
            cut = cut[:idx].rstrip()
    cut = cut.rstrip(" ,;:-(")
    return f"{cut}…"


def _cap_summary_lines(lines: list[str], *, max_lines: int, max_chars: int) -> str:
    """Cap summary lines to max_lines and max_chars while keeping bullets clean."""
    # Trim leading/trailing blank lines and collapse consecutive blank lines.
    cleaned: list[str] = []
    for raw_line in lines:
        line = raw_line.rstrip()
        if not line.strip():
            if cleaned and cleaned[-1] != "":
                cleaned.append("")
            continue
        if _HR_RE.match(line):
            continue
        cleaned.append(line)
    while cleaned and cleaned[-1] == "":
        cleaned.pop()
    if not cleaned:
        return ""

    kept: list[str] = []
    total_chars = 0
    non_empty_count = 0
    truncated = False

    for line in cleaned:
        if not line:
            if kept and kept[-1] != "":
                kept.append("")
            continue

        if non_empty_count >= max_lines:
            truncated = True
            break

        sep_cost = 1 if kept else 0
        remaining = max_chars - total_chars - sep_cost
        if remaining <= 0:
            truncated = True
            break

        if len(line) > remaining:
            if remaining < 20 and kept:
                truncated = True
                break
            kept.append(_truncate_text(line, remaining))
            total_chars += sep_cost + len(kept[-1])
            non_empty_count += 1
            truncated = True
            break

        kept.append(line)
        total_chars += sep_cost + len(line)
        non_empty_count += 1

    while kept and kept[-1] == "":
        kept.pop()

    if truncated and kept and not kept[-1].endswith("…"):
        last = kept[-1]
        if len(last) + 1 <= max_chars:
            kept[-1] = f"{last}…"
        else:
            kept[-1] = _truncate_text(last, max(2, len(last)))

    return "\n".join(kept)


def extract_pr_summary(
    body: str | None,
    *,
    max_lines: int = DEFAULT_SUMMARY_MAX_LINES,
    max_chars: int = DEFAULT_SUMMARY_MAX_CHARS,
) -> str:
    """Extract a concise markdown summary from a PR description."""
    if not body or not body.strip():
        return ""

    text = body.replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"<!--.*?-->", "", text, flags=re.DOTALL)

    filtered_lines: list[str] = []
    in_fence = False
    for line in text.split("\n"):
        stripped = line.strip()
        if stripped.startswith(("```", "~~~")):
            in_fence = not in_fence
            filtered_lines.append(line)
            continue
        if not in_fence and (_CLAUDE_FOOTER_RE.match(line) or _CO_AUTHORED_RE.match(line)):
            continue
        filtered_lines.append(line)

    # Parse into top-level/nested sections while ignoring excluded sections
    # (Test plan / Validation / Verification / etc.).
    sections: list[tuple[int, str, list[str]]] = []
    current_level = 0
    current_heading = ""
    current_lines: list[str] = []
    excluded_level: int | None = None
    in_fence = False

    for line in filtered_lines:
        stripped = line.strip()
        if stripped.startswith(("```", "~~~")):
            in_fence = not in_fence
            if excluded_level is None:
                current_lines.append(line)
            continue

        heading_match = _HEADING_RE.match(stripped) if not in_fence else None
        if heading_match:
            level = len(heading_match.group(1))
            title = heading_match.group(2).strip()
            if excluded_level is not None:
                if level > excluded_level:
                    continue
                excluded_level = None

            if _EXCLUDED_HEADING_RE.match(title):
                if current_lines or current_heading:
                    sections.append((current_level, current_heading, current_lines))
                    current_level = 0
                    current_heading = ""
                    current_lines = []
                excluded_level = level
                continue

            if current_lines or current_heading:
                sections.append((current_level, current_heading, current_lines))
            current_level = level
            current_heading = title
            current_lines = []
            continue

        if excluded_level is None:
            current_lines.append(line)

    if excluded_level is None and (current_lines or current_heading):
        sections.append((current_level, current_heading, current_lines))

    # 1. Prefer an explicit "Summary" section (including its non-excluded subsections).
    for idx, (level, heading, sec_lines) in enumerate(sections):
        if heading and _SUMMARY_HEADING_RE.match(heading):
            collected = list(sec_lines)
            for sub_level, sub_heading, sub_lines in sections[idx + 1 :]:
                if sub_level <= level:
                    break
                if sub_heading:
                    collected.append(f"**{sub_heading}**")
                collected.extend(sub_lines)
            summary = _cap_summary_lines(collected, max_lines=max_lines, max_chars=max_chars)
            if summary:
                return summary

    # 2. Otherwise take the first meaningful paragraph or bullet list.
    for _, _, sec_lines in sections:
        candidate = _first_meaningful_block(sec_lines)
        if candidate:
            summary = _cap_summary_lines(candidate, max_lines=max_lines, max_chars=max_chars)
            if summary:
                return summary

    return ""


def _first_meaningful_block(lines: list[str]) -> list[str]:
    """Return the first paragraph or bullet list (or lead-in + immediately following bullets)."""
    i = 0
    n = len(lines)
    while i < n and (not lines[i].strip() or _HR_RE.match(lines[i])):
        i += 1
    if i >= n:
        return []

    block: list[str] = []
    first_is_bullet = bool(_BULLET_RE.match(lines[i]))

    while i < n:
        line = lines[i]
        stripped = line.strip()
        if not stripped:
            break
        if _HR_RE.match(line):
            break
        block.append(line)
        i += 1

    if not block:
        return []

    # If the first block was a short lead-in paragraph followed directly by a bullet list,
    # include the bullet list too so summaries like "Fixing two gaps:\n\n- ...\n- ..." stay useful.
    if not first_is_bullet and (block[-1].rstrip().endswith(":") or len(block) == 1):
        j = i
        while j < n and not lines[j].strip():
            j += 1
        if j < n and _BULLET_RE.match(lines[j]):
            while j < n:
                line = lines[j]
                if not line.strip() or _HR_RE.match(line):
                    break
                if not _BULLET_RE.match(line) and not line.startswith("  "):
                    break
                block.append(line)
                j += 1

    return block


def _indent_summary(summary: str, indent: str = "  ") -> list[str]:
    result: list[str] = []
    for line in summary.splitlines():
        if line.strip():
            result.append(f"{indent}{line}")
        else:
            result.append("")
    return result


def _render_groups(
    grouped: list[tuple[str, list[PullRequestInfo]]],
    summaries: dict[int, str],
    unmatched_commits: list[CommitInfo],
    *,
    collapse: bool,
) -> list[str]:
    lines: list[str] = []
    groups_map: dict[str, list[PullRequestInfo]] = dict(grouped)

    for group_name in GROUP_ORDER:
        prs = groups_map.get(group_name, [])
        extra_commits = unmatched_commits if group_name == GROUP_OTHER else []
        if not prs and not extra_commits:
            continue

        lines.append(f"### {group_name}")

        if not collapse:
            for pr in prs:
                title = clean_pr_title(pr.title, pr.number)
                lines.append(f"- **{title}** ([#{pr.number}]({pr.url}))")
                summary = summaries.get(pr.number, "")
                if summary:
                    lines.extend(_indent_summary(summary))
            for commit in extra_commits:
                lines.append(f"- {commit.subject} ({commit.sha[:7]})")
        else:
            for pr in prs:
                title = clean_pr_title(pr.title, pr.number)
                lines.append(f"- **{title}** ([#{pr.number}]({pr.url}))")
            for commit in extra_commits:
                lines.append(f"- {commit.subject} ({commit.sha[:7]})")

            prs_with_summary = [pr for pr in prs if summaries.get(pr.number)]
            if prs_with_summary:
                count = len(prs_with_summary)
                noun = "PR" if count == 1 else "PRs"
                lines.append("")
                lines.append("<details>")
                lines.append(f"<summary>查看详细说明 / Details ({count} {noun})</summary>")
                lines.append("")
                for pr in prs_with_summary:
                    title = clean_pr_title(pr.title, pr.number)
                    lines.append(f"- **{title}** ([#{pr.number}]({pr.url}))")
                    lines.extend(_indent_summary(summaries[pr.number]))
                lines.append("")
                lines.append("</details>")

        lines.append("")

    return lines


def _render_notes_body(
    *,
    repo: str,
    channel: str,
    version: str,
    compare_base: str,
    compare_head: str,
    short_sha: str,
    main_result: CollectionResult,
    since_prod_result: CollectionResult | None,
    summaries: dict[int, str],
    force_collapse: bool | None = None,
    extra_notice: str | None = None,
) -> str:
    lines: list[str] = []

    if channel == "dev":
        lines.append(f"## 水表警察 Dev (`{version}`)")
    else:
        clean_ver = version.removeprefix("v")
        lines.append(f"## 水表警察 · WoWS Stats Police Desktop `v{clean_ver}`")
    lines.append("")

    if main_result.fallback_reason:
        lines.append("### 更新内容 / What's Changed")
        lines.append(
            f"> ⚠️ Fallback changelog ({main_result.fallback_reason}). Showing raw commit subjects."
        )
        lines.append("")
        if main_result.fallback_commits:
            lines.extend(main_result.fallback_commits)
        elif channel == "dev":
            lines.append(f"- Maintenance build ({short_sha})")
        else:
            lines.append(f"- Release v{version.removeprefix('v')} ({short_sha})")
        lines.append("")
    elif main_result.prs or main_result.unmatched_commits:
        grouped_dict: dict[str, list[PullRequestInfo]] = {g: [] for g in GROUP_ORDER}
        for pr in main_result.prs:
            grouped_dict[classify_pr_group(pr.title)].append(pr)
        for group_prs in grouped_dict.values():
            group_prs.sort(key=lambda p: (p.merged_at or "", p.number))
        grouped = [(g, grouped_dict[g]) for g in GROUP_ORDER if grouped_dict[g]]

        expanded_lines = _render_groups(
            grouped, summaries, main_result.unmatched_commits, collapse=False
        )
        has_any_summary = any(summaries.get(pr.number) for pr in main_result.prs)
        should_collapse = (
            force_collapse
            if force_collapse is not None
            else (has_any_summary and len(expanded_lines) > COLLAPSE_LINE_THRESHOLD)
        )
        if should_collapse:
            lines.extend(
                _render_groups(grouped, summaries, main_result.unmatched_commits, collapse=True)
            )
        else:
            lines.extend(expanded_lines)
    else:
        lines.append("### 更新内容 / What's Changed")
        if channel == "dev":
            lines.append(f"- Maintenance build ({short_sha})")
        else:
            lines.append(f"- Release v{version.removeprefix('v')} ({short_sha})")
        lines.append("")

    if main_result.compare_capped:
        lines.append(
            f"> Note: GitHub Compare API caps at {COMPARE_COMMIT_CAP} commits "
            f"(showing {main_result.compare_returned_commits} of {main_result.compare_total_commits} commits)."
        )
        lines.append("")

    if extra_notice:
        lines.append(f"> Note: {extra_notice}")
        lines.append("")

    if channel == "dev" and since_prod_result is not None:
        if since_prod_result.fallback_reason and since_prod_result.fallback_commits:
            lines.append("### 尚未发布到正式版 / Not yet in production")
            lines.append(f"> ⚠️ Fallback list ({since_prod_result.fallback_reason}).")
            lines.extend(since_prod_result.fallback_commits)
            lines.append("")
        elif since_prod_result.prs:
            lines.append("### 尚未发布到正式版 / Not yet in production")
            for pr in sorted(since_prod_result.prs, key=lambda p: (p.merged_at or "", p.number)):
                title = clean_pr_title(pr.title, pr.number)
                lines.append(f"- **{title}** ([#{pr.number}]({pr.url}))")
            if since_prod_result.compare_capped:
                lines.append(
                    f"\n> Note: GitHub Compare API caps at {COMPARE_COMMIT_CAP} commits "
                    f"(showing {since_prod_result.compare_returned_commits} of {since_prod_result.compare_total_commits} commits)."
                )
            lines.append("")

    footer_meta: list[str] = []
    if main_result.promotion_prs:
        promo_links = ", ".join(
            f"[#{pr.number}]({pr.url})" if pr.url else f"#{pr.number}"
            for pr in main_result.promotion_prs
        )
        footer_meta.append(f"Promoted via {promo_links}")
    if compare_base and compare_head:
        footer_meta.append(
            f"**Full diff:** https://github.com/{repo}/compare/{compare_base}...{compare_head}"
        )
    if footer_meta:
        lines.append(" · ".join(footer_meta))
        lines.append("")

    if channel == "dev":
        lines.append(
            f"> Dev testing channel (`dev` branch · side-by-side install · commit `{short_sha}`)."
        )
    else:
        lines.append(
            "> Default backend is for internal Discord guild use; self-hosters can configure their Server URL on the login screen."
        )

    return "\n".join(lines).rstrip() + "\n"


def render_release_notes(
    *,
    repo: str,
    channel: str,
    version: str,
    compare_base: str,
    compare_head: str,
    short_sha: str,
    main_result: CollectionResult,
    since_prod_result: CollectionResult | None = None,
    max_body_chars: int = MAX_RELEASE_BODY_CHARS,
) -> str:
    """Render full markdown release notes, safely truncating if near GitHub's 125k limit."""
    summaries = {pr.number: extract_pr_summary(pr.body) for pr in main_result.prs}
    rendered = _render_notes_body(
        repo=repo,
        channel=channel,
        version=version,
        compare_base=compare_base,
        compare_head=compare_head,
        short_sha=short_sha,
        main_result=main_result,
        since_prod_result=since_prod_result,
        summaries=summaries,
    )
    if len(rendered) <= max_body_chars:
        return rendered

    # Pass 1: shrink per-PR summaries and force collapse.
    compact_summaries = {
        pr.number: extract_pr_summary(pr.body, max_lines=3, max_chars=240) for pr in main_result.prs
    }
    rendered = _render_notes_body(
        repo=repo,
        channel=channel,
        version=version,
        compare_base=compare_base,
        compare_head=compare_head,
        short_sha=short_sha,
        main_result=main_result,
        since_prod_result=since_prod_result,
        summaries=compact_summaries,
        force_collapse=True,
    )
    if len(rendered) <= max_body_chars:
        return rendered

    # Pass 2: omit PR summaries while keeping all PR titles & links intact.
    rendered = _render_notes_body(
        repo=repo,
        channel=channel,
        version=version,
        compare_base=compare_base,
        compare_head=compare_head,
        short_sha=short_sha,
        main_result=main_result,
        since_prod_result=since_prod_result,
        summaries={},
        force_collapse=False,
        extra_notice="PR summaries were omitted to stay within GitHub's release notes size limit.",
    )
    if len(rendered) <= max_body_chars:
        return rendered

    # Pass 3: hard line-boundary truncation preserving the closing footer.
    closing_note = (
        f"> Dev testing channel (`dev` branch · side-by-side install · commit `{short_sha}`)."
        if channel == "dev"
        else "> Default backend is for internal Discord guild use; self-hosters can configure their Server URL on the login screen."
    )
    notice = (
        "\n\n> Note: Release notes truncated to stay within GitHub's 125,000-character limit.\n\n"
    )
    trailer = f"{notice}{closing_note}\n"
    budget = max(0, max_body_chars - len(trailer))
    kept_lines: list[str] = []
    used = 0
    for line in rendered.splitlines():
        add_len = len(line) + (1 if kept_lines else 0)
        if used + add_len > budget:
            break
        kept_lines.append(line)
        used += add_len
    return "\n".join(kept_lines).rstrip() + trailer


def generate_release_notes(
    *,
    repo: str,
    base: str,
    head: str,
    channel: str,
    version: str,
    since_prod: str | None = None,
    client: GitHubClient | None = None,
    git_runner: GitRunnerFn = _default_git_runner,
    max_body_chars: int = MAX_RELEASE_BODY_CHARS,
) -> str:
    """High-level entry point to collect PRs and render release notes."""
    token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
    gh = client or GitHubClient(repo=repo, token=token)

    api_base_ref = resolve_github_ref(base, git_runner=git_runner) if base else ""
    api_head_ref = resolve_github_ref(head, git_runner=git_runner)

    main_result = collect_release_prs(
        gh,
        api_base_ref,
        api_head_ref,
        raw_base=base,
        raw_head=head,
        git_runner=git_runner,
    )

    since_prod_result: CollectionResult | None = None
    if channel == "dev" and since_prod:
        api_since_prod = resolve_github_ref(since_prod, git_runner=git_runner)
        since_prod_result = collect_release_prs(
            gh,
            api_since_prod,
            api_head_ref,
            raw_base=since_prod,
            raw_head=head,
            git_runner=git_runner,
        )

    short_sha = resolve_short_sha(
        head,
        commits=main_result.unmatched_commits or None,
        git_runner=git_runner,
    )

    return render_release_notes(
        repo=repo,
        channel=channel,
        version=version,
        compare_base=api_base_ref,
        compare_head=api_head_ref,
        short_sha=short_sha,
        main_result=main_result,
        since_prod_result=since_prod_result,
        max_body_chars=max_body_chars,
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Generate detailed PR-based release notes for dev or prod releases."
    )
    parser.add_argument("--repo", required=True, help="GitHub repository (OWNER/NAME)")
    parser.add_argument("--base", default="", help="Base git ref (previous tag or commit)")
    parser.add_argument("--head", required=True, help="Head git ref (commit SHA, branch, or tag)")
    parser.add_argument("--channel", required=True, choices=("dev", "prod"), help="Release channel")
    parser.add_argument("--version", required=True, help="Release version string")
    parser.add_argument(
        "--since-prod",
        default=None,
        help="Latest production vX.Y.Z tag (dev channel only: adds 'Not yet in production' section)",
    )
    parser.add_argument(
        "--out", default=None, help="Output file path (prints to stdout if omitted)"
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    notes = generate_release_notes(
        repo=args.repo,
        base=args.base,
        head=args.head,
        channel=args.channel,
        version=args.version,
        since_prod=args.since_prod,
    )
    if args.out:
        out_path = Path(args.out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(notes, encoding="utf-8")
    else:
        if hasattr(sys.stdout, "reconfigure"):
            sys.stdout.reconfigure(encoding="utf-8")
        sys.stdout.write(notes)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
