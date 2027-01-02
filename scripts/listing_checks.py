#!/usr/bin/env python3
"""Shared helpers for catalog validation, live URL checks, and badge detection."""
from __future__ import annotations

import ipaddress
import json
import os
import re
import socket
import ssl
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parent.parent
DATA_PATH = ROOT / "data" / "servers.json"
SCHEMA_PATH = ROOT / "data" / "servers.schema.json"
README_PATH = ROOT / "README.md"

SITE_HOST = "bestmcpservers.ai"
STAR_MIN = 50
MAX_AGE_DAYS = 183
HTTP_TIMEOUT = 20
USER_AGENT = "BestMCPServers-ListingCheck/1.0 (+https://bestmcpservers.ai)"
TIERS = {"standard", "verified", "featured"}
SLUG_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
GITHUB_REPO_RE = re.compile(
    r"github\.com[:/]+([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+)", re.I
)
INSTALL_RE = re.compile(
    r"^(npx|uvx|uv|pipx|pip|docker|pnpm|yarn|bunx|npm)\b", re.I
)

# Phrases that must never appear in repo copy, docs, templates, comments, or diffs.
# Built from parts so this source file does not contain the phrases themselves.
_STEM = "vet" + "ted"
BANNED_PHRASES = (
    "hand-" + _STEM,
    "actually " + _STEM,
    "actually " + "check" + "ed",
    _STEM,
)

SKIP_SCAN_DIRS = {".git", "__pycache__", ".venv", "node_modules"}
SKIP_SCAN_SUFFIXES = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".ico", ".woff", ".woff2"}

REQUIRED_CORE = (
    "slug",
    "name",
    "profile",
    "repo",
    "docs",
    "stars",
    "stars_are_parent_repo",
    "official",
    "category",
    "description",
)


class BadgeFinder(HTMLParser):
    """Our badge image inside a followed link to our site. Text that only looks like it does not count."""

    INERT = {"textarea", "title", "template", "iframe", "noscript", "xmp", "noembed", "noframes", "script", "style"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.inert, self.link, self.verified, self.restricted = [], None, False, False
        self.homepage = False

    def handle_starttag(self, tag, attrs):
        if self.inert:
            return
        attrs = {k: v or "" for k, v in reversed(attrs)}
        if tag in self.INERT:
            self.inert.append(tag)
        elif tag == "a":
            ours = our_address(attrs.get("href", ""))
            self.homepage = ours and homepage_address(attrs.get("href", ""))
            self.link = set(attrs.get("rel", "").lower().split()) if ours else None
        elif tag == "img" and self.link is not None and (
            our_address(attrs.get("src", ""), badge=True)
            or (self.homepage and attrs.get("src", "").strip() and attrs.get("alt", "").strip() in BADGE_ALTS)
        ):
            if self.link & {"nofollow", "ugc", "sponsored"}:
                self.restricted = True
            else:
                self.verified = True

    handle_startendtag = handle_starttag

    def handle_endtag(self, tag):
        if self.inert:
            if tag == self.inert[-1]:
                self.inert.pop()
        elif tag == "a":
            self.link = None


# Images with these alt texts can also be copies hosted by the maker.
BADGE_ALTS = {"BestMCPServers", "Listed on BestMCPServers.ai"}


def homepage_address(url):
    parsed = urlparse(url.strip())
    return parsed.path in ("", "/") and not parsed.params and not parsed.query and not parsed.fragment


def our_address(url, badge=False):
    parsed = urlparse(url.strip())
    if parsed.scheme != "https" or (parsed.netloc.lower().removeprefix("www.")) != SITE_HOST:
        return False
    return not badge or bool(re.fullmatch(r"/badges/listed-(light|dark)\.svg", parsed.path))


def load_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def listing_tier(entry):
    tier = (entry.get("tier") or "standard")
    if isinstance(tier, str):
        tier = tier.strip().lower()
    return tier if tier in TIERS else "standard"


def parse_github_repo(url):
    if not url:
        return None
    match = GITHUB_REPO_RE.search(str(url).strip())
    if not match:
        return None
    owner, name = match.group(1), match.group(2)
    name = re.sub(r"\.git$", "", name)
    return f"{owner}/{name}"


def is_http_url(value):
    if not value or not isinstance(value, str):
        return False
    parsed = urlparse(value.strip())
    return parsed.scheme in {"http", "https"} and bool(parsed.netloc)


def looks_like_install(value):
    if not value or not isinstance(value, str):
        return False
    text = value.strip()
    if is_http_url(text):
        return True
    return bool(INSTALL_RE.search(text))


def github_headers():
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": USER_AGENT,
        "X-GitHub-Api-Version": "2022-11-28",
    }
    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return headers


