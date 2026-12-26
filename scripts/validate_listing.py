#!/usr/bin/env python3
"""Validate catalog schema, submission diffs, live URLs, GitHub metadata, and badges.

Usage:
  python3 scripts/validate_listing.py --local
  python3 scripts/validate_listing.py --base-ref origin/main
  python3 scripts/validate_listing.py            # GitHub Actions: reads GITHUB_EVENT_*

Exit code 1 means a hard failure (schema, banned words, dead links on new entries).
Warnings are printed and written to the GitHub Step Summary but do not fail the job
unless --strict is passed.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

from listing_checks import (
    DATA_PATH,
    README_PATH,
    ROOT,
    STAR_MIN,
    check_badge_url,
    check_url,
    entry_urls,
    fetch_github_repo,
    listing_tier,
    load_json,
    parse_github_repo,
    quality_bar_errors,
    scan_banned_text,
    scan_repo_banned_words,
    validate_schema_document,
)

sys.path.insert(0, str(Path(__file__).resolve().parent))
import generate_readme  # noqa: E402


def git_show(ref, path):
    try:
        return subprocess.check_output(
            ["git", "show", f"{ref}:{path}"],
            cwd=ROOT,
            stderr=subprocess.DEVNULL,
            text=True,
        )
    except subprocess.CalledProcessError:
        return None


def git_diff(base_ref):
    try:
        return subprocess.check_output(
            ["git", "diff", f"{base_ref}...HEAD"],
            cwd=ROOT,
            stderr=subprocess.DEVNULL,
            text=True,
        )
    except subprocess.CalledProcessError:
        return subprocess.check_output(["git", "diff", base_ref], cwd=ROOT, text=True)


def load_base_catalog(base_ref):
    raw = git_show(base_ref, "data/servers.json") if base_ref else None
    if not raw:
        return {"servers": []}
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return {"servers": []}


def changed_entries(head, base):
    base_by = {s.get("slug"): s for s in base.get("servers", []) if isinstance(s, dict)}
    added, modified = [], []
    for entry in head.get("servers", []):
        slug = entry.get("slug")
        previous = base_by.get(slug)
        if previous is None:
            added.append(entry)
        elif previous != entry:
            modified.append(entry)
    removed = [slug for slug in base_by if slug not in {s.get("slug") for s in head.get("servers", [])}]
    return added, modified, removed


def live_check_entry(entry, require_new_fields):
    report = {
        "slug": entry.get("slug"),
        "name": entry.get("name"),
        "tier": listing_tier(entry),
        "errors": [],
        "warnings": [],
        "checks": [],
    }
    q_errors, q_warnings = quality_bar_errors(entry, require_new_fields=require_new_fields)
    report["errors"].extend(q_errors)
    report["warnings"].extend(q_warnings)

    for field, url, kind in entry_urls(entry):
        result = check_url(url, kind=kind)
        report["checks"].append({"field": field, **result})
        if result["level"] == "fail":
            report["errors"].append(f"`{field}` {url} failed: {result['detail']}")
        elif result["level"] == "warn":
            report["warnings"].append(f"`{field}` {url}: {result['detail']}")

    repo = parse_github_repo(entry.get("repo"))
    if repo:
        gh = fetch_github_repo(repo)
        report["github"] = gh
        if not gh.get("ok"):
            detail = gh.get("error") or "GitHub lookup failed"
            if "403" in str(detail) or "429" in str(detail):
                report["warnings"].append(f"GitHub repo `{repo}` could not be checked: {detail}")
            else:
                report["errors"].append(f"GitHub repo `{repo}` could not be checked: {detail}")
        else:
            report["checks"].append(
                {
                    "field": "github",
                    "level": "pass",
                    "detail": f"{gh['stars']} stars, last push {str(gh.get('pushed_at') or '')[:10]}",
                    "url": gh.get("html_url"),
                }
            )
            if gh.get("archived"):
                report["errors"].append(f"GitHub repo `{repo}` is archived.")
            if gh.get("fork"):
                report["warnings"].append(f"GitHub repo `{repo}` is a fork.")
            if not gh.get("recent"):
                report["warnings"].append(f"GitHub repo `{repo}` has no push in the last 6 months.")
            stars = gh.get("stars") or 0
            official = bool(entry.get("official"))
            badge = bool(entry.get("badge_url"))
            if stars < STAR_MIN and not official and not badge:
                report["errors"].append(
                    f"GitHub repo `{repo}` has {stars} stars. Need {STAR_MIN}+ stars, official vendor status, or a `badge_url`."
                )
            elif stars < STAR_MIN and not official and badge:
                report["warnings"].append(
                    f"Early-stage path: `{repo}` has {stars} stars and relies on `badge_url` for review."
                )
            elif stars < STAR_MIN and official:
                report["warnings"].append(
                    f"Official vendor repo `{repo}` has {stars} stars (under {STAR_MIN})."
                )
    elif entry.get("repo"):
        report["warnings"].append("`repo` is set but is not a GitHub URL.")

    needs_badge = listing_tier(entry) == "verified" or bool(entry.get("badge_url"))
    if needs_badge:
        if not entry.get("badge_url"):
            report["errors"].append("Verified listings must include `badge_url`.")
        else:
            badge = check_badge_url(entry["badge_url"])
            report["badge"] = badge
            report["checks"].append({"field": "badge_url", **badge})
            if badge["level"] != "pass":
                report["errors"].append(f"Badge check failed: {badge['detail']}")
            elif badge.get("badge", {}).get("restricted"):
                report["warnings"].append("Badge link is present but did not pass verification.")
    return report


def render_summary(schema_errors, banned, readme_ok, added_reports, modified_reports, removed, local_only):
    lines = ["## MCP listing validation", ""]
    hard_fail = bool(schema_errors or banned or not readme_ok)
    if schema_errors:
        lines += ["### Schema and uniqueness", ""]
        lines += [f"- {err}" for err in schema_errors]
        lines.append("")
    else:
        lines += ["### Schema and uniqueness", "", "- Catalog JSON matches the listing schema.", "- Slugs and profile URLs are unique.", ""]

    lines += ["### Banned words", ""]
    if banned:
        hard_fail = True
        for hit in banned[:50]:
            lines.append(f"- `{hit['phrase']}` in `{hit['source']}` line {hit['line']}")
        if len(banned) > 50:
            lines.append(f"- …and {len(banned) - 50} more")
    else:
        lines.append("- No banned words found in the repository" + (" or PR diff." if not local_only else "."))
    lines.append("")

    lines += ["### README", ""]
    lines.append("- README.md matches data/servers.json." if readme_ok else "- README.md is out of date. Run `python3 scripts/generate_readme.py`.")
    lines.append("")

    if removed:
        lines += ["### Removed entries", "", ", ".join(f"`{s}`" for s in removed), ""]

    def section(title, reports):
        nonlocal hard_fail
        lines.append(f"### {title}")
        lines.append("")
        if not reports:
            lines.append("- None.")
            lines.append("")
            return
        lines.append("| Server | Tier | Result | Notes |")
        lines.append("| --- | --- | --- | --- |")
        for report in reports:
            notes = report["errors"] + report["warnings"]
            result = "fail" if report["errors"] else ("review" if report["warnings"] else "pass")
            if report["errors"]:
                hard_fail = True
            note = "; ".join(notes) if notes else "Live checks passed."
            lines.append(f"| `{report['slug']}` | {report['tier']} | {result} | {note} |")
        lines.append("")
        for report in reports:
            if not report["checks"]:
                continue
            lines.append(f"**{report['name']}** (`{report['slug']}`)")
            lines.append("")
            for check in report["checks"]:
                field = check.get("field", "check")
                detail = check.get("detail", "")
                url = check.get("url") or ""
                level = check.get("level", "")
                lines.append(f"- {level}: `{field}` {url}: {detail}" if detail else f"- {level}: `{field}` {url}")
            lines.append("")

    if not local_only:
        section("Newly added entries", added_reports)
        section("Modified entries", modified_reports)

    lines.append("### Maintainer action")
    lines.append("")
    if hard_fail:
        lines.append("Do not merge until the failures above are fixed.")
    else:
        lines.append("Automated checks passed. Review descriptions, tool names, and official/community status, then merge.")
    lines.append("")
    return "\n".join(lines), hard_fail


def write_summary(text):
    path = os.environ.get("GITHUB_STEP_SUMMARY")
    if path:
        with open(path, "a", encoding="utf-8") as handle:
            handle.write(text + "\n")
    print(text)


def detect_base_ref(cli_base):
    if cli_base:
        return cli_base
    event_name = os.environ.get("GITHUB_EVENT_NAME")
    event_path = os.environ.get("GITHUB_EVENT_PATH")
    if event_name == "pull_request" and event_path and Path(event_path).exists():
        event = json.loads(Path(event_path).read_text(encoding="utf-8"))
        base = event.get("pull_request", {}).get("base", {}).get("sha")
        if base:
            return base
        ref = event.get("pull_request", {}).get("base", {}).get("ref")
        if ref:
            return f"origin/{ref}"
    return None


def main():
    parser = argparse.ArgumentParser(description="Validate Best MCP Servers listings")
    parser.add_argument("--local", action="store_true", help="Validate the working tree only")
    parser.add_argument("--base-ref", help="Git ref used as the comparison base")
    parser.add_argument("--skip-live", action="store_true", help="Skip HTTP and GitHub live checks")
    parser.add_argument("--strict", action="store_true", help="Treat warnings as failures")
    args = parser.parse_args()

    try:
        catalog = load_json(DATA_PATH)
    except json.JSONDecodeError as exc:
        write_summary(f"## MCP listing validation\n\n`data/servers.json` is not valid JSON: {exc}\n")
        return 1

    schema_errors = validate_schema_document(catalog)
    banned = scan_repo_banned_words()
    readme_ok = README_PATH.exists() and README_PATH.read_text(encoding="utf-8") == generate_readme.render(catalog)

    base_ref = None if args.local else detect_base_ref(args.base_ref)
    added_reports, modified_reports, removed = [], [], []
    local_only = args.local or not base_ref

    if not local_only:
        diff = git_diff(base_ref)
        banned.extend(scan_banned_text(diff, "PR diff"))
        base = load_base_catalog(base_ref)
        added, modified, removed = changed_entries(catalog, base)
        if not args.skip_live:
            added_reports = [live_check_entry(entry, require_new_fields=True) for entry in added]
            modified_reports = [live_check_entry(entry, require_new_fields=False) for entry in modified]
        else:
            for entry in added:
                errors, warnings = quality_bar_errors(entry, require_new_fields=True)
                added_reports.append(
                    {
                        "slug": entry.get("slug"),
                        "name": entry.get("name"),
                        "tier": listing_tier(entry),
                        "errors": errors,
                        "warnings": warnings,
                        "checks": [],
                    }
                )

    summary, hard_fail = render_summary(
        schema_errors, banned, readme_ok, added_reports, modified_reports, removed, local_only
    )
    if args.strict:
        warned = any(r["warnings"] for r in added_reports + modified_reports)
        hard_fail = hard_fail or warned
    write_summary(summary)
    return 1 if hard_fail else 0


if __name__ == "__main__":
    sys.exit(main())
