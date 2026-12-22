"""GitHub REST API connector for syncing real repository commits into the Personal Life API."""

from __future__ import annotations

import re
from typing import Any

import requests

from connectors.base import BaseConnector, SyncResult

GITHUB_API_BASE = "https://api.github.com"
USERNAME_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,37}[A-Za-z0-9])?$")


class GitHubAPIError(Exception):
    """Raised when the GitHub API returns an error or network failure."""

    def __init__(self, message: str, status_code: int = 502, rate_limit: dict[str, Any] | None = None):
        super().__init__(message)
        self.status_code = status_code
        self.rate_limit = rate_limit or {}


def extract_rate_limit(headers: Any) -> dict[str, Any]:
    remaining = headers.get("X-RateLimit-Remaining")
    limit = headers.get("X-RateLimit-Limit")
    reset = headers.get("X-RateLimit-Reset")
    info: dict[str, Any] = {}
    if remaining is not None:
        try:
            info["remaining"] = int(remaining)
        except ValueError:
            pass
    if limit is not None:
        try:
            info["limit"] = int(limit)
        except ValueError:
            pass
    if reset is not None:
        try:
            info["reset_epoch"] = int(reset)
        except ValueError:
            pass
    return info


def normalize_commit_event(
    repo: dict[str, Any],
    commit_item: dict[str, Any],
    username: str,
) -> dict[str, Any] | None:
    """Convert a GitHub commit API object into the unified Personal Life API event schema."""
    sha = str(commit_item.get("sha") or "").strip()
    if not sha:
        return None
    commit = commit_item.get("commit") or {}
    raw_message = str(commit.get("message") or "").strip()
    lines = [line.strip() for line in raw_message.splitlines()]
    headline = (lines[0] if lines else "Commit")[:220]
    body = "\n".join(line for line in lines[1:] if line).strip()

    author_block = commit.get("author") or commit.get("committer") or {}
    occurred_at = author_block.get("date")
    author_login = (commit_item.get("author") or {}).get("login") or author_block.get("name") or username

    repo_full_name = str(repo.get("full_name") or repo.get("name") or "").strip()
    repo_name = str(repo.get("name") or repo_full_name).strip()
    language = repo.get("language")
    html_url = commit_item.get("html_url") or repo.get("html_url")

    tags = ["github", "commit"]
    if language:
        tags.append(str(language).lower())

    short_sha = sha[:7]
    summary_parts = []
    if body:
        summary_parts.append(body[:600])
    else:
        summary_parts.append(f"Committed to {repo_full_name} ({short_sha})")

    return {
        "external_id": f"github:commit:{sha}",
        "source": "github",
        "event_type": "commit",
        "title": headline,
        "summary": "\n".join(summary_parts),
        "url": html_url,
        "occurred_at": occurred_at,
        "tags": tags,
        "metadata": {
            "repo": repo_full_name,
            "repo_name": repo_name,
            "sha": sha,
            "short_sha": short_sha,
            "author": author_login,
            "language": language,
            "is_fork": bool(repo.get("fork")),
            "stars": repo.get("stargazers_count", 0),
        },
        "is_demo": False,
    }


