"""Generate the README's activity and streak SVG cards from GitHub's GraphQL API.

Fetches contribution history and profile stats in a single consistent snapshot so
both cards always agree with each other and with the GitHub profile. Writes
updated SVGs only after XML validation succeeds.
"""
from datetime import date, datetime, timedelta, timezone
import html
import json
import math
import os
from pathlib import Path
import sys
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET

USER = "mjn2max"
API_URL = "https://api.github.com/graphql"
MAX_BYTES = 2 * 1024 * 1024
OUT = Path(__file__).resolve().parents[2] / "icons" / "cards"

THEMES = {
    "light": {
        "bg": "#ffffff",
        "border": "#d0d7de",
        "accent": "#0969da",
        "text": "#24292f",
        "muted": "#57606a",
        "chart": "#2da44e",
        "chart_fill": "#40c463",
    },
    "dark": {
        "bg": "#0d1117",
        "border": "#30363d",
        "accent": "#58a6ff",
        "text": "#e6edf3",
        "muted": "#8b949e",
        "chart": "#39d353",
        "chart_fill": "#39d353",
    },
}

PROFILE_QUERY = """
query($login: String!) {
  user(login: $login) {
    login
    name
    location
    createdAt
    repositories(privacy: PUBLIC, ownerAffiliations: [OWNER]) {
      totalCount
    }
    contributionsCollection {
      contributionYears
    }
  }
}
"""


def graphql(query, variables, token, attempts=3, wait=5):
    payload = json.dumps({"query": query, "variables": variables}).encode("utf-8")
    headers = {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
        "User-Agent": "mjn2max-activity-cards",
    }
    last_error = None
    for attempt in range(attempts):
        if attempt:
            time.sleep(wait)
        request = urllib.request.Request(API_URL, data=payload, headers=headers, method="POST")
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                if not response.geturl().startswith("https://api.github.com/"):
                    raise ValueError("unexpected redirect from GitHub API")
                raw = response.read(MAX_BYTES + 1)
            if len(raw) > MAX_BYTES:
                raise ValueError("GitHub API response exceeds maximum allowed size")
            data = json.loads(raw.decode("utf-8"))
        except Exception as error:
            last_error = error
            continue
        if data.get("errors"):
            last_error = RuntimeError(str(data["errors"]))
            continue
        if not isinstance(data.get("data"), dict):
            last_error = RuntimeError("missing data in GitHub GraphQL response")
            continue
        return data["data"]
    raise RuntimeError(f"GitHub GraphQL request failed: {last_error}")


def fetch_github_stats(login, token):
    profile = graphql(PROFILE_QUERY, {"login": login}, token)["user"]
    if not profile:
        raise RuntimeError(f"GitHub user not found: {login}")

    years = sorted({int(y) for y in profile["contributionsCollection"]["contributionYears"]})
    if not years:
        years = [datetime.now(timezone.utc).year]

    year_blocks = "\n".join(
        f'  y{year}: contributionsCollection(from: "{year}-01-01T00:00:00Z", to: "{year}-12-31T23:59:59Z") {{\n'
        f"    contributionCalendar {{\n"
        f"      totalContributions\n"
        f"      weeks {{ contributionDays {{ date contributionCount }} }}\n"
        f"    }}\n"
        f"  }}"
        for year in years
    )
    years_query = f"query($login: String!) {{\n  user(login: $login) {{\n{year_blocks}\n  }}\n}}"
    years_data = graphql(years_query, {"login": login}, token)["user"]

    days = {}
    yearly_totals = {}
    for year in years:
        cal = years_data[f"y{year}"]["contributionCalendar"]
        yearly_totals[year] = cal["totalContributions"]
        prefix = f"{year}-"
        for week in cal["weeks"]:
            for day in week["contributionDays"]:
                if day["date"].startswith(prefix):
                    days[day["date"]] = day["contributionCount"]

    return {
        "login": profile["login"],
        "name": profile.get("name") or "",
        "location": profile.get("location") or "",
        "created_at": datetime.fromisoformat(profile["createdAt"].replace("Z", "+00:00")).date(),
        "public_repos": profile["repositories"]["totalCount"],
        "days": days,
        "total_contributions": sum(yearly_totals.values()),
    }


