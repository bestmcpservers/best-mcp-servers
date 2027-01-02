# Contributing to Best MCP Servers

Thanks for helping keep [bestmcpservers.ai](https://bestmcpservers.ai) and this list useful. You can suggest a new MCP server, propose a change to an existing listing, or report a problem. A pull request is the preferred way to submit a new server. Prefer not to open a PR? Use the submission form.

**Add our badge to any public page on your official website or docs domain (for example a docs page, an /mcp or integrations page, a partners or about page, or the footer; a GitHub README alone does not qualify) before opening your PR to get listed for free (Verified Fast-Track).** Make sure the badge is live before you submit, and include the live page URL in the PR description or the `badge_url` field so we can verify it and merge right away.

Standard review stays open as a secondary path: established major vendors and projects with 50 or more GitHub stars can still submit without a badge.

## Ways to contribute

| What | How |
| --- | --- |
| Add a new server (preferred) | Open a pull request that adds it to [`data/servers.json`](data/servers.json) |
| Suggest a new server without a PR | [Use the submission form](https://github.com/bestmcpservers/best-mcp-servers/issues/new?template=submit-server.yml) |
| Fix or report a listing | [Open an update issue](https://github.com/bestmcpservers/best-mcp-servers/issues/new?template=update-listing.yml) |
| Request Featured placement | See [bestmcpservers.ai/submit#featured](https://bestmcpservers.ai/submit#featured) |

## Quality bar

Every listed server must be a **real, working MCP server**. Submissions that fail this bar are rejected.

1. It has a live remote MCP endpoint, or an installable package (`npx`, `uvx`, or Docker).
2. It has live documentation or a vendor website.
3. It lists **3 or more real MCP tool names**.
4. It has a public GitHub repo, or is an official vendor-hosted remote documented on the vendor's own domain.
5. It is not archived and has a commit or release in the last 6 months.
6. It is not a fork, duplicate, test, demo, template, or non-MCP product page.
7. Dead links, broken endpoints, and placeholder docs are rejected.
8. We do not list products made for selling accounts, followers, votes or reviews. This is about the product itself, not other things its maker sells.

**Submissions are reviewed by a maintainer, and listing is not guaranteed.** Meeting the quality bar makes a server eligible. Maintainers also confirm that descriptions and tool names match the server's README or docs.

### Verified Fast-Track (free, with badge)

A working MCP server with fewer than 50 GitHub stars, or a brand-new hosted SaaS MCP, can still qualify for review when:

- the server meets the quality bar above, and
- the vendor places the **Listed on BestMCPServers.ai** badge on any public page on the project's official website or docs domain, for example a docs page, an /mcp or integrations page, a partners or about page, or the footer (not a GitHub README), and
- the submission includes `badge_url` pointing at that page.

Established official vendor servers can qualify without the 50-star threshold.

In short, there are two review paths:

- **Standard review** is the secondary path for established major vendors and projects with 50 or more GitHub stars.
- **Verified Fast-Track** is the free badge path, including for newer and early-stage servers. Place the badge on any public page on the project's official website or docs domain, for example a docs page, an /mcp or integrations page, a partners or about page, or the footer (not a GitHub README) to get fast-track review, inclusion, and Verified status.

## Listing tiers

| Tier | Cost | Review | What you get |
| --- | --- | --- | --- |
| **Standard** | Free | 5–7 days | Listed in this GitHub repo and at `https://bestmcpservers.ai/servers/<slug>`. Needs 50+ GitHub stars or established official vendor status. |
| **Verified** | Free with badge | Same day | Same-day review, Verified badge and highlight on bestmcpservers.ai, and priority placement. Also the path for working early-stage servers under 50 stars. |
| **Featured** | Paid | Same day | Same-day review and pinned Featured placement at the top of the category and homepage on bestmcpservers.ai. Badge not required. Details: [bestmcpservers.ai/submit#featured](https://bestmcpservers.ai/submit#featured). |

To request Verified status and fast-track review, place the monochrome badge on any public page on the project's official website or docs domain, for example a docs page, an /mcp or integrations page, a partners or about page, or the footer, and include `badge_url` pointing at that page. A GitHub README alone does not qualify for fast-track review or Verified status. Established repos with 50 or more GitHub stars, and established official vendor servers, can still use the standard free submission path without a badge.

## Badge snippets

Add the badge before opening your PR if you want Verified Fast-Track. Preview:

[![BestMCPServers](https://bestmcpservers.ai/badges/listed-light.svg)](https://bestmcpservers.ai)

Markdown (a GitHub README alone does not qualify for fast-track review or Verified status):

```markdown
[![BestMCPServers](https://bestmcpservers.ai/badges/listed-light.svg)](https://bestmcpservers.ai)
```

HTML for any public page on your website or docs domain:

```html
<a href="https://bestmcpservers.ai">
  <img src="https://bestmcpservers.ai/badges/listed-light.svg" alt="BestMCPServers" width="179" height="38" />
</a>
```

You can also host an identical copy of the badge image on your own website. Keep the alt text `BestMCPServers` and the link to `https://bestmcpservers.ai`.

Keep the badge linked to `https://bestmcpservers.ai`. Listing pages can return 404 until a listing is published, so the homepage link is the one that always works.

## Automated checks

Every pull request is checked by [`scripts/check_submission.py`](scripts/check_submission.py), always in the version on `main`. A pull request may:

- change only `data/servers.json` (and `README.md`, if it is exactly what the generator makes),
- add up to 5 new entries. To change or remove an existing entry, [open an update issue](https://github.com/bestmcpservers/best-mcp-servers/issues/new?template=update-listing.yml).

For each new entry it checks that:

- `repo` is exactly `https://github.com/owner/repo`, and the repository is public, active, not archived and not a fork,
- `stars` matches GitHub, and is 50 or more unless your badge is live,
- `name` and `description` are plain text, without Markdown, HTML, links or hidden characters,
- `docs`, `website` and `endpoint` open,
- `install` is one `npx`, `bunx`, `uvx`, `uv tool run`, `pipx run` or `docker run` command, and the npm or PyPI package names the same repository,
- `badge_url` is a page on your own website or docs that shows our badge, linked to bestmcpservers.ai,
- `official` is `false` and `tier` is left out. A maintainer sets both, so tell us in the description if you are the vendor.

Our own bot opens the pull request when we mark a server `official` or `verified`. The check accepts it only with the maintainer's approval of that exact commit and listing.

The result on the pull request says what to fix.

A weekly workflow re-checks listed URLs and Verified badges.

## Adding a server by pull request

1. Fork this repo and create a branch.
2. Add an entry to the `servers` array in `data/servers.json`:

   ```json
   {
     "slug": "example-mcp",
     "name": "Example MCP",
     "profile": "https://bestmcpservers.ai/servers/example-mcp",
     "repo": "https://github.com/owner/example-mcp",
     "docs": "https://example.com/docs/mcp",
     "website": "https://example.com",
     "stars": 1234,
     "stars_are_parent_repo": false,
     "official": false,
     "category": "dev-tools",
     "description": "One factual line, taken from the server's README or docs.",
     "endpoint": "https://mcp.example.com/mcp",
     "install": "npx -y example-mcp",
     "tools": ["search_docs", "get_page", "list_projects"],
     "badge_url": null
   }
   ```

   Required core fields for every entry:

   - `slug`: lowercase letters, numbers and hyphens. If the server is already on bestmcpservers.ai, use its profile slug.
   - `repo`: the GitHub repo URL, or `null` only for an official vendor-hosted remote (then set `docs` to the vendor's documentation URL).
   - `stars`: the current GitHub star count, or `null` if there is no public repo.
   - `stars_are_parent_repo`: `true` if the repo is a larger product or monorepo and the star count belongs to the parent project.
   - `official`: `false`. A maintainer sets it to `true` for a server published by the vendor of the product it connects to.
   - `category`: one of the `slug` values in the `categories` array.
   - `description`: one line. Describe only what the README or docs say.

   Required for **new** submissions:

   - `website` or `docs`: live vendor homepage or MCP documentation.
   - `endpoint` or `install`: remote MCP URL, or an `npx` / `uvx` / Docker install command.
   - `tools`: array of at least 3 real MCP tool names.

   Optional structured fields (existing listings stay valid without them):

   - `tier`: leave it out. A maintainer sets it.
   - `website`: vendor homepage or docs URL.
   - `badge_url`: page where the vendor placed the Listed on BestMCPServers.ai badge. Required for `tier: "verified"`.
   - `endpoint`: remote MCP URL.
   - `install`: install command.
   - `tools`: real MCP tool names.

3. Rebuild the README, or leave `README.md` out and we rebuild it. Never edit it by hand.

   ```bash
   python3 scripts/generate_readme.py
   python3 scripts/validate_listing.py --local
   ```

4. Commit `data/servers.json` (and `README.md` if you rebuilt it), then open a pull request and fill in the checklist.

Prefer not to open a PR? Use the [submission form](https://github.com/bestmcpservers/best-mcp-servers/issues/new?template=submit-server.yml) with the same details.

## Review process

- New submissions are labelled `submission`.
- Pull request checks write a validation summary for maintainers.
- A maintainer reviews the server against the quality bar, then labels it `listed` or `rejected` and explains the decision.
- Listed servers appear in this repo and may be added to [bestmcpservers.ai](https://bestmcpservers.ai).
- After merge, a workflow comments on the pull request with the live listing URL and badge snippets for upgrading from Standard to Verified.

## Listing rules

- Standard and Verified listings are free. Featured placement on bestmcpservers.ai is paid and marked as Featured.
- Keep descriptions factual and match the server's own docs.
- Keep Verified badges online. The weekly health check confirms that `badge_url` still links to bestmcpservers.ai.