def public_host(url):
    """False for addresses inside our own network. Every hop of a redirect is asked again."""
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        return False
    found = socket.getaddrinfo(parsed.hostname, parsed.port or 443, type=socket.SOCK_STREAM)
    return all(ipaddress.ip_address(item[4][0].split("%")[0]).is_global for item in found)


class PublicRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not public_host(newurl):
            raise urllib.error.URLError("redirects to a private address")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def http_request(url, method="GET", timeout=HTTP_TIMEOUT, read_body=False, max_bytes=400_000):
    req = urllib.request.Request(url, method=method, headers={"User-Agent": USER_AGENT, "Accept": "*/*"})
    context = ssl.create_default_context()
    try:
        if not public_host(url):
            raise urllib.error.URLError("not a public address")
        opener = urllib.request.build_opener(urllib.request.HTTPSHandler(context=context), PublicRedirects())
        with opener.open(req, timeout=timeout) as resp:
            body = resp.read(max_bytes) if read_body else b""
            return {
                "ok": True,
                "status": resp.status,
                "final_url": resp.geturl(),
                "body": body.decode("utf-8", errors="replace") if read_body else "",
                "type": resp.headers.get_content_type(),
                "error": None,
            }
    except urllib.error.HTTPError as exc:
        body = b""
        if read_body:
            try:
                body = exc.read(max_bytes)
            except Exception:
                body = b""
        return {
            "ok": False,
            "status": exc.code,
            "final_url": url,
            "body": body.decode("utf-8", errors="replace") if read_body else "",
            "error": f"HTTP {exc.code}",
        }
    except urllib.error.URLError as exc:
        reason = exc.reason
        if isinstance(reason, socket.gaierror):
            msg = f"DNS error: {reason}"
        else:
            msg = f"Network error: {reason}"
        return {"ok": False, "status": None, "final_url": url, "body": "", "error": msg}
    except TimeoutError:
        return {"ok": False, "status": None, "final_url": url, "body": "", "error": "Timed out"}
    except Exception as exc:
        return {"ok": False, "status": None, "final_url": url, "body": "", "error": str(exc)}


def classify_http(result, kind="page"):
    """Return (level, detail). level is pass, warn, or fail."""
    status = result.get("status")
    if result.get("error") and status is None:
        return "fail", result["error"]
    if status is None:
        return "fail", result.get("error") or "No HTTP status"
    if kind == "endpoint":
        if status in {401, 403, 405} or 200 <= status < 400:
            note = "reachable"
            if status in {401, 403, 405}:
                note = f"reachable (HTTP {status} is accepted for authenticated MCP endpoints)"
            return "pass", note
        if status == 404 or status >= 500:
            return "fail", f"HTTP {status}"
        return "fail", f"HTTP {status}"
    if 200 <= status < 400:
        return "pass", f"HTTP {status}"
    if status in {401, 403}:
        return "warn", f"HTTP {status} (page exists but blocked the checker)"
    if status == 404 or status >= 500:
        return "fail", f"HTTP {status}"
    return "fail", f"HTTP {status}"


def check_url(url, kind="page"):
    if not is_http_url(url):
        return {"url": url, "kind": kind, "level": "fail", "detail": "Not an http(s) URL", "status": None}
    result = http_request(url, method="HEAD")
    # Some hosts reject HEAD; retry with GET.
    if result.get("status") in {405, 403, 400} or (result.get("status") is None and result.get("error")):
        result = http_request(url, method="GET", read_body=False)
    elif result.get("status") is None:
        result = http_request(url, method="GET", read_body=False)
    level, detail = classify_http(result, kind=kind)
    return {
        "url": url,
        "kind": kind,
        "level": level,
        "detail": detail,
        "status": result.get("status"),
        "final_url": result.get("final_url"),
    }


def fetch_github_repo(full_name):
    url = f"https://api.github.com/repos/{full_name}"
    req = urllib.request.Request(url, headers=github_headers())
    try:
        with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT) as resp:
            payload = json.loads(resp.read().decode())
            pushed = payload.get("pushed_at")
            recent = False
            if pushed:
                dt = datetime.fromisoformat(pushed.replace("Z", "+00:00"))
                recent = dt >= datetime.now(timezone.utc) - timedelta(days=MAX_AGE_DAYS)
            return {
                "ok": True,
                "full_name": payload.get("full_name"),
                "html_url": payload.get("html_url"),
                "stars": payload.get("stargazers_count", 0),
                "archived": bool(payload.get("archived")),
                "fork": bool(payload.get("fork")),
                "pushed_at": pushed,
                "recent": recent,
                "error": None,
            }
    except urllib.error.HTTPError as exc:
        return {"ok": False, "error": f"GitHub API HTTP {exc.code}", "stars": None}
    except Exception as exc:
        return {"ok": False, "error": str(exc), "stars": None}