def compute_streaks(days, today):
    """Return (current_len, current_start, current_end, longest_len, longest_start, longest_end)."""
    if not days:
        return (0, None, None, 0, None, None)

    parsed = {date.fromisoformat(k): v for k, v in days.items()}
    start_day = min(parsed)
    end_day = max(today, max(parsed))

    longest_len = 0
    longest_start = None
    longest_end = None

    run_len = 0
    run_start = None
    cursor = start_day
    while cursor <= end_day:
        if cursor <= today and parsed.get(cursor, 0) > 0:
            if run_len == 0:
                run_start = cursor
            run_len += 1
            if run_len >= longest_len:
                longest_len = run_len
                longest_start = run_start
                longest_end = cursor
        else:
            run_len = 0
            run_start = None
        cursor += timedelta(days=1)

    if parsed.get(today, 0) > 0:
        curr_end = today
    elif parsed.get(today - timedelta(days=1), 0) > 0:
        curr_end = today - timedelta(days=1)
    else:
        return (0, None, None, longest_len, longest_start, longest_end)

    curr_start = curr_end
    while parsed.get(curr_start - timedelta(days=1), 0) > 0:
        curr_start -= timedelta(days=1)
    curr_len = (curr_end - curr_start).days + 1
    return (curr_len, curr_start, curr_end, longest_len, longest_start, longest_end)


def compute_monthly_series(days, today, months=13):
    """Return list of (year, month, total) for the trailing `months` calendar months."""
    year, month = today.year, today.month
    keys = []
    for _ in range(months):
        keys.append((year, month))
        month -= 1
        if month == 0:
            month = 12
            year -= 1
    keys.reverse()

    totals = {k: 0 for k in keys}
    for date_str, count in days.items():
        y = int(date_str[0:4])
        m = int(date_str[5:7])
        if (y, m) in totals:
            totals[(y, m)] += count
    return [(y, m, totals[(y, m)]) for y, m in keys]


def fmt_date(d, include_year=True):
    month = d.strftime("%b")
    return f"{month} {d.day}, {d.year}" if include_year else f"{month} {d.day}"


def fmt_range(start, end, today):
    if not start or not end:
        return "No active streak"
    include_year = start.year != today.year or end.year != today.year
    if start == end:
        return fmt_date(start, include_year=include_year)
    return f"{fmt_date(start, include_year=include_year)} - {fmt_date(end, include_year=include_year)}"


def years_since(created_at, today):
    years = today.year - created_at.year
    if (today.month, today.day) < (created_at.month, created_at.day):
        years -= 1
    return max(0, years)


def nice_y_max(max_val):
    if max_val <= 10:
        return 10, 2
    step = 10 ** int(math.floor(math.log10(max_val)))
    for mult in (1, 2, 5, 10):
        candidate = step * mult
        if max_val / candidate <= 6:
            tick_step = candidate
            break
    else:
        tick_step = step * 10
    y_max = int(math.ceil(max_val / tick_step) * tick_step)
    return max(y_max, tick_step), tick_step


def smooth_area_path(points, baseline_y):
    """Build a smooth monotone-ish cubic Bezier SVG path for the area chart."""
    if not points:
        return ""
    parts = [f"M{points[0][0]:.2f},{points[0][1]:.2f}"]
    for i in range(len(points) - 1):
        x0, y0 = points[i]
        x1, y1 = points[i + 1]
        cx = (x0 + x1) / 2
        parts.append(f"C{cx:.2f},{y0:.2f},{cx:.2f},{y1:.2f},{x1:.2f},{y1:.2f}")
    parts.append(f"L{points[-1][0]:.2f},{baseline_y:.2f}")
    parts.append(f"L{points[0][0]:.2f},{baseline_y:.2f}Z")
    return "".join(parts)


