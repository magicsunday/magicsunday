#!/usr/bin/env python3
"""Render the activity charts of the profile README as SVG files, one light and one dark variant each."""
from __future__ import annotations

import argparse
import html
import json
import os
import re
import sys
import urllib.request
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, Callable

API = "https://api.github.com"
WEB = "https://github.com"
OWNER = "magicsunday"

# Repositories that carry no project of their own and would only skew the language and commit charts.
EXCLUDED_REPOSITORIES = {".github", "coderabbit", "coding-standard", "magicsunday", "magicsunday.github.io"}
WEBTREES_PREFIX = "webtrees-"

# A contribution graph shorter than this means the markup changed, not that the year was quiet.
MIN_GRAPH_DAYS = 300
MIN_LANGUAGE_SHARE = 0.01
MONTHS_SHOWN = 12
REPOSITORIES_SHOWN = 8

THEMES = {
    "light": {
        "bg": "#ffffff", "text": "#1f2328", "muted": "#59636e", "line": "#d1d9e0",
        "accent": "#6d4fd8", "empty": "#ebedf0", "teal": "#0d9488",
    },
    "dark": {
        "bg": "#0d1117", "text": "#f0f6fc", "muted": "#9198a1", "line": "#30363d",
        "accent": "#a78bfa", "empty": "#1b222c", "teal": "#2dd4bf",
    },
}
FONT = "-apple-system, BlinkMacSystemFont, 'Segoe UI', Helvetica, Arial, sans-serif"
LANGUAGE_COLORS = {
    "PHP": "#4f5d95", "JavaScript": "#f1e05a", "TypeScript": "#3178c6", "Twig": "#c1d026", "Shell": "#89e051",
    "HTML": "#e34c26", "CSS": "#563d7c", "Python": "#3572a5", "Makefile": "#427819", "Dockerfile": "#384d54",
}
FALLBACK_COLORS = ["#8b5cf6", "#06b6d4", "#f97316", "#ec4899", "#64748b"]
OTHER_COLOR = "#94a3b8"


@dataclass(frozen=True)
class Calendar:
    """The contribution graph of the profile: the total in its header and the count of every day."""

    total: int
    days: list[tuple[date, int]]


@dataclass(frozen=True)
class Repository:
    """A public repository of the account with the commit count the chart draws."""

    name: str
    commits: int

    @property
    def kind(self) -> str:
        return "webtrees" if self.name.startswith(WEBTREES_PREFIX) else "library"


@dataclass(frozen=True)
class Activity:
    """Everything the charts are drawn from."""

    calendar: Calendar
    languages: dict[str, int]
    repositories: list[Repository]


# ---- data ------------------------------------------------------------------


def http_get(url: str, headers: dict[str, str]) -> bytes:
    """Return the body of a GET request."""
    request = urllib.request.Request(url, headers={"User-Agent": "profile-activity"})
    for name, value in headers.items():
        # A redirect can lead to another host, which must not receive the token.
        if name == "Authorization":
            request.add_unredirected_header(name, value)
        else:
            request.add_header(name, value)

    with urllib.request.urlopen(request, timeout=30) as response:
        return response.read()


