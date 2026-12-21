#!/usr/bin/env python3
"""Generate the GitHub stats cards for the profile README.

Reads public data from GitHub's GraphQL API and writes three SVG files:
stats.svg, languages.svg and streak.svg. Standard library only.

Files are written only after every request has succeeded, so a failed run
leaves the previous cards untouched.
"""

import json
import os
import sys
import time
import urllib.error
import urllib.request
from datetime import date, datetime, timedelta
from html import escape
from pathlib import Path
from zoneinfo import ZoneInfo

# ---------------------------------------------------------------- settings ---

# Languages to leave out, e.g. {"Jupyter Notebook", "HTML"}.
HIDE_LANGUAGES = set()

MAX_LANGUAGES = 6

# Decides when "today" ends for the current streak.
TIMEZONE = "America/Mexico_City"

THEME = {
    "background": "#141321",
    "border": "#2d2a45",
    "title": "#fe428e",
    "accent": "#f8d847",
    "text": "#a9fef7",
    "muted": "#8f9bb3",
}

USERNAME = os.environ.get("GITHUB_REPOSITORY_OWNER", "israelarc")
OUTPUT_DIR = Path(os.environ.get("OUTPUT_DIR", "assets/github-stats"))
API_URL = os.environ.get("GITHUB_GRAPHQL_URL", "https://api.github.com/graphql")

# --------------------------------------------------------------------- API ---

PROFILE_QUERY = """
query Profile($login: String!) {
  user(login: $login) {
    pullRequests { totalCount }
    issues { totalCount }
    repositories(ownerAffiliations: OWNER, privacy: PUBLIC) { totalCount }
    contributionsCollection { contributionYears }
  }
}
"""

REPOS_QUERY = """
query Repos($login: String!, $cursor: String) {
  user(login: $login) {
    repositories(first: 100, after: $cursor, ownerAffiliations: OWNER,
                 isFork: false, privacy: PUBLIC) {
      pageInfo { hasNextPage endCursor }
      nodes {
        stargazerCount
        languages(first: 20, orderBy: {field: SIZE, direction: DESC}) {
          edges { size node { name color } }
        }
      }
    }
  }
}
"""

YEAR_QUERY = """
query Year($login: String!, $from: DateTime!, $to: DateTime!) {
  user(login: $login) {
    contributionsCollection(from: $from, to: $to) {
      totalCommitContributions
      contributionCalendar {
        weeks { contributionDays { date contributionCount } }
      }
    }
  }
}
"""


def graphql(token, query, **variables):
    """Run a query, retrying temporary failures, and return its user object."""
    body = json.dumps({"query": query, "variables": variables}).encode()
    headers = {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
        "User-Agent": f"{USERNAME}-profile-stats",
    }
    attempts = 5
    for attempt in range(1, attempts + 1):
        try:
            request = urllib.request.Request(API_URL, data=body, headers=headers)
            with urllib.request.urlopen(request, timeout=30) as response:
                payload = json.load(response)
            if payload.get("errors"):
                raise RuntimeError(json.dumps(payload["errors"]))
            if not (payload.get("data") or {}).get("user"):
                raise RuntimeError(f"no user data returned for {USERNAME!r}")
            return payload["data"]["user"]
        except urllib.error.HTTPError as error:
            if error.code == 401:
                raise SystemExit("GitHub rejected the token (401).") from error
            problem = error
        except (OSError, ValueError, RuntimeError) as error:
            problem = error
        if attempt == attempts:
            raise SystemExit(f"GitHub API failed {attempts} times: {problem}")
        delay = 2**attempt
        print(f"Attempt {attempt} failed ({problem}); retrying in {delay}s")
        time.sleep(delay)


