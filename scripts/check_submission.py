#!/usr/bin/env python3
"""Decide whether a pull request may be merged into the list.

Runs from main, never from the pull request. The pull request is only data:
its data/servers.json is read through GitHub's API as text, and nothing from it is executed.

  GITHUB_TOKEN=... python3 scripts/check_submission.py --repo owner/name --pr 12 [--sha <commit>]

Exit 0: fine. Exit 1: must not be merged. With --no-notes, notes for a person also give exit 1.

A pull request from a fork may only add entries. Edits, removals, `official` and `tier` are for
maintainers, whose branches live in this repository. The bots may edit, but not set those two,
and may not change the checks themselves.

One exception, for a listing the owner said yes to. The owner sets the repository variable
OWNER_APPROVAL to "<pull request> <full commit> <slug> <official|verified|official+verified>".
It counts only for our own bot's open pull request with that number, at that commit, when that listing
is the only change. A merged pull request cannot be merged again, so it works once; a new commit ends it.
Neither the bot nor a workflow has the permission to set the variable.
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import re
import sys
import unicodedata
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import quote, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parent))

import generate_readme  # noqa: E402
from listing_checks import (  # noqa: E402
    STAR_MIN,
    check_badge_url,
    check_url,
    entry_urls,
    fetch_github_repo,
    github_headers,
    http_request,
    quality_bar_errors,
    scan_banned_text,
    validate_schema_document,
)

DATA = "data/servers.json"
README = "README.md"
MAX_BYTES = 3_000_000
MAX_NEW = 5
MAX_REMOVED = 5
BOT = ("bestmcpservers-bot[bot]", 372863453)  # Login and number: a login alone could be taken over.
APPROVAL = re.compile(r"([1-9][0-9]{0,8}) ([0-9a-f]{40}) ([a-z0-9][a-z0-9-]{0,79}) (official|verified|official\+verified)")
GUARDED = ("scripts/", ".github/")
GITHUB_URL = re.compile(r"https://github\.com/([A-Za-z0-9](?:[A-Za-z0-9-]{0,37}[A-Za-z0-9])?)/([A-Za-z0-9._-]{1,100})")
FIELDS = {
    "slug", "name", "profile", "repo", "docs", "website", "stars", "stars_are_parent_repo", "official",
    "category", "description", "tier", "endpoint", "install", "tools", "badge_url",
}
URL_FIELDS = ("profile", "repo", "docs", "website", "endpoint", "badge_url")
MARKUP = re.compile(r"[\[\]<>|*`\\]|://|\bwww\.|&#?\w+;|(?<!\w)_|_(?!\w)|(?<![\w/])@(?=\w)", re.I)
PLAIN_ARGS = re.compile(r"[A-Za-z0-9@._/:=,\[\] -]+")
NPM = re.compile(r"(@[a-z0-9][a-z0-9._-]*/)?[a-z0-9][a-z0-9._-]*(@[A-Za-z0-9._-]+)?")
PYPI = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*(\[[A-Za-z0-9,_-]+\])?((==|@)[A-Za-z0-9._-]+)?")
IMAGE = re.compile(r"[a-z0-9][a-z0-9._/:@-]*")
TOOL = re.compile(r"[A-Za-z0-9_.:/-]{1,100}")


class Refused(Exception):
    """The pull request cannot be read as a submission at all."""


def clean(value, limit=300):
    """Text from a pull request, safe to print: one line, no control characters, no markup."""
    text = "".join(c if unicodedata.category(c)[0] != "C" else "?" for c in str(value))
    return text.replace("`", "'").replace("|", "/").replace("<", "(").replace(">", ")")[:limit]


def hidden(text):
    return any(unicodedata.category(c) in {"Cc", "Cf", "Cs", "Co", "Cn", "Zl", "Zp"} or (unicodedata.category(c) == "Zs" and c != " ") for c in text)


def strings(value):
    """Every piece of text in a parsed entry, keys included."""
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for k, v in value.items():
            yield k
            yield from strings(v)
    elif isinstance(value, list):
        for v in value:
            yield from strings(v)


def no_duplicate_keys(pairs):
    out = {}
    for key, value in pairs:
        if key in out:
            raise Refused(f"the key '{clean(key, 60)}' appears twice in one object")
        out[key] = value
    return out


def parse(raw, what=DATA):
    if len(raw) > MAX_BYTES:
        raise Refused(f"{what} is too large")
    try:
        data = json.loads(raw.decode("utf-8"), object_pairs_hook=no_duplicate_keys)
    except (UnicodeDecodeError, json.JSONDecodeError, RecursionError) as exc:
        raise Refused(f"{what} is not valid JSON: {clean(exc)}") from None
    if not isinstance(data, dict) or not isinstance(data.get("servers"), list) or not all(isinstance(s, dict) and isinstance(s.get("slug"), str) for s in data["servers"]):
        raise Refused(f"{what} must be an object with a `servers` list of entries that have a slug")
    return data


def url_problem(value):
    if not isinstance(value, str) or not value.isascii() or re.search(r"[\s\"'<>()\[\]\\^`{|}]", value):
        return "is not a plain web address"
    try:
        parts = urlsplit(value)
        host, port = parts.hostname or "", parts.port
    except ValueError:
        return "is not a plain web address"
    if parts.scheme != "https" or port or "@" in parts.netloc:
        return "must start with https:// and have no port or sign-in"
    if not re.fullmatch(r"(?=.{4,253}$)([a-z0-9-]+\.)+[a-z]{2,}", host.lower()):
        return "must point to a public website"
    return None


def parse_install(command):
    """(kind, package) when this is one ordinary command for one package from a public registry, else None."""
    if not isinstance(command, str) or len(command) > 300 or not PLAIN_ARGS.fullmatch(command):
        return None
    words = command.split(" ")
    runner, rest = words[0], words[1:]
    if runner in {"npx", "bunx"}:
        while rest and rest[0] in {"-y", "--yes"}:
            rest = rest[1:]
        return ("npm", re.sub(r"(?<=.)@.*$", "", rest[0])) if rest and NPM.fullmatch(rest[0]) else None
    if runner in {"uvx", "uv", "pipx"}:
        lead = {"uvx": [], "uv": ["tool", "run"], "pipx": ["run"]}[runner]
        if rest[: len(lead)] != lead:
            return None
        rest = rest[len(lead):]
        if rest[:1] in (["--from"], ["--spec"]):
            rest = rest[1:]
        return ("pypi", re.split(r"\[|==|@", rest[0])[0]) if rest and PYPI.fullmatch(rest[0]) else None
    if words[:2] == ["docker", "run"]:
        rest = words[2:]
        while rest and rest[0].startswith("-"):
            if rest[0] in {"--rm", "-i", "-t", "-it", "-ti"}:
                rest = rest[1:]
            elif rest[0] in {"-e", "--env"} and len(rest) > 1 and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*(=.*)?", rest[1]):
                rest = rest[2:]
            else:
                return None  # Folders, networks and rights of the visitor's computer.
        return ("docker", rest[0]) if rest and IMAGE.fullmatch(rest[0]) else None
    return None


def text_errors(entry):
    """Everything that can be judged without the network. Applies to added and edited entries."""
    slug = clean(entry["slug"], 80)
    errors = []

    def bad(message):
        errors.append(f"`{slug}` {message}")

    if not re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)*", entry["slug"]) or len(entry["slug"]) > 80:
        bad("needs a slug of lowercase letters, numbers and hyphens")
    for key in entry:
        if key not in FIELDS:
            bad(f"has an unknown field `{clean(key, 40)}`")
    if any(hidden(text) for text in strings(entry)):
        bad("contains hidden or control characters")
    for key, limit in (("name", 60), ("description", 300)):
        value = entry.get(key)
        if not isinstance(value, str) or not value.strip() or len(value) > limit:
            bad(f"needs a `{key}` of at most {limit} characters")
        elif MARKUP.search(value):
            bad(f"`{key}` must be plain text: no Markdown, HTML, links or @names")
    for key in URL_FIELDS:
        value = entry.get(key)
        if value is not None:
            problem = url_problem(value)
            if problem:
                bad(f"`{key}` {problem}")
    repo = entry.get("repo")
    if repo is not None and not (isinstance(repo, str) and GITHUB_URL.fullmatch(repo) and not repo.endswith((".git", "/.", "/.."))):
        bad("`repo` must be exactly https://github.com/owner/repo")
    if entry.get("profile") not in (None, f"https://bestmcpservers.ai/servers/{entry['slug']}"):
        bad("`profile` must be null or https://bestmcpservers.ai/servers/<slug>")
    install = entry.get("install")
    if install is not None and not parse_install(install):
        bad("`install` must be one npx, bunx, uvx, uv tool run, pipx run or docker run command for your published package")
    tools = entry.get("tools")
    if tools is not None and not (isinstance(tools, list) and len(tools) <= 500 and all(isinstance(t, str) and TOOL.fullmatch(t) for t in tools)):
        bad("`tools` must be a list of tool names")
    if entry.get("tier") not in (None, "standard", "verified", "featured"):
        bad("`tier` must be standard, verified or featured")
    return errors


def approved_listing(pr, value):
    """(slug, marks) when the owner's approval names exactly this pull request, else (None, nothing)."""
    m = APPROVAL.fullmatch(value or "")
    ours = role_of(pr) == "bot" and (pr["user"]["login"], pr["user"]["id"]) == BOT
    is_open = pr["state"] == "open" and not pr["merged"] and not pr["draft"]
    if not m or not ours or not is_open or (int(m[1]), m[2]) != (pr["number"], pr["head"]["sha"]):
        return None, frozenset()
    return m[3], frozenset(m[4].split("+"))