def api_get(path: str, token: str | None) -> Any:
    """Return the decoded JSON of an API path, or None for an empty body such as an empty repository, never for a null."""
    headers = {"Accept": "application/vnd.github+json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"

    body = http_get(f"{API}{path}", headers)

    if not body:
        return None

    value = json.loads(body)
    if value is None:
        raise ValueError(f"The API answered {path} with null.")

    return value


def api_list(path: str, token: str | None, allow_empty_body: bool = True) -> list[dict[str, Any]]:
    """Return every item of a paginated list endpoint, where an empty first body counts as an empty list only if allowed."""
    separator = "&" if "?" in path else "?"
    items: list[dict[str, Any]] = []
    page = 1

    while True:
        batch = api_get(f"{path}{separator}per_page=100&page={page}", token)
        if batch is None:
            if page > 1 or not allow_empty_body:
                raise ValueError(f"The API answered {path} with an empty body.")
            batch = []

        if not isinstance(batch, list):
            raise ValueError(f"The API answered {path} with something that is not a list.")

        items.extend(batch)

        if len(batch) < 100:
            return items

        page += 1


class GraphMarkup(HTMLParser):
    """Collect the day cells and the tooltips of the public contribution graph markup."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.cells: dict[str, str] = {}
        self.tips: dict[str, str] = {}
        self.dates: set[str] = set()
        self.target: str | None = None
        self.text: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attributes: dict[str, str] = {}
        for name, value in attrs:
            attributes.setdefault(name, value or "")

        if "data-date" in attributes:
            day, cell_id = attributes["data-date"], attributes.get("id", "")

            try:
                readable = date.fromisoformat(day).isoformat() == day
            except ValueError:
                readable = False

            # A cell that carries a date but no readable date or id would leave a hole in the year.
            if not readable or not cell_id:
                raise RuntimeError("The contribution graph markup has changed, a day cell has no readable date or id.")

            if cell_id in self.cells:
                raise RuntimeError("The contribution graph markup has changed, two day cells share an id.")

            if day in self.dates:
                raise RuntimeError("The contribution graph markup has changed, two day cells share a date.")

            self.cells[cell_id] = day
            self.dates.add(day)

        if tag == "tool-tip":
            # Without a target of its own, an inner tooltip would hand its text and end tag to the open one.
            if self.target is not None:
                raise RuntimeError("The contribution graph tooltips have changed, a tooltip is nested in another one.")

            if attributes.get("for") in self.tips:
                raise RuntimeError("The contribution graph tooltips have changed, a day has a second tooltip.")

            if attributes.get("for"):
                self.target, self.text = attributes["for"], []

    def handle_data(self, data: str) -> None:
        if self.target is not None:
            self.text.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag == "tool-tip" and self.target is not None:
            self.tips[self.target] = "".join(self.text)
            self.target = None


def parse_contribution_graph(markup: str) -> Calendar:
    """Read the header total and the daily counts out of the public contribution graph markup."""
    graph = GraphMarkup()
    graph.feed(markup)
    graph.close()
    cells, tips = graph.cells, graph.tips
    # A match starts only at the head of a number, so a long run of digits and commas cannot stall the search.
    header = re.search(r"(?<![\d,])([\d,]+)\s+contributions\s+in the last year", markup)

    if header is None or len(cells) < MIN_GRAPH_DAYS:
        raise RuntimeError("The contribution graph markup has changed, no total or too few days found.")

    days = []
    for cell_id, day in cells.items():
        tip = tips.get(cell_id, "")
        count = re.match(r"(\d+) contribution", tip)

        # A tooltip in an unknown shape would count as a quiet day and draw an empty year under the real total.
        if count is None and not tip.startswith("No contributions"):
            raise RuntimeError("The contribution graph tooltips have changed, a day has no readable count.")

        days.append((date.fromisoformat(day), int(count.group(1)) if count else 0))

    return Calendar(int(header.group(1).replace(",", "")), sorted(days))


def fetch_calendar(owner: str) -> Calendar:
    """Return the contribution graph every visitor of the profile sees."""
    return parse_contribution_graph(http_get(f"{WEB}/users/{owner}/contributions", {}).decode())


def select_repositories(repositories: list[dict[str, Any]]) -> list[str]:
    """Return the names of the repositories the charts count: public, owned, not archived, with a project of their own."""
    return sorted(
        repository["name"]
        for repository in repositories
        if not repository.get("fork")
        and not repository.get("archived")
        and not repository.get("private")
        and repository["name"] not in EXCLUDED_REPOSITORIES
    )


def collect(owner: str, token: str | None) -> Activity:
    """Fetch the contribution graph, the languages and the commit counts of the account."""
    names = select_repositories(api_list(f"/users/{owner}/repos?type=owner", token, allow_empty_body=False))
    languages: dict[str, int] = defaultdict(int)
    repositories = []

    for name in names:
        for language, size in (api_get(f"/repos/{owner}/{name}/languages", token) or {}).items():
            languages[language] += size

        contributors = api_list(f"/repos/{owner}/{name}/contributors?anon=1", token)
        repositories.append(Repository(name, sum(contributor["contributions"] for contributor in contributors)))

    return Activity(fetch_calendar(owner), dict(languages), repositories)


# ---- drawing helpers -------------------------------------------------------


def mix(first: str, second: str, share: float) -> str:
    """Blend two #rrggbb colours, the share is the weight of the second one."""
    one = [int(first[index:index + 2], 16) for index in (1, 3, 5)]
    two = [int(second[index:index + 2], 16) for index in (1, 3, 5)]

    return "#" + "".join(f"{round(a * (1 - share) + b * share):02x}" for a, b in zip(one, two))


def number(value: int) -> str:
    return f"{value:,}"


def escape(text: object) -> str:
    return html.escape(str(text))


def document(width: float, height: float, body: str, title: str, theme: dict[str, str]) -> str:
    """Wrap chart elements in a standalone SVG document."""
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width:g} {height:g}" width="{width:g}" height="{height:g}" '
        f'role="img" aria-label="{escape(title)}" font-family="{escape(FONT)}" font-size="12" fill="{theme["muted"]}">{body}</svg>\n'
    )