class GitHubConnector(BaseConnector):
    name = "github"
    description = "Syncs repository commits from GitHub REST API (public or token-authenticated)."
    supports_live_sync = True

    def __init__(self, session: requests.Session | None = None, timeout: int = 12):
        self.session = session or requests.Session()
        self.timeout = timeout

    def describe(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "supports_live_sync": self.supports_live_sync,
            "event_types": ["commit"],
            "auth": "Optional Personal Access Token (higher rate limit & private repos)",
        }

    def _headers(self, token: str = "") -> dict[str, str]:
        headers = {
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "personal-life-api/1.0",
        }
        if token.strip():
            headers["Authorization"] = f"Bearer {token.strip()}"
        return headers

    def _get(self, path: str, headers: dict[str, str], params: dict[str, Any] | None = None) -> tuple[Any, dict[str, Any]]:
        url = f"{GITHUB_API_BASE}{path}"
        try:
            resp = self.session.get(url, headers=headers, params=params, timeout=self.timeout)
        except requests.RequestException as exc:
            raise GitHubAPIError(f"Could not reach GitHub API: {exc}", status_code=503) from exc

        rate = extract_rate_limit(resp.headers)
        if resp.status_code == 200:
            return resp.json(), rate
        if resp.status_code == 401:
            raise GitHubAPIError("GitHub token is invalid or expired.", status_code=401, rate_limit=rate)
        if resp.status_code == 404:
            raise GitHubAPIError(f"GitHub resource not found ({path}).", status_code=404, rate_limit=rate)
        if resp.status_code in (403, 429):
            if rate.get("remaining") == 0:
                raise GitHubAPIError(
                    "GitHub API rate limit reached. Add a GitHub token to raise the limit from 60 to 5,000 req/hr.",
                    status_code=429,
                    rate_limit=rate,
                )
            raise GitHubAPIError(
                "GitHub API access denied or throttled.", status_code=resp.status_code, rate_limit=rate
            )
        if resp.status_code == 409:
            # Empty repository (no commits yet)
            return [], rate

        raise GitHubAPIError(
            f"GitHub API returned HTTP {resp.status_code}.",
            status_code=resp.status_code,
            rate_limit=rate,
        )

    def fetch(
        self,
        username: str = "",
        token: str = "",
        max_repos: int = 8,
        commits_per_repo: int = 20,
        include_forks: bool = False,
        **_: Any,
    ) -> SyncResult:
        clean_user = username.strip()
        if not clean_user:
            return SyncResult(source=self.name, status="error", message="GitHub username is required.")
        if not USERNAME_RE.match(clean_user):
            return SyncResult(source=self.name, status="error", message="Invalid GitHub username format.")

        max_repos = max(1, min(int(max_repos), 30))
        commits_per_repo = max(1, min(int(commits_per_repo), 100))
        headers = self._headers(token)
        rate_limit: dict[str, Any] = {}

        try:
            profile, rate_limit = self._get(f"/users/{clean_user}", headers)
            repos_raw, rate_limit = self._get(
                f"/users/{clean_user}/repos",
                headers,
                params={
                    "sort": "pushed",
                    "direction": "desc",
                    "per_page": min(max_repos * 2 if not include_forks else max_repos, 50),
                },
            )
        except GitHubAPIError as exc:
            return SyncResult(
                source=self.name,
                status="error",
                message=str(exc),
                meta={"status_code": exc.status_code, "rate_limit": exc.rate_limit},
            )

        repos = [
            r for r in (repos_raw or [])
            if include_forks or not r.get("fork")
        ][:max_repos]

        events: list[dict[str, Any]] = []
        warnings: list[str] = []
        repos_synced = 0

        for repo in repos:
            full_name = repo.get("full_name")
            if not full_name:
                continue
            params: dict[str, Any] = {"per_page": commits_per_repo}
            owner_login = ((repo.get("owner") or {}).get("login") or "").lower()
            if repo.get("fork") or owner_login != clean_user.lower():
                params["author"] = clean_user
            try:
                commits, rate_limit = self._get(
                    f"/repos/{full_name}/commits",
                    headers,
                    params=params,
                )
            except GitHubAPIError as exc:
                warnings.append(f"{full_name}: {exc}")
                if exc.status_code == 429:
                    rate_limit = exc.rate_limit or rate_limit
                    break
                continue

            repos_synced += 1
            for item in commits or []:
                ev = normalize_commit_event(repo, item, clean_user)
                if ev:
                    events.append(ev)

        status = "partial" if warnings and events else ("error" if warnings and not events else "success")
        message = f"Synced {len(events)} commit(s) across {repos_synced} repo(s) for @{clean_user}."
        if warnings:
            message += f" ({len(warnings)} repo warning(s))"

        return SyncResult(
            source=self.name,
            status=status,
            items=events,
            message=message,
            meta={
                "username": clean_user,
                "profile": {
                    "login": profile.get("login"),
                    "name": profile.get("name"),
                    "avatar_url": profile.get("avatar_url"),
                    "public_repos": profile.get("public_repos"),
                    "followers": profile.get("followers"),
                    "html_url": profile.get("html_url"),
                },
                "repos_checked": len(repos),
                "repos_synced": repos_synced,
                "warnings": warnings[:10],
                "rate_limit": rate_limit,
            },
        )
