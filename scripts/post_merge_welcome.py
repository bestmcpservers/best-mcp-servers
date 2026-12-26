#!/usr/bin/env python3
"""Comment on a merged submission PR with listing URL, badge snippets, and Featured info."""
from __future__ import annotations

import json
import os
import sys
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from listing_checks import listing_tier, load_json  # noqa: E402

SITE = "https://bestmcpservers.ai"
FEATURED = "https://bestmcpservers.ai/submit#featured"
MARKER = "<!-- best-mcp-servers:post-merge-welcome -->"
BADGE_MD = "[![BestMCPServers](https://bestmcpservers.ai/badges/listed-light.svg)](https://bestmcpservers.ai)"
BADGE_HTML = (
    '<a href="https://bestmcpservers.ai">'
    '<img src="https://bestmcpservers.ai/badges/listed-light.svg" '
    'alt="BestMCPServers" width="179" height="38" /></a>'
)


def api(method, path, body=None):
    token = os.environ["GITHUB_TOKEN"]
    repo = os.environ["GITHUB_REPOSITORY"]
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
    with urllib.request.urlopen(req, timeout=30) as resp:
        raw = resp.read().decode()
        return json.loads(raw) if raw else None


def added_slugs(pr_number):
    files = api("GET", f"/pulls/{pr_number}/files?per_page=100") or []
    names = {f.get("filename") for f in files}
    if "data/servers.json" not in names:
        return []
    event = json.loads(Path(os.environ["PR_EVENT"]).read_text(encoding="utf-8"))
    pr = event["pull_request"]
    base_sha = pr["base"]["sha"]
    head_sha = pr["merge_commit_sha"] or pr["head"]["sha"]

    def catalog_at(sha):
        payload = api("GET", f"/contents/data/servers.json?ref={sha}")
        import base64

        raw = base64.b64decode(payload["content"]).decode()
        return json.loads(raw)

    try:
        base = catalog_at(base_sha)
        head = catalog_at(head_sha)
    except Exception:
        head = load_json(Path(__file__).resolve().parent.parent / "data" / "servers.json")
        base = {"servers": []}
    base_slugs = {s.get("slug") for s in base.get("servers", [])}
    added = [s for s in head.get("servers", []) if s.get("slug") not in base_slugs]
    return added


def build_comment(entries):
    lines = [
        MARKER,
        "Thanks for the listing. Your server is now in the Best MCP Servers catalog.",
        "",
    ]
    for entry in entries:
        slug = entry["slug"]
        live = f"{SITE}/servers/{slug}"
        tier = listing_tier(entry)
        lines += [
            f"### {entry.get('name')}",
            "",
            f"- Upcoming live page: {live}",
            f"- Current tier: `{tier}`",
            "",
        ]
        if tier == "standard":
            lines += [
                "To upgrade from Standard to Verified (same-day review, a Verified highlight on bestmcpservers.ai, and priority placement), place this badge on any public page on the project's official website or docs domain, for example a docs page, an /mcp or integrations page, a partners or about page, or the footer (not a GitHub README), then open an update issue with the `badge_url`. Fast-track review and Verified status require the badge on the official website or docs page. A GitHub README alone does not qualify.",
                "",
                "Markdown:",
                "",
                "```markdown",
                BADGE_MD,
                "```",
                "",
                "HTML:",
                "",
                "```html",
                BADGE_HTML,
                "```",
                "",
            ]
        elif tier == "verified":
            lines += [
                "This listing is Verified. Please keep the BestMCPServers.ai badge on the submitted `badge_url` so the weekly health check can confirm it.",
                "",
            ]
        lines += [
            f"Featured placement (pinned on the category page and homepage) is available at {FEATURED}.",
            "",
        ]
    return "\n".join(lines)


def already_commented(pr_number):
    comments = api("GET", f"/issues/{pr_number}/comments?per_page=100") or []
    return any(MARKER in (c.get("body") or "") for c in comments)


def main():
    event = json.loads(Path(os.environ["PR_EVENT"]).read_text(encoding="utf-8"))
    pr = event.get("pull_request") or {}
    if not pr.get("merged"):
        print("PR was closed without merging; skipping.")
        return 0
    number = pr["number"]
    entries = added_slugs(number)
    if not entries:
        print("No newly added servers in this PR; skipping welcome comment.")
        return 0
    if already_commented(number):
        print("Welcome comment already posted.")
        return 0
    api("POST", f"/issues/{number}/comments", {"body": build_comment(entries)})
    print(f"Posted welcome comment on PR #{number} for {len(entries)} listing(s).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