def render_activity_svg(stats, today, theme_name):
    c = THEMES[theme_name]
    title = f"{stats['login']} ({stats['name']})" if stats["name"] else stats["login"]
    years = years_since(stats["created_at"], today)
    year_word = "year" if years == 1 else "years"
    repo_word = "Public Repo" if stats["public_repos"] == 1 else "Public Repos"

    rows = [
        (
            "M8 0C3.58 0 0 3.58 0 8c0 3.54 2.29 6.53 5.47 7.59.4.07.55-.17.55-.38 0-.19-.01-.82-.01-1.49-2.01.37-2.53-.49-2.69-.94-.09-.23-.48-.94-.82-1.13-.28-.15-.68-.52-.01-.53.63-.01 1.08.58 1.23.82.72 1.21 1.87.87 2.33.66.07-.52.28-.87.51-1.07-1.78-.2-3.64-.89-3.64-3.95 0-.87.31-1.59.82-2.15-.08-.2-.36-1.02.08-2.12 0 0 .67-.21 2.2.82.64-.18 1.32-.27 2-.27.68 0 1.36.09 2 .27 1.53-1.04 2.2-.82 2.2-.82.44 1.1.16 1.92.08 2.12.51.56.82 1.27.82 2.15 0 3.07-1.87 3.75-3.65 3.95.29.25.54.73.54 1.48 0 1.07-.01 1.93-.01 2.2 0 .21.15.46.55.38A8.013 8.013 0 0016 8c0-4.42-3.58-8-8-8z",
            f"{stats['total_contributions']:,} Contributions on GitHub",
        ),
        (
            "M2 2.5A2.5 2.5 0 014.5 0h8.75a.75.75 0 01.75.75v12.5a.75.75 0 01-.75.75h-2.5a.75.75 0 110-1.5h1.75v-2h-8a1 1 0 00-.714 1.7.75.75 0 01-1.072 1.05A2.495 2.495 0 012 11.5v-9zm10.5-1V9h-8c-.356 0-.694.074-1 .208V2.5a1 1 0 011-1h8zM5 12.25v3.25a.25.25 0 00.4.2l1.45-1.087a.25.25 0 01.3 0L8.6 15.7a.25.25 0 00.4-.2v-3.25a.25.25 0 00-.25-.25h-3.5a.25.25 0 00-.25.25z",
            f"{stats['public_repos']} {repo_word}",
        ),
        (
            "M1.5 8a6.5 6.5 0 1113 0 6.5 6.5 0 01-13 0zM8 0a8 8 0 100 16A8 8 0 008 0zm.5 4.75a.75.75 0 00-1.5 0v3.5a.75.75 0 00.471.696l2.5 1a.75.75 0 00.557-1.392L8.5 7.742V4.75z",
            f"Joined GitHub {years} {year_word} ago",
        ),
    ]
    if stats["location"]:
        rows.append((
            "M11.536 3.464a5 5 0 010 7.072L8 14.07l-3.536-3.535a5 5 0 117.072-7.072v.001zm1.06 8.132a6.5 6.5 0 10-9.192 0l3.535 3.536a1.5 1.5 0 002.122 0l3.535-3.536zM8 9a2 2 0 100-4 2 2 0 000 4z",
            stats["location"],
        ))

    row_markup = []
    for idx, (icon_path, label) in enumerate(rows):
        y = idx * 28
        row_markup.append(
            f'<g transform="translate(0,{y})" fill="{c["muted"]}"><path fill-rule="evenodd" d="{icon_path}"/></g>'
            f'<text x="22" y="{y + 13}" fill="{c["text"]}" font-size="13.5">{html.escape(label)}</text>'
        )

    series = compute_monthly_series(stats["days"], today, months=13)
    chart_w = 370.0
    chart_h = 110.0
    max_val = max((v for _, _, v in series), default=0)
    y_max, y_step = nice_y_max(max_val)

    points = []
    for i, (_, _, val) in enumerate(series):
        x = (chart_w * i) / (len(series) - 1)
        y = chart_h - (val / y_max) * chart_h
        points.append((x, y))

    area_d = smooth_area_path(points, chart_h)

    x_ticks = []
    for i in range(0, len(series), 2):
        y_num, m_num, _ = series[i]
        x = (chart_w * i) / (len(series) - 1)
        label = f"{y_num % 100:02d}/{m_num:02d}"
        x_ticks.append(
            f'<g transform="translate({x:.2f},0)">'
            f'<line stroke="{c["muted"]}" y2="5"/>'
            f'<text fill="{c["muted"]}" y="17" text-anchor="middle" font-size="10">{label}</text>'
            f"</g>"
        )

    y_ticks = []
    tick_val = 0
    while tick_val <= y_max:
        y = chart_h - (tick_val / y_max) * chart_h
        y_ticks.append(
            f'<g transform="translate(0,{y:.2f})">'
            f'<line stroke="{c["muted"]}" x2="5"/>'
            f'<text fill="{c["muted"]}" x="8" dy="0.32em" font-size="10">{tick_val}</text>'
            f"</g>"
        )
        tick_val += y_step

    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="700" height="200" viewBox="0 0 700 200">'
        f'<style>*{{font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Ubuntu,"Helvetica Neue",sans-serif}}</style>'
        f'<rect x="0.5" y="0.5" width="699" height="199" rx="5" fill="{c["bg"]}" stroke="{c["border"]}"/>'
        f'<text x="30" y="40" fill="{c["accent"]}" font-size="21" font-weight="600">{html.escape(title)}</text>'
        f'<g transform="translate(30,68)">{"".join(row_markup)}</g>'
        f'<g transform="translate(275,52)">'
        f'<text x="{chart_w:.0f}" y="-14" fill="{c["muted"]}" font-size="10.5" text-anchor="end">contributions in the last year</text>'
        f'<path d="{area_d}" fill="{c["chart_fill"]}" fill-opacity="0.85" stroke="{c["chart"]}" stroke-width="1.5"/>'
        f'<g transform="translate(0,{chart_h:.0f})">'
        f'<line x1="0" y1="0" x2="{chart_w:.0f}" y2="0" stroke="{c["muted"]}"/>'
        f'{"".join(x_ticks)}</g>'
        f'<g transform="translate({chart_w:.0f},0)">'
        f'<line x1="0" y1="0" x2="0" y2="{chart_h:.0f}" stroke="{c["muted"]}"/>'
        f'{"".join(y_ticks)}</g>'
        f"</g></svg>"
    )