def compare(before, after, role, approved=(None, frozenset())):
    """What the pull request changes, and whether this role may. Role: fork, bot or maintainer."""
    errors = []
    old = {s["slug"]: s for s in before["servers"]}
    new = {s["slug"]: s for s in after["servers"]}
    if len(new) != len(after["servers"]):
        errors.append("two entries have the same slug")
    added = [s for s in after["servers"] if s["slug"] not in old]
    edited = [s for s in after["servers"] if s["slug"] in old and s != old[s["slug"]]]
    removed = [slug for slug in old if slug not in new]
    if role == "fork":
        if edited:
            errors.append("this changes existing entries; please open an update issue instead: " + ", ".join(f"`{clean(s['slug'], 80)}`" for s in edited[:10]))
        if removed:
            errors.append("this removes existing entries: " + ", ".join(f"`{clean(s, 80)}`" for s in removed[:10]))
        kept = [s["slug"] for s in after["servers"] if s["slug"] in old]
        if kept != [s["slug"] for s in before["servers"] if s["slug"] in new]:
            errors.append("this reorders existing entries")
        if {k: v for k, v in before.items() if k != "servers"} != {k: v for k, v in after.items() if k != "servers"}:
            errors.append("this changes the categories or the list's own details")
        if len(added) > MAX_NEW:
            errors.append(f"please add at most {MAX_NEW} servers in one pull request")
    elif len(removed) > MAX_REMOVED:
        errors.append(f"this removes {len(removed)} entries; at most {MAX_REMOVED} at a time")
    if role != "maintainer":
        for s in added + edited:
            was = old.get(s["slug"], {})
            slug = clean(s["slug"], 80)
            marks = approved[1] if s["slug"] == approved[0] else frozenset()
            if s.get("official") is not was.get("official", False) and not (s.get("official") is True and "official" in marks):
                errors.append(f"`{slug}` only a maintainer can change `official`; please set it to {str(was.get('official', False)).lower()}, and tell us in the description if you are the vendor")
            if (s.get("tier") or "standard") != (was.get("tier") or "standard") and not (s.get("tier") == "verified" and "verified" in marks):
                errors.append(f"`{slug}` only a maintainer can change `tier`; please leave it out")
    return added, edited, removed, errors