def heading(text: str, theme: dict[str, str]) -> str:
    return f'<text x="0" y="15" font-size="15" font-weight="600" fill="{theme["text"]}">{escape(text)}</text>'


def tube_gradient(gradient_id: str, color: str) -> str:
    """Horizontal shading of a cylinder body: dark edge, bright highlight, base colour, dark edge."""
    return (
        f'<linearGradient id="{gradient_id}" x1="0" x2="1" y1="0" y2="0">'
        f'<stop offset="0" stop-color="{mix(color, "#000000", 0.42)}"/>'
        f'<stop offset=".3" stop-color="{mix(color, "#ffffff", 0.34)}"/>'
        f'<stop offset=".58" stop-color="{color}"/>'
        f'<stop offset="1" stop-color="{mix(color, "#000000", 0.48)}"/></linearGradient>'
    )


def shadow(cx: float, cy: float, rx: float, ry: float, theme: dict[str, str]) -> str:
    return f'<ellipse cx="{cx:.1f}" cy="{cy:.1f}" rx="{rx:.1f}" ry="{ry:.1f}" fill="{theme["text"]}" opacity=".12"/>'


def level_thresholds(days: list[tuple[date, int]]) -> list[int]:
    """Return the quartile limits of the days with contributions, so one record day does not wash out the rest."""
    counts = sorted(count for _, count in days if count)

    return [counts[int(len(counts) * share)] for share in (0.25, 0.5, 0.75)] if counts else [1, 2, 3]


def level(count: int, thresholds: list[int]) -> int:
    return 0 if not count else 1 + sum(count > limit for limit in thresholds)


# ---- charts ----------------------------------------------------------------


def render_heatmap(activity: Activity, theme: dict[str, str]) -> str:
    """The contribution calendar with the yearly total as its headline."""
    cell, gap, left, head = 12, 3, 30, 62
    step = cell + gap
    days = activity.calendar.days
    origin = days[0][0] - timedelta(days=(days[0][0].weekday() + 1) % 7)
    columns = (days[-1][0] - origin).days // 7 + 1
    width = left + columns * step
    thresholds = level_thresholds(days)
    colors = [theme["empty"]] + [mix(theme["bg"], theme["accent"], share) for share in (0.30, 0.55, 0.78, 1.0)]
    top = head + 18

    shapes, labels, previous_month, last_label = [], [], None, -9
    for column in range(columns):
        sunday = origin + timedelta(days=column * 7)
        if sunday.month != previous_month:
            if column - last_label >= 3 and column <= columns - 3:
                labels.append(f'<text x="{left + column * step}" y="{head + 10}" font-size="11">{sunday.strftime("%b")}</text>')
                last_label = column
            previous_month = sunday.month

    for day, count in days:
        row = (day.weekday() + 1) % 7
        column = (day - origin).days // 7
        tip = f"{number(count)} contribution{'s' if count != 1 else ''} on {day.strftime('%-d %b %Y')}"
        shapes.append(
            f'<rect x="{left + column * step}" y="{top + row * step}" width="{cell}" height="{cell}" rx="3" '
            f'fill="{colors[level(count, thresholds)]}"><title>{escape(tip)}</title></rect>'
        )

    for row, name in ((1, "Mon"), (3, "Wed"), (5, "Fri")):
        labels.append(f'<text x="0" y="{top + row * step + cell - 2}" font-size="11">{name}</text>')

    bottom = top + 7 * step
    legend_x = width - 5 * step - 38
    legend = "".join(
        f'<rect x="{legend_x + index * step}" y="{bottom + 6}" width="{cell}" height="{cell}" rx="3" fill="{colors[index]}"/>'
        for index in range(5)
    )
    headline = (
        f'<text x="0" y="30" font-size="30" font-weight="700" fill="{theme["accent"]}">{number(activity.calendar.total)}</text>'
        f'<text x="0" y="52" font-size="14">contributions in the last year, as of {days[-1][0].strftime("%-d %B %Y")}</text>'
    )
    body = (
        f"{headline}{''.join(labels)}{''.join(shapes)}"
        f'<text x="{legend_x - 8}" y="{bottom + 16}" text-anchor="end" font-size="11">Less</text>{legend}'
        f'<text x="{legend_x + 5 * step + 4}" y="{bottom + 16}" font-size="11">More</text>'
    )

    return document(width, bottom + 28, body, f"Contribution calendar, {number(activity.calendar.total)} contributions in the last year", theme)