def render_streak_svg(stats, today, theme_name):
    c = THEMES[theme_name]
    curr_len, curr_start, curr_end, longest_len, longest_start, longest_end = compute_streaks(
        stats["days"], today
    )
    year_prefix = f"{today.year}-"
    this_year_total = sum(v for k, v in stats["days"].items() if k.startswith(year_prefix))
    total_range = f"{fmt_date(stats['created_at'])} - Present"
    curr_range = fmt_range(curr_start, curr_end, today)
    longest_range = fmt_range(longest_start, longest_end, today)
    this_year_range = f"Jan 1, {today.year} - Present"

    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 680 195" width="680" height="195">'
        f'<style>*{{font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Ubuntu,"Helvetica Neue",sans-serif}}</style>'
        f'<defs><mask id="ring-mask"><rect width="680" height="195" fill="#fff"/>'
        f'<ellipse cx="255" cy="32" rx="13" ry="18" fill="#000"/></mask></defs>'
        f'<rect x="0.5" y="0.5" width="679" height="194" rx="4.5" fill="{c["bg"]}" stroke="{c["border"]}"/>'
        f'<line x1="170" y1="28" x2="170" y2="170" stroke="{c["border"]}" stroke-width="1"/>'
        f'<line x1="340" y1="28" x2="340" y2="170" stroke="{c["border"]}" stroke-width="1"/>'
        f'<line x1="510" y1="28" x2="510" y2="170" stroke="{c["border"]}" stroke-width="1"/>'
        f'<g text-anchor="middle">'
        f'<text x="85" y="80" fill="{c["text"]}" font-size="28" font-weight="700">{stats["total_contributions"]:,}</text>'
        f'<text x="85" y="116" fill="{c["text"]}" font-size="14">Total Contributions</text>'
        f'<text x="85" y="146" fill="{c["muted"]}" font-size="12">{html.escape(total_range)}</text>'
        f'<circle cx="255" cy="71" r="40" fill="none" stroke="{c["accent"]}" stroke-width="5" mask="url(#ring-mask)"/>'
        f'<g transform="translate(255,19.5)"><path fill="{c["accent"]}" d="M 1.5 0.67 C 1.5 0.67 2.24 3.32 2.24 5.47 C 2.24 7.53 0.89 9.2 -1.17 9.2 C -3.23 9.2 -4.79 7.53 -4.79 5.47 L -4.76 5.11 C -6.78 7.51 -8 10.62 -8 13.99 C -8 18.41 -4.42 22 0 22 C 4.42 22 8 18.41 8 13.99 C 8 8.6 5.41 3.79 1.5 0.67 Z M -0.29 19 C -2.07 19 -3.51 17.6 -3.51 15.86 C -3.51 14.24 -2.46 13.1 -0.7 12.74 C 1.07 12.38 2.9 11.53 3.92 10.16 C 4.31 11.45 4.51 12.81 4.51 14.2 C 4.51 16.85 2.36 19 -0.29 19 Z"/></g>'
        f'<text x="255" y="80" fill="{c["text"]}" font-size="28" font-weight="700">{curr_len}</text>'
        f'<text x="255" y="140" fill="{c["accent"]}" font-size="14" font-weight="700">Current Streak</text>'
        f'<text x="255" y="166" fill="{c["muted"]}" font-size="12">{html.escape(curr_range)}</text>'
        f'<text x="425" y="80" fill="{c["text"]}" font-size="28" font-weight="700">{longest_len}</text>'
        f'<text x="425" y="116" fill="{c["text"]}" font-size="14">Longest Streak</text>'
        f'<text x="425" y="146" fill="{c["muted"]}" font-size="12">{html.escape(longest_range)}</text>'
        f'<text x="595" y="80" fill="{c["text"]}" font-size="28" font-weight="700">{this_year_total:,}</text>'
        f'<text x="595" y="116" fill="{c["text"]}" font-size="14">This Year</text>'
        f'<text x="595" y="146" fill="{c["muted"]}" font-size="12">{html.escape(this_year_range)}</text>'
        f"</g></svg>"
    )