SHARED_HOSTS = {"github.com", "gitlab.com", "npmjs.com", "pypi.org", "medium.com", "dev.to", "x.com", "twitter.com", "linkedin.com", "youtube.com", "reddit.com", "notion.site", "docs.google.com", "sites.google.com", "substack.com", "ko-fi.com", "buymeacoffee.com", "patreon.com"}


def badge_page_problem(url, entry):
    """The badge must be on the project's own website or docs page."""
    host = lambda u: (urlparse(u or "").hostname or "").lower().removeprefix("www.")
    here, parsed = host(url), urlparse(url)
    if parsed.query:
        return "use a plain page address, without a ? part"
    if any(here == h or here.endswith("." + h) for h in SHARED_HOSTS | {SITE_HOST}):
        return "the badge must be on the official website or docs page; a GitHub README or profile page does not count"
    own = [h for h in (host(entry.get(k)) for k in ("website", "docs", "endpoint")) if h and h not in SHARED_HOSTS]
    repo = (entry.get("repo") or "").lower().removeprefix("https://github.com/").split("/")
    if len(repo) == 2 and here == f"{repo[0]}.github.io":
        root = repo[1] == here
        return None if root or parsed.path.lower().startswith(f"/{repo[1]}/") else "this GitHub Pages address belongs to another repository"
    if here.endswith(".github.io"):
        return "this GitHub Pages address belongs to another account"
    if not any(here == h or here.endswith("." + h) or h.endswith("." + here) for h in own):
        return "the badge page is not on the website, docs or endpoint domain of this entry"
    return None


def check_badge_url(url, entry=None):
    if not is_http_url(url):
        return {"url": url, "level": "fail", "detail": "badge_url is not a web address", "found": False}
    problem = badge_page_problem(url, entry) if entry else None
    if problem:
        return {"url": url, "level": "fail", "detail": problem, "found": False}
    result = http_request(url, method="GET", read_body=True, max_bytes=3_000_000)
    level, detail = classify_http(result, kind="page")
    if level != "pass":
        return {"url": url, "level": "fail", "detail": detail, "found": False, "status": result.get("status")}
    if entry and result["final_url"] != url:
        problem = badge_page_problem(result["final_url"], entry)
        if problem:
            return {"url": url, "level": "fail", "detail": f"after a redirect, {problem}", "found": False}
    finder = BadgeFinder()
    finder.feed(result.get("body") or "")
    found = finder.verified or finder.restricted
    if finder.verified:
        detail = "Badge link verified"
    elif finder.restricted:
        detail = "Badge link found but did not pass verification"
    else:
        detail = "The page does not show our badge image inside a link to bestmcpservers.ai"
    return {
        "url": url,
        "level": "pass" if finder.verified else "fail",
        "detail": detail,
        "found": found,
        "status": result.get("status"),
        "badge": {"found": found, "verified": finder.verified, "restricted": finder.restricted},
    }


def scan_banned_text(text, source):
    hits = []
    lowered = text.lower()
    for phrase in BANNED_PHRASES:
        start = 0
        while True:
            idx = lowered.find(phrase, start)
            if idx < 0:
                break
            line = text.count("\n", 0, idx) + 1
            hits.append({"source": source, "phrase": phrase, "line": line})
            start = idx + len(phrase)
    return hits


def scan_repo_banned_words(root=ROOT):
    hits = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in SKIP_SCAN_DIRS]
        for name in filenames:
            path = Path(dirpath) / name
            if path.suffix.lower() in SKIP_SCAN_SUFFIXES:
                continue
            try:
                text = path.read_text(encoding="utf-8")
            except (UnicodeDecodeError, OSError):
                continue
            rel = str(path.relative_to(root))
            hits.extend(scan_banned_text(text, rel))
    return hits