def fetch(token, today):
    """Collect everything the cards need."""
    profile = graphql(token, PROFILE_QUERY, login=USERNAME)

    stars, languages, cursor = 0, {}, None
    while True:
        page = graphql(token, REPOS_QUERY, login=USERNAME, cursor=cursor)["repositories"]
        for repo in page["nodes"]:
            stars += repo["stargazerCount"]
            for edge in repo["languages"]["edges"]:
                name = edge["node"]["name"]
                if name in HIDE_LANGUAGES:
                    continue
                entry = languages.setdefault(
                    name, {"size": 0, "color": edge["node"]["color"] or THEME["muted"]}
                )
                entry["size"] += edge["size"]
        if not page["pageInfo"]["hasNextPage"]:
            break
        cursor = page["pageInfo"]["endCursor"]

    commits, days = 0, {}
    years = set(profile["contributionsCollection"]["contributionYears"]) | {today.year}
    for year in sorted(years):
        # The API accepts at most one year per request.
        data = graphql(
            token,
            YEAR_QUERY,
            login=USERNAME,
            **{"from": f"{year}-01-01T00:00:00Z", "to": f"{year}-12-31T23:59:59Z"},
        )["contributionsCollection"]
        commits += data["totalCommitContributions"]
        for week in data["contributionCalendar"]["weeks"]:
            for item in week["contributionDays"]:
                days[date.fromisoformat(item["date"])] = item["contributionCount"]

    return {
        "commits": commits,
        "pull_requests": profile["pullRequests"]["totalCount"],
        "issues": profile["issues"]["totalCount"],
        "repos": profile["repositories"]["totalCount"],
        "stars": stars,
        "this_year": sum(n for day, n in days.items() if day.year == today.year),
        "languages": languages,
        "days": days,
    }


def streaks(days, today):
    """Return (current, longest), each as (length, first day, last day)."""
    longest = run = (0, None, None)
    for day in sorted(d for d, count in days.items() if count > 0):
        follows = run[2] is not None and day - run[2] == timedelta(days=1)
        run = (run[0] + 1, run[1], day) if follows else (1, day, day)
        if run[0] > longest[0]:
            longest = run
    # A streak is still alive if today has no contributions yet.
    alive = run[2] is not None and today - run[2] <= timedelta(days=1)
    return (run if alive else (0, None, None)), longest


# --------------------------------------------------------------------- SVG ---

WIDTH, HEIGHT = 410, 195


def number(value):
    return f"{value:,}" if value < 100_000 else f"{value / 1000:,.0f}k"


def date_range(first, last):
    def show(day):
        return f"{day:%b} {day.day}, {day.year}"

    if first == last:
        return show(first)
    if first.year == last.year:
        return f"{first:%b} {first.day} – {show(last)}"
    return f"{show(first)} – {show(last)}"


def text(x, y, value, css, anchor="start"):
    return f'<text x="{x}" y="{y}" class="{css}" text-anchor="{anchor}">{escape(str(value))}</text>'


def card(title, description, body):
    t = THEME
    return f"""<svg xmlns="http://www.w3.org/2000/svg" width="{WIDTH}" height="{HEIGHT}" viewBox="0 0 {WIDTH} {HEIGHT}" role="img" aria-labelledby="title desc">
<title id="title">{escape(title)}</title>
<desc id="desc">{escape(description)}</desc>
<style>
text {{ font-family: 'Segoe UI', Ubuntu, 'Helvetica Neue', Arial, sans-serif; }}
.title {{ font-size: 17px; font-weight: 600; fill: {t["title"]}; }}
.value {{ font-size: 24px; font-weight: 700; fill: {t["accent"]}; }}
.label {{ font-size: 12px; fill: {t["text"]}; }}
.muted {{ font-size: 11px; fill: {t["muted"]}; }}
</style>
<rect x="0.5" y="0.5" width="{WIDTH - 1}" height="{HEIGHT - 1}" rx="8" fill="{t["background"]}" stroke="{t["border"]}"/>
{text(24, 35, title, "title")}
{body}
</svg>
"""