def validate_svg(svg_text):
    root = ET.fromstring(svg_text.encode("utf-8"))
    if not root.tag.endswith("svg"):
        raise ValueError("generated document is not an SVG")
    return svg_text.encode("utf-8")


def main():
    token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
    if not token:
        sys.exit("GH_TOKEN or GITHUB_TOKEN environment variable is required")

    today = datetime.now(timezone.utc).date()
    stats = fetch_github_stats(USER, token)

    rendered = {
        "activity-light.svg": validate_svg(render_activity_svg(stats, today, "light")),
        "activity-dark.svg": validate_svg(render_activity_svg(stats, today, "dark")),
        "streak-light.svg": validate_svg(render_streak_svg(stats, today, "light")),
        "streak-dark.svg": validate_svg(render_streak_svg(stats, today, "dark")),
    }

    OUT.mkdir(parents=True, exist_ok=True)
    for name, body in rendered.items():
        (OUT / name).write_bytes(body)
        print(f"updated {name}")

    curr_len, _, _, longest_len, _, _ = compute_streaks(stats["days"], today)
    print(
        f"stats: {stats['total_contributions']:,} total contributions, "
        f"{stats['public_repos']} public repos, "
        f"current streak {curr_len}, longest streak {longest_len}"
    )


if __name__ == "__main__":
    main()