def validate_schema_document(data):
    errors = []
    if not isinstance(data, dict):
        return ["Catalog root must be a JSON object."]
    for key in ("name", "site", "categories", "servers"):
        if key not in data:
            errors.append(f"Missing top-level field `{key}`.")
    if not isinstance(data.get("categories"), list) or not data.get("categories"):
        errors.append("`categories` must be a non-empty array.")
        cats = []
    else:
        cats = data["categories"]
    cat_slugs = []
    for i, cat in enumerate(cats):
        if not isinstance(cat, dict):
            errors.append(f"Category #{i + 1} must be an object.")
            continue
        slug = cat.get("slug")
        if not slug or not SLUG_RE.match(str(slug)):
            errors.append(f"Category #{i + 1} has an invalid slug.")
        else:
            cat_slugs.append(slug)
        if not cat.get("label"):
            errors.append(f"Category `{slug or i}` is missing a label.")
    if len(cat_slugs) != len(set(cat_slugs)):
        errors.append("Category slugs must be unique.")
    servers = data.get("servers")
    if not isinstance(servers, list):
        errors.append("`servers` must be an array.")
        return errors
    known_cats = set(cat_slugs)
    slugs = []
    profiles = []
    websites = []
    for i, entry in enumerate(servers):
        prefix = f"servers[{i}]"
        if not isinstance(entry, dict):
            errors.append(f"{prefix} must be an object.")
            continue
        slug = entry.get("slug") or f"#{i + 1}"
        prefix = f"`{slug}`"
        for field in REQUIRED_CORE:
            if field not in entry:
                errors.append(f"{prefix} is missing required field `{field}`.")
        if entry.get("slug") and not SLUG_RE.match(str(entry["slug"])):
            errors.append(f"{prefix} has an invalid slug.")
        if entry.get("slug"):
            slugs.append(entry["slug"])
        if entry.get("category") and known_cats and entry["category"] not in known_cats:
            errors.append(f"{prefix} uses unknown category `{entry['category']}`.")
        if "stars" in entry and entry["stars"] is not None and not isinstance(entry["stars"], int):
            errors.append(f"{prefix} `stars` must be an integer or null.")
        for flag in ("stars_are_parent_repo", "official"):
            if flag in entry and not isinstance(entry[flag], bool):
                errors.append(f"{prefix} `{flag}` must be a boolean.")
        for url_field in ("profile", "repo", "docs", "website", "badge_url", "endpoint"):
            value = entry.get(url_field)
            if value in (None, ""):
                continue
            if not is_http_url(value):
                errors.append(f"{prefix} `{url_field}` must be an http(s) URL or null.")
        if entry.get("profile"):
            profiles.append(entry["profile"].rstrip("/").lower())
        if entry.get("website"):
            websites.append(entry["website"].rstrip("/").lower())
        if "tier" in entry and entry["tier"] not in (None, "") and listing_tier(entry) != str(entry.get("tier")).strip().lower():
            errors.append(f"{prefix} `tier` must be standard, verified, or featured.")
        if "tier" in entry and entry["tier"] not in TIERS and entry["tier"] not in (None, ""):
            errors.append(f"{prefix} `tier` must be standard, verified, or featured.")
        if "tools" in entry and entry["tools"] is not None:
            tools = entry["tools"]
            if not isinstance(tools, list) or any(not isinstance(t, str) or not t.strip() for t in tools):
                errors.append(f"{prefix} `tools` must be an array of tool name strings.")
            elif len(tools) != len(set(tools)):
                errors.append(f"{prefix} `tools` must be unique.")
        if "install" in entry and entry["install"] not in (None, "") and not isinstance(entry["install"], str):
            errors.append(f"{prefix} `install` must be a string or null.")
        if listing_tier(entry) == "verified" and not entry.get("badge_url"):
            errors.append(f"{prefix} is `verified` but has no `badge_url`.")
    if len(slugs) != len(set(slugs)):
        dupes = sorted({s for s in slugs if slugs.count(s) > 1})
        errors.append("Duplicate slugs: " + ", ".join(dupes))
    if len(profiles) != len(set(profiles)):
        errors.append("Duplicate profile URLs found.")
    return errors


def quality_bar_errors(entry, require_new_fields=True):
    errors = []
    warnings = []
    slug = entry.get("slug", "?")
    docs_or_site = entry.get("docs") or entry.get("website")
    if require_new_fields:
        if not docs_or_site:
            errors.append(f"`{slug}` needs a live `docs` or `website` URL.")
        if not entry.get("endpoint") and not entry.get("install"):
            errors.append(f"`{slug}` needs a remote `endpoint` or an `install` command.")
        tools = entry.get("tools") or []
        if not isinstance(tools, list) or len([t for t in tools if str(t).strip()]) < 3:
            errors.append(f"`{slug}` must list at least 3 real MCP tool names in `tools`.")
        if not entry.get("repo") and not entry.get("official"):
            errors.append(f"`{slug}` needs a public GitHub `repo`, or `official: true` with vendor docs.")
        if not entry.get("repo") and not docs_or_site:
            errors.append(f"`{slug}` has no repo and no vendor documentation URL.")
    if entry.get("install") and not looks_like_install(entry["install"]) and not is_http_url(entry["install"]):
        warnings.append(f"`{slug}` install value does not look like npx, uvx, Docker, or a URL.")
    if listing_tier(entry) == "verified" and not entry.get("badge_url"):
        errors.append(f"`{slug}` requested Verified but did not provide `badge_url`.")
    return errors, warnings


def entry_urls(entry):
    urls = []
    for field, kind in (
        ("repo", "page"),
        ("docs", "page"),
        ("website", "page"),
        ("endpoint", "endpoint"),
        ("badge_url", "page"),
    ):
        value = entry.get(field)
        if value:
            urls.append((field, value, kind))
    return urls