def render_monthly(activity: Activity, theme: dict[str, str]) -> str:
    """Contributions per month as cylinders on a floor slab."""
    totals: dict[str, int] = defaultdict(int)
    for day, count in activity.calendar.days:
        totals[day.strftime("%Y-%m")] += count

    months = sorted(totals)[-MONTHS_SHOWN:]
    peak = max(totals[month] for month in months) or 1
    bar_width, pitch, chart_height, top = 40, 66, 170, 56
    width = len(months) * pitch + 8
    base = top + chart_height
    color = theme["accent"]
    rx, ry = bar_width / 2, bar_width * 0.17

    parts = [
        f"<defs>{tube_gradient('month-tube', color)}"
        f'<linearGradient id="month-slab" x1="0" x2="0" y1="0" y2="1">'
        f'<stop offset="0" stop-color="{mix(theme["bg"], color, 0.12)}"/>'
        f'<stop offset="1" stop-color="{mix(theme["bg"], color, 0.28)}"/></linearGradient></defs>',
        heading("Contributions per month", theme),
        f'<rect x="2" y="{base + 8}" width="{width - 4}" height="24" rx="12" fill="url(#month-slab)" stroke="{theme["line"]}"/>',
    ]
    for index, month in enumerate(months):
        value = totals[month]
        cx = 4 + pitch / 2 + index * pitch
        height = max(10, value / peak * chart_height)
        y = base - height
        label = datetime.strptime(month, "%Y-%m")
        parts.append(
            f"<g><title>{number(value)} contributions in {label.strftime('%B %Y')}</title>"
            f"{shadow(cx + 4, base + 3, rx + 5, ry + 2, theme)}"
            f'<path fill="url(#month-tube)" d="M{cx - rx} {y:.1f} L{cx - rx} {base} A{rx} {ry} 0 0 0 {cx + rx} {base} L{cx + rx} {y:.1f} Z"/>'
            f'<ellipse cx="{cx}" cy="{y:.1f}" rx="{rx}" ry="{ry}" fill="{mix(color, "#ffffff", 0.48)}"/></g>'
            f'<text x="{cx}" y="{y - ry - 8:.1f}" text-anchor="middle" font-weight="600" fill="{theme["text"]}">{number(value)}</text>'
            f'<text x="{cx}" y="{base + 24}" text-anchor="middle" fill="{theme["text"]}">{label.strftime("%b")}</text>'
        )

    return document(width, base + 40, "".join(parts), "Contributions per month", theme)


def language_shares(languages: dict[str, int]) -> list[tuple[str, float]]:
    """Return the languages above the minimum share, largest first, with the rest folded into Other."""
    total = sum(languages.values())
    if not total:
        return []

    shown = [(name, size) for name, size in sorted(languages.items(), key=lambda item: -item[1]) if size / total >= MIN_LANGUAGE_SHARE]
    rest = total - sum(size for _, size in shown)
    if rest > 0:
        shown.append(("Other", rest))

    return [(name, size / total) for name, size in shown]


def render_languages(activity: Activity, theme: dict[str, str]) -> str:
    """Languages as test tubes filled to their share of the code."""
    shares = language_shares(activity.languages)
    tube_width, tube_height, pitch, top = 34, 170, 56, 62
    rx, ry = tube_width / 2, tube_width * 0.17
    base = top + tube_height
    width = max(len(shares), 1) * pitch + 8

    gradients, parts = [], [heading("Languages", theme)]
    for index, (name, share) in enumerate(shares):
        color = OTHER_COLOR if name == "Other" else LANGUAGE_COLORS.get(name, FALLBACK_COLORS[index % len(FALLBACK_COLORS)])
        gradients.append(tube_gradient(f"language-{index}", color))
        cx = 4 + pitch / 2 + index * pitch
        liquid = base - max(5.0, share * tube_height)
        glass = f'fill="{theme["text"]}" fill-opacity=".05" stroke="{theme["line"]}" stroke-width="1.3"'
        parts.append(
            f"<g><title>{escape(name)}, {share * 100:.1f}% of the code</title>"
            f"{shadow(cx + 4, base + 3, rx + 6, ry + 2, theme)}"
            f'<path d="M{cx - rx} {top} L{cx - rx} {base} A{rx} {ry} 0 0 0 {cx + rx} {base} L{cx + rx} {top} Z" {glass}/>'
            f'<path fill="url(#language-{index})" d="M{cx - rx} {liquid:.1f} L{cx - rx} {base} A{rx} {ry} 0 0 0 {cx + rx} {base} L{cx + rx} {liquid:.1f} Z"/>'
            f'<ellipse cx="{cx}" cy="{liquid:.1f}" rx="{rx}" ry="{ry}" fill="{mix(color, "#ffffff", 0.5)}"/>'
            f'<ellipse cx="{cx}" cy="{top}" rx="{rx}" ry="{ry}" {glass}/></g>'
            f'<text x="{cx}" y="{top - ry - 8}" text-anchor="middle" font-size="11" font-weight="600" fill="{theme["text"]}">{share * 100:.1f}%</text>'
            f'<text x="{cx}" y="{base + 24}" text-anchor="middle" font-size="10.5" fill="{theme["text"]}">{escape(name)}</text>'
        )

    return document(width, base + 34, f"<defs>{''.join(gradients)}</defs>" + "".join(parts), "Languages by share of code", theme)