def clashes(added, current):
    """An added entry against main as it is now, which may be ahead of the pull request."""
    errors = []
    slugs = {s["slug"] for s in current["servers"]}
    repos = {(s.get("repo") or "").lower(): s["slug"] for s in current["servers"] if s.get("repo")}
    for s in added:
        slug, repo = clean(s["slug"], 80), str(s.get("repo") or "").lower()
        if s["slug"] in slugs:
            errors.append(f"`{slug}` is already in the list")
        if repo and repo in repos:
            errors.append(f"`{slug}` names a repository that is already listed as `{repos[repo]}`")
    return errors


def package_links(install):
    """(package, repositories its registry names). Repositories is None when the package does not exist."""
    kind, name = parse_install(install)
    if kind == "docker":
        m = re.match(r"ghcr\.io/([^/:@]+)/", name)
        return name, {m[1].lower() + "/*"} if m else set()
    if kind == "npm":
        res = http_request(f"https://registry.npmjs.org/{quote(name, safe='@')}/latest", read_body=True, max_bytes=2_000_000)
    else:
        res = http_request(f"https://pypi.org/pypi/{quote(name, safe='')}/json", read_body=True, max_bytes=20_000_000)
    if res["status"] != 200:
        return name, None
    data = json.loads(res["body"])
    if kind == "npm":
        repo = data.get("repository")
        links = [repo.get("url") if isinstance(repo, dict) else repo]
    else:
        info = data.get("info") or {}
        links = [*(info.get("project_urls") or {}).values(), info.get("home_page")]
    found = [re.search(r"(?:github\.com[/:]|^github:|^)([\w.-]+/[\w.-]+?)(?:\.git)?(?:[/#?]|$)", str(u or ""), re.I) for u in links]
    return name, {m[1].lower() for m in found if m and "github.com" not in m[1].lower() and ":" not in m[1]}


