#!/usr/bin/env python3
"""Weekly hygiene check for every listed MCP server.

Checks repo/docs/website/endpoint URLs for dead links and confirms that every
verified listing still hosts a bestmcpservers.ai badge on badge_url.

Usage:
  python3 scripts/health_check.py
  python3 scripts/health_check.py --dry-run
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from listing_checks import (  # noqa: E402
    DATA_PATH,
    check_badge_url,
    check_url,
    listing_tier,
    load_json,
    parse_github_repo,
    fetch_github_repo,
)

ISSUE_TITLE = "Weekly listing health check"
ISSUE_MARKER = "<!-- best-mcp-servers:health-check -->"


def inspect_entry(entry):
    findings = []
    slug = entry.get("slug")
    for field in ("repo", "docs", "website", "endpoint"):
        url = entry.get(field)
        if not url:
            continue
        kind = "endpoint" if field == "endpoint" else "page"
        result = check_url(url, kind=kind)
        if result["level"] == "fail":
            findings.append(
                {
                    "slug": slug,
                    "field": field,
                    "url": url,
                    "detail": result["detail"],
                    "severity": "dead-link",
                }
            )
    repo = parse_github_repo(entry.get("repo"))
    token_available = bool(os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN"))
    if repo and token_available:
        gh = fetch_github_repo(repo)
        if not gh.get("ok"):
            detail = gh.get("error") or "GitHub lookup failed"
            # Rate limits and auth blocks are checker issues, not proof that a listing is dead.
            if "403" in detail or "429" in detail:
                findings.append(
                    {
                        "slug": slug,
                        "field": "github",
                        "url": entry.get("repo"),
                        "detail": detail + " (checker limited; repo URL was still probed)",
                        "severity": "checker",
                    }
                )
            else:
                findings.append(
                    {
                        "slug": slug,
                        "field": "github",
                        "url": entry.get("repo"),
                        "detail": detail,
                        "severity": "dead-link",
                    }
                )
        elif gh.get("archived"):
            findings.append(
                {
                    "slug": slug,
                    "field": "github",
                    "url": entry.get("repo"),
                    "detail": "Repository is archived",
                    "severity": "stale",
                }
            )
    if listing_tier(entry) == "verified" or entry.get("badge_url"):
        badge_url = entry.get("badge_url")
        if listing_tier(entry) == "verified" and not badge_url:
            findings.append(
                {
                    "slug": slug,
                    "field": "badge_url",
                    "url": "",
                    "detail": "Verified listing is missing badge_url",
                    "severity": "badge",
                }
            )
        elif badge_url:
            badge = check_badge_url(badge_url)
            if badge.get("level") != "pass":
                findings.append(
                    {
                        "slug": slug,
                        "field": "badge_url",
                        "url": badge_url,
                        "detail": badge.get("detail") or "Badge missing",
                        "severity": "badge",
                    }
                )
    return findings


def render_report(catalog, findings):
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    lines = [
        ISSUE_MARKER,
        f"# {ISSUE_TITLE}",
        "",
        f"Checked **{len(catalog.get('servers', []))}** listings at {now}.",
        "",
    ]
    listing_issues = [item for item in findings if item.get("severity") != "checker"]
    checker_notes = [item for item in findings if item.get("severity") == "checker"]
    if not listing_issues:
        lines += ["All listed URLs responded, and every verified badge is still in place.", ""]
        if checker_notes:
            lines += ["Checker notes (not treated as dead listings):", ""]
            for item in checker_notes:
                lines.append(f"- `{item['slug']}` `{item['field']}`: {item['detail']}")
            lines.append("")
        return "\n".join(lines)
    lines += [f"**{len(listing_issues)} issue(s) found.**", "", "| Server | Field | Detail | URL |", "| --- | --- | --- | --- |"]
    for item in listing_issues:
        url = item["url"] or "—"
        lines.append(f"| `{item['slug']}` | `{item['field']}` | {item['detail']} | {url} |")
    lines += ["", "Please repair or remove listings whose docs, repo, website, endpoint, or badge page is gone.", ""]
    return "\n".join(lines)


def github_api(method, path, body=None):
    token = os.environ.get("GITHUB_TOKEN")
    repo = os.environ.get("GITHUB_REPOSITORY")
    if not token or not repo:
        return None, None
    url = f"https://api.github.com/repos/{repo}{path}"
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(
        url,
        data=data,
        method=method,
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "User-Agent": "BestMCPServers-ListingCheck/1.0",
            "X-GitHub-Api-Version": "2022-11-28",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            raw = resp.read().decode()
            return resp.status, json.loads(raw) if raw else None
    except Exception as exc:
        print(f"GitHub API {method} {path} failed: {exc}", file=sys.stderr)
        return 0, None


def upsert_issue(report, has_findings):
    if os.environ.get("HEALTH_CHECK_OPEN_ISSUE", "1") != "1":
        return
    status, issues = github_api("GET", "/issues?state=open&per_page=100")
    existing = None
    if status == 200 and isinstance(issues, list):
        for issue in issues:
            if issue.get("pull_request"):
                continue
            if issue.get("title") == ISSUE_TITLE or ISSUE_MARKER in (issue.get("body") or ""):
                existing = issue
                break
    if not has_findings:
        if existing:
            github_api("POST", f"/issues/{existing['number']}/comments", {"body": "Latest weekly check found no dead links or missing badges."})
            github_api("PATCH", f"/issues/{existing['number']}", {"state": "closed"})
        return
    if existing:
        github_api("PATCH", f"/issues/{existing['number']}", {"body": report, "title": ISSUE_TITLE})
        github_api("POST", f"/issues/{existing['number']}/comments", {"body": "Weekly health check updated this report."})
    else:
        github_api("POST", "/issues", {"title": ISSUE_TITLE, "body": report, "labels": ["health-check"]})


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true", help="Do not open or update a GitHub issue")
    parser.add_argument("--workers", type=int, default=8)
    parser.add_argument("--limit", type=int, default=0, help="Check only the first N servers (for local smoke tests)")
    args = parser.parse_args()

    catalog = load_json(DATA_PATH)
    servers = catalog.get("servers", [])
    if args.limit:
        servers = servers[: args.limit]

    findings = []
    with ThreadPoolExecutor(max_workers=max(1, args.workers)) as pool:
        futures = {pool.submit(inspect_entry, entry): entry.get("slug") for entry in servers}
        for future in as_completed(futures):
            findings.extend(future.result())
    findings.sort(key=lambda item: (item["slug"], item["field"]))
    report = render_report({"servers": servers}, findings)
    print(report)
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as handle:
            handle.write(report + "\n")
    listing_issues = [item for item in findings if item.get("severity") != "checker"]
    if not args.dry_run:
        upsert_issue(report, bool(listing_issues))
    return 0


if __name__ == "__main__":
    sys.exit(main())