def render_repositories(activity: Activity, theme: dict[str, str]) -> str:
    """Commits per repository as horizontal cylinders, webtrees modules apart from the other projects."""
    shown = sorted(activity.repositories, key=lambda repository: -repository.commits)[:REPOSITORIES_SHOWN]
    most = max((repository.commits for repository in shown), default=0) or 1
    x0, longest, pitch, body, top = 168, 170, 30, 18, 34
    cap = body / 2
    colors = {"webtrees": theme["accent"], "library": theme["teal"]}
    gradients = "".join(
        f'<linearGradient id="repository-{kind}" x1="0" x2="0" y1="0" y2="1">'
        f'<stop offset="0" stop-color="{mix(color, "#ffffff", 0.38)}"/><stop offset=".45" stop-color="{color}"/>'
        f'<stop offset="1" stop-color="{mix(color, "#000000", 0.45)}"/></linearGradient>'
        for kind, color in colors.items()
    )

    parts = [f"<defs>{gradients}</defs>", heading("Commits per repository", theme)]
    for index, repository in enumerate(shown):
        y = top + index * pitch
        length = max(12, repository.commits / most * longest)
        fill = f"url(#repository-{repository.kind})"
        parts.append(
            f"<g><title>{escape(repository.name)}: {number(repository.commits)} commits</title>"
            f'<text x="0" y="{y + body - 4}" font-size="11.5" fill="{theme["text"]}">{escape(repository.name)}</text>'
            f"{shadow(x0 + length / 2 + 3, y + body + 3, length / 2 + 5, 3.5, theme)}"
            f'<ellipse cx="{x0}" cy="{y + cap}" rx="5" ry="{cap}" fill="{fill}"/>'
            f'<rect x="{x0}" y="{y}" width="{length:.1f}" height="{body}" fill="{fill}"/>'
            f'<ellipse cx="{x0 + length:.1f}" cy="{y + cap}" rx="5" ry="{cap}" fill="{mix(colors[repository.kind], "#ffffff", 0.45)}"/></g>'
            f'<text x="{x0 + length + 14:.1f}" y="{y + body - 4}" font-size="11.5" font-weight="600" fill="{theme["text"]}">{number(repository.commits)}</text>'
        )

    return document(400, top + max(len(shown), 1) * pitch + 6, "".join(parts), "Commits per repository", theme)


CHARTS: dict[str, Callable[[Activity, dict[str, str]], str]] = {
    "heatmap": render_heatmap,
    "monthly": render_monthly,
    "languages": render_languages,
    "repositories": render_repositories,
}


def write_charts(activity: Activity, out: Path) -> list[Path]:
    """Write every chart in every theme and return the written paths."""
    out.mkdir(parents=True, exist_ok=True)
    written = []

    for theme_name, theme in THEMES.items():
        for chart_name, render in CHARTS.items():
            path = out / f"activity-{chart_name}-{theme_name}.svg"
            path.write_text(render(activity, theme), encoding="utf-8")
            written.append(path)

    return written


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=Path("assets"), help="Directory the SVG files are written to.")
    parser.add_argument("--owner", default=OWNER)
    arguments = parser.parse_args()

    try:
        activity = collect(arguments.owner, os.environ.get("GITHUB_TOKEN"))
    except (OSError, RuntimeError, ValueError) as error:
        print(f"Could not collect the activity: {error}", file=sys.stderr)

        return 1

    for path in write_charts(activity, arguments.out):
        print(f"Wrote {path}")

    return 0


if __name__ == "__main__":
    sys.exit(main())