def takes_part(author, full):
    """The sender owns the repository or has commits in it."""
    if author.lower() == full.split("/")[0].lower():
        return True
    try:
        req = urllib.request.Request(f"https://api.github.com/repos/{full}/commits?per_page=1&author={quote(author, safe='')}", headers=github_headers())
        with urllib.request.urlopen(req, timeout=20) as resp:
            return bool(json.loads(resp.read(2_000_000)))
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError):
        return False


def live_checks(entry, author, marks=frozenset()):
    """Network checks for one entry: (errors, notes). Marks: what the owner approved for it."""
    slug = clean(entry["slug"], 80)
    errors, warnings = quality_bar_errors(entry, require_new_fields=True)
    notes = list(warnings)
    for field, url, kind in entry_urls(entry):
        result = check_url(url, kind=kind)
        if result["level"] == "fail":
            errors.append(f"`{slug}` `{field}` does not open: {clean(result['detail'], 120)}")
        elif result["level"] == "warn":
            notes.append(f"`{slug}` `{field}`: {clean(result['detail'], 120)}")
    badge_ok = False
    if entry.get("badge_url"):
        badge = check_badge_url(entry["badge_url"], entry)
        badge_ok = badge["level"] == "pass"
        if not badge_ok:
            errors.append(f"`{slug}` badge: {clean(badge['detail'], 160)}")
    if not entry.get("repo"):
        if "official" in marks:  # A vendor's hosted server; its docs and endpoint were opened above.
            return errors, notes
        errors.append(f"`{slug}` has no GitHub repository; a maintainer adds servers without one")
        return errors, notes
    full = "/".join(GITHUB_URL.fullmatch(entry["repo"]).groups())
    gh = fetch_github_repo(full)
    if not gh.get("ok"):
        errors.append(f"`{slug}` GitHub could not show this repository: {clean(gh.get('error'), 80)}")
        return errors, notes
    if str(gh["full_name"]).lower() != full.lower():
        errors.append(f"`{slug}` this repository is now called {clean(gh['full_name'])}; please use that address")
    if gh["archived"]:
        errors.append(f"`{slug}` the repository is archived")
    if gh["fork"]:
        errors.append(f"`{slug}` the repository is a fork")
    if not gh["recent"]:
        errors.append(f"`{slug}` the repository has had no push in the last 6 months")
    stars = gh["stars"]
    if entry.get("stars") is None or abs(entry["stars"] - stars) > max(5, stars // 20):
        errors.append(f"`{slug}` GitHub shows {stars} stars; please set `stars` to {stars}")
    if stars < STAR_MIN and not badge_ok and "official" not in marks:
        errors.append(f"`{slug}` has {stars} stars. Under {STAR_MIN} we need the badge on your official website or docs page, with its address in `badge_url`")
    if entry.get("stars_are_parent_repo"):
        notes.append(f"`{slug}` says the stars belong to a larger product's repository")
    if not marks and not takes_part(author, full):
        notes.append(f"`{slug}` was sent by {clean(author, 40)}, who neither owns {clean(full)} nor has commits in it")
    if entry.get("install"):
        package, repos = package_links(entry["install"])
        package = clean(package, 80)
        owner = full.split("/")[0].lower()
        if repos is None:
            errors.append(f"`{slug}` the package {package} was not found in its registry")
        elif repos and not repos & {full.lower(), owner + "/*"}:
            errors.append(f"`{slug}` the package {package} says it comes from {clean(sorted(repos)[0])}, not from {clean(full)}")
        elif not repos:
            notes.append(f"`{slug}` the package {package} does not say which repository it comes from")
    return errors, notes


class GitHub:
    def __init__(self, repo):
        self.repo = repo

    def get(self, path):
        req = urllib.request.Request(f"https://api.github.com/repos/{self.repo}{path}", headers=github_headers())
        with urllib.request.urlopen(req, timeout=30) as resp:
            return json.loads(resp.read(20_000_000))

    def file(self, sha, path):
        """A regular file at a commit, as bytes. None when missing; a link or folder is refused."""
        tree = self.get(f"/git/trees/{sha}?recursive=1")
        if tree.get("truncated"):
            raise Refused("the pull request holds too many files")
        for item in tree["tree"]:
            if item["path"] == path:
                if item["mode"] != "100644" or item["type"] != "blob" or item.get("size", 0) > MAX_BYTES:
                    raise Refused(f"{path} must stay an ordinary file")
                return base64.b64decode(self.get(f"/git/blobs/{item['sha']}")["content"])
        return None


def role_of(pr):
    head = (pr["head"].get("repo") or {}).get("full_name")
    if head != pr["base"]["repo"]["full_name"]:
        return "fork"
    return "maintainer" if pr["user"]["type"] == "User" else "bot"


def review(api, pr, live=live_checks, approval=""):
    """(errors, notes, summary line) for a pull request."""
    role, sha = role_of(pr), pr["head"]["sha"]
    if pr["base"]["ref"] != pr["base"]["repo"]["default_branch"]:
        raise Refused("pull requests must target the main branch")
    if pr["changed_files"] > 100 and role != "maintainer":
        raise Refused("this changes more files than the check can read")
    files = api.get(f"/pulls/{pr['number']}/files?per_page=100")
    names = {f["filename"] for f in files}
    other = sorted(names - {DATA, README})
    errors, notes = [], []
    if role == "fork":
        if other:
            errors.append("only data/servers.json may change, not " + ", ".join(f"`{clean(n, 80)}`" for n in other[:10]))
        if any(f["status"] not in {"modified", "changed"} for f in files if f["filename"] in (DATA, README)):
            errors.append("data/servers.json and README.md cannot be removed, renamed or replaced")
        if DATA not in names:
            errors.append("a submission adds an entry to data/servers.json")
    elif role == "bot" and any(n.startswith(GUARDED) for f in files for n in (f["filename"], f.get("previous_filename") or "")):
        errors.append("a bot may not change scripts/ or .github/, where the checks are")
    elif other:
        notes.append("changes files outside the list: " + ", ".join(f"`{clean(n, 80)}`" for n in other[:10]))
    if errors:
        return errors, notes, "not a submission"
    if DATA not in names:
        return errors, notes, "the list itself does not change"

    base = api.get(f"/compare/{pr['base']['sha']}...{sha}")["merge_base_commit"]["sha"]
    raw = {name: api.file(commit, path) for name, commit, path in (("before", base, DATA), ("after", sha, DATA), ("now", pr["base"]["sha"], DATA))}
    if raw["after"] is None:
        raise Refused("data/servers.json is missing")
    before, after, now = (parse(raw[k]) for k in ("before", "after", "now"))
    approved = approved_listing(pr, approval)
    if approved[0]:
        added, edited, removed, _ = compare(before, after, "maintainer")
        same = {k: v for k, v in before.items() if k != "servers"} == {k: v for k, v in after.items() if k != "servers"}
        if [s["slug"] for s in added + edited] != [approved[0]] or removed or other or not same:
            errors.append("the owner's approval is for one listing; this pull request changes something else too")
            approved = (None, frozenset())
    added, edited, removed, found = compare(before, after, role, approved)
    errors += found + clashes(added, now)
    was = {s["slug"]: s for s in before["servers"]}
    for entry in added + edited:
        known = text_errors(was[entry["slug"]]) if entry["slug"] in was else []
        errors += [e for e in text_errors(entry) if e not in known]  # An old flaw does not block another edit.
    if not errors:
        errors += validate_schema_document(after)
        errors += [f"please drop the word \"{h['phrase']}\"" for h in scan_banned_text(json.dumps(added + edited, ensure_ascii=False), DATA)]
    if not errors and README in names:
        readme = api.file(sha, README)
        if readme is None or readme.decode("utf-8", "replace") != generate_readme.render(after):
            errors.append("README.md is not what `python3 scripts/generate_readme.py` makes from your data/servers.json; run it again, or leave README.md out")
    if not errors:  # Only a submission that is clean as text gets its addresses opened.
        for entry in added + (edited if approved[0] else []):
            if role == "maintainer":
                continue
            e, n = live(entry, pr["user"]["login"], approved[1])
            errors += e
            notes += n
    return errors, notes, f"{len(added)} added, {len(edited)} edited, {len(removed)} removed, by a {role}" + (f", approved by the owner: {approved[0]}" if approved[0] else "")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", required=True)
    parser.add_argument("--pr", required=True, type=int)
    parser.add_argument("--sha", help="stop if the pull request has moved on from this commit")
    parser.add_argument("--no-notes", action="store_true")
    args = parser.parse_args()
    api = GitHub(args.repo)
    try:
        pr = api.get(f"/pulls/{args.pr}")
        if args.sha and pr["head"]["sha"] != args.sha:
            raise Refused("the pull request has a newer commit; that one has its own check")
        errors, notes, summary = review(api, pr, approval=os.environ.get("OWNER_APPROVAL", ""))
    except Refused as exc:
        errors, notes, summary = [str(exc)], [], "refused"
    except (urllib.error.URLError, TimeoutError, KeyError, TypeError, AttributeError) as exc:
        errors, notes, summary = [f"the check could not finish ({type(exc).__name__}); run it again"], [], "unfinished"
    for level, items in (("error", errors), ("notice", notes)):
        for item in items:
            print(f"::{level}::{clean_keep(item).replace('%', '%25')}")
    print(f"{summary}: {len(errors)} to fix, {len(notes)} for a person to look at")
    write_summary(errors, notes, summary)
    return 1 if errors or (args.no_notes and notes) else 0


def clean_keep(message):
    """Our own message; anything quoted in it was cleaned when it was put in. One line, always."""
    return "".join(c if unicodedata.category(c)[0] != "C" else " " for c in message)


def write_summary(errors, notes, summary):
    path = os.environ.get("GITHUB_STEP_SUMMARY")
    if not path:
        return
    lines = [f"## {'Please fix' if errors else 'Passed'}", "", clean_keep(summary), ""]
    lines += [f"- {clean_keep(e)}" for e in errors]
    if notes:
        lines += ["", "### For the maintainer", ""] + [f"- {clean_keep(n)}" for n in notes]
    with open(path, "a", encoding="utf-8") as handle:
        handle.write("\n".join(lines) + "\n")


if __name__ == "__main__":
    sys.exit(main())