def stats_card(data):
    metrics = [
        ("Commits", data["commits"]),
        ("Pull requests", data["pull_requests"]),
        ("Issues", data["issues"]),
        ("Contributions this year", data["this_year"]),
        ("Stars earned", data["stars"]),
        ("Public repos", data["repos"]),
    ]
    columns, rows = (24, 180, 296), (81, 144)
    body = []
    for index, (label, value) in enumerate(metrics):
        x, y = columns[index % 3], rows[index // 3]
        body += [text(x, y, number(value), "value"), text(x, y + 20, label, "label")]
    description = ", ".join(f"{label}: {number(value)}" for label, value in metrics)
    return card("GitHub Stats", description, "\n".join(body))


def languages_card(data):
    title = "Most Used Languages"
    ranked = sorted(data["languages"].items(), key=lambda item: (-item[1]["size"], item[0]))
    ranked = ranked[:MAX_LANGUAGES]
    total = sum(entry["size"] for _, entry in ranked)
    if not total:
        return card(title, "No languages yet", text(24, 81, "No public code yet", "label"))

    bar_x, bar_width = 24, WIDTH - 48
    body = [
        f'<clipPath id="bar"><rect x="{bar_x}" y="54" width="{bar_width}" height="10" rx="5"/></clipPath>',
        '<g clip-path="url(#bar)">',
    ]
    x = float(bar_x)
    for _, entry in ranked:
        width = bar_width * entry["size"] / total
        body.append(
            f'<rect x="{x:.2f}" y="54" width="{width:.2f}" height="10" fill="{escape(entry["color"])}"/>'
        )
        x += width
    body.append("</g>")

    summary = []
    for index, (name, entry) in enumerate(ranked):
        left, y = 24 + 190 * (index % 2), 96 + 32 * (index // 2)
        share = 100 * entry["size"] / total
        percent = "<0.1%" if share < 0.1 else f"{share:.1f}%"
        body += [
            f'<circle cx="{left + 5}" cy="{y - 4}" r="5" fill="{escape(entry["color"])}"/>',
            text(left + 18, y, name, "label"),
            text(left + 172, y, percent, "muted", "end"),
        ]
        summary.append(f"{name} {percent}")
    return card(title, ", ".join(summary), "\n".join(body))


def streak_card(data, today):
    current, longest = streaks(data["days"], today)
    total = sum(data["days"].values())
    active = [day for day, count in data["days"].items() if count > 0]
    since = f"Since {min(active).year}" if active else "No contributions yet"

    def unit(length):
        return "day" if length == 1 else "days"

    blocks = [
        (74, number(total), "Contributions", since, ""),
        (205, number(current[0]), "Current streak", *split_range(current, "No active streak")),
        (336, number(longest[0]), "Longest streak", *split_range(longest, "None yet")),
    ]
    body = [
        f'<circle cx="205" cy="88" r="28" fill="none" stroke="{THEME["title"]}" stroke-width="4"/>',
        f'<path d="M139.5 62V164M270.5 62V164" stroke="{THEME["border"]}"/>',
    ]
    for x, value, label, line1, line2 in blocks:
        body += [
            text(x, 96, value, "value", "middle"),
            text(x, 138, label, "label", "middle"),
            text(x, 156, line1, "muted", "middle"),
        ]
        if line2:
            body.append(text(x, 171, line2, "muted", "middle"))
    description = (
        f"{number(total)} contributions; "
        f"current streak {current[0]} {unit(current[0])}; "
        f"longest streak {longest[0]} {unit(longest[0])}"
    )
    return card("Contribution Streak", description, "\n".join(body))


def split_range(streak, empty):
    """Return a streak's dates, on two lines if they are too long for one."""
    if not streak[0]:
        return empty, ""
    label = date_range(streak[1], streak[2])
    if len(label) <= 20:
        return label, ""
    first, last = label.split(" – ")
    return f"{first} –", last


# -------------------------------------------------------------------- main ---


def main():
    token = os.environ.get("GITHUB_TOKEN")
    if not token:
        sys.exit("Set GITHUB_TOKEN first.")
    today = datetime.now(ZoneInfo(TIMEZONE)).date()
    data = fetch(token, today)

    cards = {
        "stats.svg": stats_card(data),
        "languages.svg": languages_card(data),
        "streak.svg": streak_card(data, today),
    }
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    for name, svg in cards.items():
        (OUTPUT_DIR / name).write_text(svg, encoding="utf-8")
        print(f"Wrote {OUTPUT_DIR / name}")


if __name__ == "__main__":
    main()
