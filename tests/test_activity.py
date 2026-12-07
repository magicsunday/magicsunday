"""Tests for the activity chart renderer, run without network access."""
from __future__ import annotations

import http.server
import importlib.util
import io
import json
import os
import re
import signal
import sys
import tempfile
import threading
import unittest
import xml.dom.minidom
from contextlib import redirect_stderr
from datetime import date, timedelta
from pathlib import Path
from unittest import mock

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "activity.py"
specification = importlib.util.spec_from_file_location("activity", SCRIPT)
activity = importlib.util.module_from_spec(specification)
sys.modules["activity"] = activity
specification.loader.exec_module(activity)

FIRST_SUNDAY = date(2025, 12, 7)


def graph_markup(counts: dict[date, int], total: int | None = None, days: int = 365, tooltip: str | None = None,
                 tooltips: bool = True) -> str:
    """Build the markup of a contribution graph with one cell and one tooltip per day.

    A tooltip text replaces the wording of every tooltip, and tooltips=False leaves the elements out.
    """
    cells, tips = [], []
    for offset in range(days):
        day = FIRST_SUNDAY + timedelta(days=offset)
        cell_id = f"contribution-day-component-{offset % 7}-{offset // 7}"
        count = counts.get(day, 0)
        cells.append(f'<td data-ix="{offset}" data-date="{day.isoformat()}" id="{cell_id}" data-level="0"></td>')
        text = tooltip or ("No contributions" if not count else f"{count} contribution{'s' if count != 1 else ''}")
        if tooltips:
            tips.append(f'<tool-tip for="{cell_id}" popover="manual">{text} on {day.strftime("%B")} {day.day}th.</tool-tip>')

    header = "" if total is None else f"<h2>\n    {total:,}\n    contributions\n    in the last year\n</h2>"

    return header + "<table>" + "".join(cells) + "</table>" + "".join(tips)


def calendar(counts: dict[date, int] | None = None) -> "activity.Calendar":
    counts = counts or {}
    days = [(FIRST_SUNDAY + timedelta(days=offset), counts.get(FIRST_SUNDAY + timedelta(days=offset), 0)) for offset in range(365)]

    return activity.Calendar(sum(count for _, count in days), days)


def sample() -> "activity.Activity":
    counts = {FIRST_SUNDAY + timedelta(days=offset): 1 + offset % 40 for offset in range(0, 365, 2)}
    repositories = [activity.Repository(f"repo-{index}", 100 * (index + 1)) for index in range(10)]
    repositories.append(activity.Repository("webtrees-fan-chart", 50))

    return activity.Activity(calendar(counts), {"PHP": 900, "JavaScript": 80, "Shell": 10, "Make": 10}, repositories)


class ParseContributionGraphTest(unittest.TestCase):
    def test_header_total_and_daily_counts_are_read(self) -> None:
        busy, single = FIRST_SUNDAY + timedelta(days=3), FIRST_SUNDAY + timedelta(days=10)
        parsed = activity.parse_contribution_graph(graph_markup({busy: 482, single: 1}, total=14957))

        self.assertEqual(14957, parsed.total)
        self.assertEqual(365, len(parsed.days))
        counts = dict(parsed.days)
        self.assertEqual(482, counts[busy])
        self.assertEqual(1, counts[single])
        self.assertEqual(0, counts[FIRST_SUNDAY])

    def test_days_come_back_in_date_order(self) -> None:
        markup = graph_markup({}, total=0)
        cells = re.findall(r"<td [^>]*></td>", markup)
        tips = markup[markup.index("<tool-tip"):]
        shuffled = "".join(reversed(cells))
        parsed = activity.parse_contribution_graph(f"<h2>0 contributions in the last year</h2><table>{shuffled}</table>{tips}")

        self.assertEqual([day for day, _ in parsed.days], sorted(day for day, _ in parsed.days))

    def test_a_cell_with_its_attributes_in_another_order_still_counts(self) -> None:
        busy = FIRST_SUNDAY + timedelta(days=3)
        markup = graph_markup({busy: 482}, total=482)
        original = re.search(rf'<td data-ix="3" data-date="{busy.isoformat()}" id="([^"]+)" data-level="0">', markup)
        reordered = markup.replace(
            original.group(0), f'<td id="{original.group(1)}" data-level="0" data-date="{busy.isoformat()}" data-ix="3">'
        )

        parsed = activity.parse_contribution_graph(reordered)

        self.assertEqual(365, len(parsed.days))
        self.assertEqual(482, dict(parsed.days)[busy])

    def test_a_dated_cell_without_an_id_is_an_error_and_not_a_missing_day(self) -> None:
        day = FIRST_SUNDAY + timedelta(days=3)
        markup = graph_markup({}, total=0)
        without_id = re.sub(rf'(<td data-ix="3" data-date="{day.isoformat()}") id="[^"]+"', r"\1", markup)

        self.assertNotEqual(markup, without_id)
        with self.assertRaisesRegex(RuntimeError, "no readable date or id"):
            activity.parse_contribution_graph(without_id)

    def test_an_attribute_that_only_ends_in_id_is_not_taken_for_the_id(self) -> None:
        day = FIRST_SUNDAY + timedelta(days=3)
        markup = graph_markup({day: 5}, total=5)
        decoy = markup.replace(f'data-date="{day.isoformat()}" id=', f'data-date="{day.isoformat()}" data-id="decoy" id=')

        self.assertNotEqual(markup, decoy)
        self.assertEqual(5, dict(activity.parse_contribution_graph(decoy).days)[day])

    def test_a_cell_with_an_unreadable_date_is_an_error_and_not_a_missing_day(self) -> None:
        day = FIRST_SUNDAY + timedelta(days=3)
        markup = graph_markup({}, total=0)

        for unreadable in ("", "abc", "2025-1-1", "20251210", "2025-13-01", "2025-02-30"):
            broken = markup.replace(f'data-date="{day.isoformat()}"', f'data-date="{unreadable}"')

            with self.subTest(date=unreadable):
                self.assertNotEqual(markup, broken)
                with self.assertRaisesRegex(RuntimeError, "no readable date or id"):
                    activity.parse_contribution_graph(broken)

    def test_a_date_attribute_without_a_value_is_an_unreadable_date(self) -> None:
        day = FIRST_SUNDAY + timedelta(days=3)
        markup = graph_markup({}, total=0)
        bare = markup.replace(f'data-date="{day.isoformat()}"', "data-date")

        self.assertNotEqual(markup, bare)
        with self.assertRaisesRegex(RuntimeError, "no readable date or id"):
            activity.parse_contribution_graph(bare)

    def test_two_cells_with_the_same_id_are_an_error_and_not_a_missing_day(self) -> None:
        markup = graph_markup({}, total=0)
        duplicated = markup.replace('id="contribution-day-component-4-0"', 'id="contribution-day-component-3-0"', 1)

        self.assertNotEqual(markup, duplicated)
        with self.assertRaisesRegex(RuntimeError, "share an id"):
            activity.parse_contribution_graph(duplicated)

    def test_a_tooltip_with_a_child_element_is_read_to_its_own_end(self) -> None:
        busy = FIRST_SUNDAY + timedelta(days=3)
        markup = graph_markup({busy: 482}, total=482)
        wrapped = markup.replace('popover="manual">482 contributions', 'popover="manual"><span>482</span> contributions')

        self.assertNotEqual(markup, wrapped)
        self.assertEqual(482, dict(activity.parse_contribution_graph(wrapped).days)[busy])

    def test_a_tooltip_without_a_target_is_ignored(self) -> None:
        busy = FIRST_SUNDAY + timedelta(days=3)
        markup = graph_markup({busy: 482}, total=482) + "<tool-tip>Stray note.</tool-tip>"

        self.assertEqual(482, dict(activity.parse_contribution_graph(markup).days)[busy])

    def test_a_tooltip_inside_a_tooltip_is_an_error_and_not_a_borrowed_count(self) -> None:
        busy = FIRST_SUNDAY + timedelta(days=3)
        markup = graph_markup({busy: 482}, total=482)
        nested = markup.replace('popover="manual">482 contributions', 'popover="manual"><tool-tip>482 contributions')

        self.assertNotEqual(markup, nested)
        with self.assertRaisesRegex(RuntimeError, "nested"):
            activity.parse_contribution_graph(nested)

    def test_a_tooltip_that_is_never_closed_is_an_error_and_not_a_quiet_day(self) -> None:
        busy = FIRST_SUNDAY + timedelta(days=3)
        markup = graph_markup({busy: 482}, total=482)
        unclosed = markup.replace("</tool-tip>", "", 1)

        self.assertNotEqual(markup, unclosed)
        with self.assertRaises(RuntimeError):
            activity.parse_contribution_graph(unclosed)

    def test_two_cells_with_the_same_date_are_an_error_and_not_a_missing_day(self) -> None:
        markup = graph_markup({}, total=0)
        day, before = FIRST_SUNDAY + timedelta(days=4), FIRST_SUNDAY + timedelta(days=3)
        duplicated = markup.replace(f'data-date="{day.isoformat()}"', f'data-date="{before.isoformat()}"')

        self.assertNotEqual(markup, duplicated)
        with self.assertRaisesRegex(RuntimeError, "share a date"):
            activity.parse_contribution_graph(duplicated)

    def test_a_second_tooltip_for_a_day_is_an_error_and_not_a_new_count(self) -> None:
        markup = graph_markup({}, total=0)
        second = markup + '<tool-tip for="contribution-day-component-3-0">99 contributions.</tool-tip>'

        with self.assertRaisesRegex(RuntimeError, "second tooltip"):
            activity.parse_contribution_graph(second)

    def test_a_tooltip_with_a_target_inside_a_tooltip_is_an_error(self) -> None:
        markup = graph_markup({}, total=0)
        nested = markup.replace('popover="manual">', 'popover="manual"><tool-tip for="other">', 1)

        self.assertNotEqual(markup, nested)
        with self.assertRaisesRegex(RuntimeError, "nested"):
            activity.parse_contribution_graph(nested)

    def test_broken_markup_does_not_stall_the_parser(self) -> None:
        repeats = 60000
        shapes = {
            "tag openers": "<a " * repeats,
            "tooltip openers": "<tool-tip " * repeats,
            "unterminated tag with many dates": "<a " + 'data-date="1" ' * repeats,
            "unterminated tooltip with many targets": "<tool-tip " + 'for="x" ' * repeats,
            "hyphenated tag name": "<" + "a-" * repeats,
            "digits and commas": "1," * repeats,
        }

        # The timer interrupts a scan that stalls, so a slow parser fails within the limit and does not run on for minutes.
        def interrupt(signal_number: int, frame: object) -> None:
            raise AssertionError("the parser did not finish within the limit")

        self.addCleanup(signal.signal, signal.SIGALRM, signal.signal(signal.SIGALRM, interrupt))

        for name, markup in shapes.items():
            with self.subTest(shape=name):
                signal.setitimer(signal.ITIMER_REAL, 5)
                try:
                    with self.assertRaises(RuntimeError):
                        activity.parse_contribution_graph(markup)
                finally:
                    signal.setitimer(signal.ITIMER_REAL, 0)

    def test_missing_header_is_an_error_and_not_a_zero(self) -> None:
        with self.assertRaises(RuntimeError):
            activity.parse_contribution_graph(graph_markup({}, total=None))

    def test_tooltips_in_an_unknown_wording_are_an_error_and_not_a_quiet_year(self) -> None:
        with self.assertRaises(RuntimeError):
            activity.parse_contribution_graph(graph_markup({FIRST_SUNDAY: 5}, total=1234, tooltip="Beiträge"))

    def test_a_day_without_a_tooltip_is_an_error(self) -> None:
        with self.assertRaises(RuntimeError):
            activity.parse_contribution_graph(graph_markup({FIRST_SUNDAY: 5}, total=1234, tooltips=False))

    def test_too_few_days_is_an_error(self) -> None:
        with self.assertRaises(RuntimeError):
            activity.parse_contribution_graph(graph_markup({}, total=5, days=20))


class RepositoryTest(unittest.TestCase):
    def test_a_name_with_the_webtrees_prefix_is_a_module_and_every_other_name_is_a_library(self) -> None:
        self.assertEqual("webtrees", activity.Repository("webtrees-fan-chart", 1).kind)
        self.assertEqual("library", activity.Repository("gedcom-parser", 1).kind)

    def test_only_a_leading_prefix_makes_a_module(self) -> None:
        self.assertEqual("library", activity.Repository("my-webtrees-tool", 1).kind)


class SelectRepositoriesTest(unittest.TestCase):
    def test_only_owned_public_active_projects_remain_sorted(self) -> None:
        repositories = [
            {"name": "zeta"},
            {"name": "alpha"},
            {"name": "forked", "fork": True},
            {"name": "old", "archived": True},
            {"name": "secret", "private": True},
            {"name": ".github"},
            {"name": "magicsunday.github.io"},
        ]

        self.assertEqual(["alpha", "zeta"], activity.select_repositories(repositories))


class ApiListTest(unittest.TestCase):
    FULL_PAGE = json.dumps([{}] * 100).encode()

    def list_with(self, *bodies: bytes, allow_empty_body: bool = True) -> list:
        with mock.patch.object(activity, "http_get", mock.MagicMock(side_effect=bodies)):
            return activity.api_list("/items", None, allow_empty_body)

    def test_an_empty_first_body_is_an_empty_list_only_where_it_is_allowed(self) -> None:
        self.assertEqual([], self.list_with(b""))
        with self.assertRaisesRegex(ValueError, "empty body"):
            self.list_with(b"", allow_empty_body=False)

    def test_an_empty_body_after_a_full_page_is_an_error_and_not_the_end(self) -> None:
        with self.assertRaisesRegex(ValueError, "empty body"):
            self.list_with(self.FULL_PAGE, b"")

    def test_a_response_that_is_no_list_is_an_error_on_any_page(self) -> None:
        for bodies, message in (
            ((b"null",), "null"),
            ((b"{}",), "not a list"),
            ((self.FULL_PAGE, b'""'), "not a list"),
            ((self.FULL_PAGE, b'{"message": "no"}'), "not a list"),
        ):
            with self.subTest(body=bodies[-1], page=len(bodies)):
                with self.assertRaisesRegex(ValueError, message):
                    self.list_with(*bodies)


class LanguageSharesTest(unittest.TestCase):
    def test_small_languages_are_folded_into_other_and_order_is_descending(self) -> None:
        shares = activity.language_shares({"Small": 5, "PHP": 910, "JavaScript": 80, "Tiny": 5})

        self.assertEqual(["PHP", "JavaScript", "Other"], [name for name, _ in shares])
        self.assertAlmostEqual(1.0, sum(share for _, share in shares))
        self.assertAlmostEqual(0.01, shares[-1][1])

    def test_no_other_bucket_when_every_language_is_large_enough(self) -> None:
        self.assertEqual(["PHP", "JavaScript"], [name for name, _ in activity.language_shares({"PHP": 60, "JavaScript": 40})])

    def test_no_languages_gives_no_shares(self) -> None:
        self.assertEqual([], activity.language_shares({}))


class RedirectTest(unittest.TestCase):
    def serve(self, handler: type[http.server.BaseHTTPRequestHandler]) -> str:
        server = http.server.HTTPServer(("127.0.0.1", 0), handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)

        return f"http://127.0.0.1:{server.server_port}/"

    def test_the_token_does_not_follow_a_redirect(self) -> None:
        received: list[str | None] = []

        class Quiet(http.server.BaseHTTPRequestHandler):
            def log_message(self, format: str, *arguments: object) -> None:
                return

        class Target(Quiet):
            def do_GET(self) -> None:
                received.append(self.headers.get("Authorization"))
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b"there")

        target = self.serve(Target)

        class Source(Quiet):
            def do_GET(self) -> None:
                received.append(self.headers.get("Authorization"))
                self.send_response(302)
                self.send_header("Location", target)
                self.end_headers()

        with mock.patch.dict(os.environ, {"no_proxy": "*"}):
            body = activity.http_get(self.serve(Source), {"Authorization": "Bearer secret"})

        self.assertEqual(b"there", body)
        self.assertEqual(["Bearer secret", None], received)


class LevelTest(unittest.TestCase):
    def eight_active_days(self) -> list[tuple[date, int]]:
        return [(FIRST_SUNDAY + timedelta(days=index), count) for index, count in enumerate([0, 0, 1, 2, 3, 4, 5, 6, 7, 8])]

    def test_the_limits_are_the_quartiles_of_the_active_days(self) -> None:
        self.assertEqual([3, 5, 7], activity.level_thresholds(self.eight_active_days()))

    def test_a_count_moves_up_a_level_only_when_it_exceeds_a_limit(self) -> None:
        thresholds = activity.level_thresholds(self.eight_active_days())
        expected = {0: 0, 1: 1, 2: 1, 3: 1, 4: 2, 5: 2, 6: 3, 7: 3, 8: 4}

        self.assertEqual(expected, {count: activity.level(count, thresholds) for count in expected})

    def test_a_year_without_contributions_still_has_thresholds(self) -> None:
        self.assertEqual([1, 2, 3], activity.level_thresholds(calendar().days))


class MixTest(unittest.TestCase):
    def test_share_zero_and_one_return_the_ends(self) -> None:
        self.assertEqual("#102030", activity.mix("#102030", "#ffffff", 0))
        self.assertEqual("#ffffff", activity.mix("#102030", "#ffffff", 1))

    def test_half_blend_is_the_midpoint(self) -> None:
        self.assertEqual("#808080", activity.mix("#000000", "#ffffff", 0.5))


class RenderTest(unittest.TestCase):
    def test_every_chart_in_every_theme_is_well_formed_xml(self) -> None:
        for chart_name, render in activity.CHARTS.items():
            for theme_name, theme in activity.THEMES.items():
                with self.subTest(chart=chart_name, theme=theme_name):
                    root = xml.dom.minidom.parseString(render(sample(), theme)).documentElement
                    self.assertEqual("svg", root.tagName)

    def test_heatmap_draws_every_day_and_names_the_total(self) -> None:
        data = sample()
        output = activity.render_heatmap(data, activity.THEMES["light"])

        legend_squares = 5
        self.assertEqual(365 + legend_squares, output.count("<rect x="))
        self.assertIn(f">{data.calendar.total:,}</text>", output)

    def test_monthly_chart_shows_at_most_twelve_months(self) -> None:
        output = activity.render_monthly(sample(), activity.THEMES["dark"])

        self.assertEqual(12, output.count("contributions in"))

    def test_repository_chart_is_limited_and_sorted_by_commits(self) -> None:
        output = activity.render_repositories(sample(), activity.THEMES["light"])

        self.assertEqual(activity.REPOSITORIES_SHOWN, output.count(" commits</title>"))
        self.assertLess(output.index("repo-9"), output.index("repo-8"))
        self.assertNotIn("webtrees-fan-chart", output)

    def test_names_are_escaped(self) -> None:
        data = activity.Activity(calendar(), {}, [activity.Repository("a&b<c>", 5)])
        output = activity.render_repositories(data, activity.THEMES["light"])

        self.assertIn("a&amp;b&lt;c&gt;", output)
        xml.dom.minidom.parseString(output)

    def test_month_labels_keep_apart_and_clear_of_the_right_edge(self) -> None:
        output = activity.render_heatmap(sample(), activity.THEMES["light"])
        positions = [int(position) for position in re.findall(r'<text x="(\d+)" y="\d+" font-size="11">[A-Z][a-z]{2}</text>', output)
                     if position != "0"]
        labels = re.findall(r'font-size="11">([A-Z][a-z]{2})</text>', output)
        month_positions = [position for position, label in zip(positions, labels) if label not in ("Mon", "Wed", "Fri")]
        step = 15
        columns = 53

        self.assertGreater(len(month_positions), 8)
        self.assertTrue(all(second - first >= 3 * step for first, second in zip(month_positions, month_positions[1:])))
        self.assertLessEqual(month_positions[-1], 30 + (columns - 3) * step)

    def test_month_label_that_follows_the_first_one_too_closely_is_left_out(self) -> None:
        # The calendar starts on the last Sunday of November, so December begins one column later.
        start = date(2025, 11, 30)
        days = [(start + timedelta(days=offset), 0) for offset in range(365)]
        data = activity.Activity(activity.Calendar(0, days), {}, [])
        output = activity.render_heatmap(data, activity.THEMES["light"])
        names = "Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec"
        labels = re.findall(rf'font-size="11">({names})</text>', output)

        self.assertEqual("Nov", labels[0])
        self.assertEqual("Jan", labels[1])
        self.assertNotIn("Dec", labels)

    def test_a_day_with_one_contribution_is_named_in_the_singular(self) -> None:
        one, two = FIRST_SUNDAY, FIRST_SUNDAY + timedelta(days=1)
        data = activity.Activity(calendar({one: 1, two: 2}), {}, [])
        output = activity.render_heatmap(data, activity.THEMES["light"])

        self.assertIn(">1 contribution on ", output)
        self.assertIn(">2 contributions on ", output)

    def test_monthly_chart_keeps_the_most_recent_months(self) -> None:
        output = activity.render_monthly(sample(), activity.THEMES["dark"])

        self.assertIn("contributions in December 2026", output)
        self.assertNotIn("contributions in December 2025", output)

    def test_each_repository_gets_the_gradient_of_its_own_kind(self) -> None:
        data = activity.Activity(calendar(), {}, [activity.Repository("webtrees-a", 5), activity.Repository("library-b", 4)])
        output = activity.render_repositories(data, activity.THEMES["light"])
        groups = {name: next(group for group in output.split("<g>") if f"<title>{name}:" in group) for name in ("webtrees-a", "library-b")}

        self.assertIn("url(#repository-webtrees)", groups["webtrees-a"])
        self.assertNotIn("url(#repository-library)", groups["webtrees-a"])
        self.assertIn("url(#repository-library)", groups["library-b"])
        self.assertNotIn("url(#repository-webtrees)", groups["library-b"])

    def test_language_names_are_escaped(self) -> None:
        data = activity.Activity(calendar(), {"A&B<c>": 1000}, [])
        output = activity.render_languages(data, activity.THEMES["light"])

        self.assertIn("A&amp;B&lt;c&gt;", output)
        self.assertNotIn("A&B<c>", output)
        xml.dom.minidom.parseString(output)

    def test_a_year_without_contributions_renders_every_chart(self) -> None:
        quiet = activity.Activity(calendar(), {"PHP": 100}, [activity.Repository("idle", 0)])

        for chart_name, render in activity.CHARTS.items():
            with self.subTest(chart=chart_name):
                xml.dom.minidom.parseString(render(quiet, activity.THEMES["dark"]))

    def test_a_tiny_language_share_still_shows_a_visible_liquid_level(self) -> None:
        output = activity.render_languages(activity.Activity(calendar(), {"PHP": 990, "Small": 10}, []), activity.THEMES["light"])

        self.assertIn("Small", output)
        # The tube base is at 232 and the minimum fill is five units, although one percent is far less.
        self.assertRegex(output, r'fill="url\(#language-1\)" d="M[\d.]+ 227\.0 L')

    def test_language_chart_without_languages_still_renders(self) -> None:
        xml.dom.minidom.parseString(activity.render_languages(activity.Activity(calendar(), {}, []), activity.THEMES["light"]))


class HttpGetTest(unittest.TestCase):
    def test_request_carries_a_user_agent_and_the_given_headers(self) -> None:
        captured = {}

        class Response:
            def __enter__(self):
                return self

            def __exit__(self, *arguments):
                return False

            def read(self) -> bytes:
                return b"body"

        def fake_urlopen(request, timeout):
            captured["headers"] = {key.lower(): value for key, value in request.header_items()}
            captured["timeout"] = timeout

            return Response()

        with mock.patch.object(activity.urllib.request, "urlopen", fake_urlopen):
            body = activity.http_get("https://example.org/x", {"Accept": "text/html"})

        self.assertEqual(b"body", body)
        self.assertEqual("text/html", captured["headers"]["accept"])
        self.assertIn("user-agent", captured["headers"])
        self.assertIsNotNone(captured["timeout"])


class CollectTest(unittest.TestCase):
    def fake_http(self, pages: dict[str, bytes]):
        requested: list[str] = []

        def get(url: str, headers: dict[str, str]) -> bytes:
            requested.append(url)
            for suffix, body in pages.items():
                if url.endswith(suffix) or suffix in url:
                    return body

            raise AssertionError(f"unexpected request {url}")

        return get, requested

    def test_collect_sums_languages_and_commits_and_follows_pagination(self) -> None:
        many = [{"name": f"repo-{index:03d}"} for index in range(101)]
        pages = {
            "&page=1": json.dumps(many[:100]).encode(),
            "&page=2": json.dumps(many[100:]).encode(),
            "/languages": json.dumps({"PHP": 10}).encode(),
            "/contributors?anon=1&per_page=100&page=1": json.dumps([{"contributions": 3}, {"contributions": 4}]).encode(),
            "/contributions": graph_markup({}, total=7).encode(),
        }
        # The per_page=100 part of every URL contains "page=1", so the page keys start with the ampersand and the
        # most specific keys are tried first.
        ordered = dict(sorted(pages.items(), key=lambda item: -len(item[0])))
        get, requested = self.fake_http(ordered)

        with mock.patch.object(activity, "http_get", get):
            data = activity.collect("someone", None)

        self.assertEqual(1010, data.languages["PHP"])
        self.assertEqual(101, len(data.repositories))
        self.assertEqual({7}, {repository.commits for repository in data.repositories})
        self.assertEqual(7, data.calendar.total)
        self.assertTrue(any(url.endswith("type=owner&per_page=100&page=2") for url in requested))

    def test_empty_repository_has_no_contributors_and_no_commits(self) -> None:
        pages = {
            "/users/someone/repos": json.dumps([{"name": "empty"}]).encode(),
            "/languages": b"",
            "/contributors": b"",
            "/contributions": graph_markup({}, total=0).encode(),
        }
        get, _ = self.fake_http(pages)

        with mock.patch.object(activity, "http_get", get):
            data = activity.collect("someone", None)

        self.assertEqual({}, data.languages)
        self.assertEqual([activity.Repository("empty", 0)], data.repositories)

    def test_token_is_sent_to_every_api_call_and_to_no_other_host(self) -> None:
        seen: dict[str, dict[str, str]] = {}

        def get(url: str, headers: dict[str, str]) -> bytes:
            seen[url] = headers
            if "/users/someone/repos" in url:
                return json.dumps([{"name": "one"}]).encode()
            if url.startswith(activity.WEB):
                return graph_markup({}, total=0).encode()

            return b"{}" if url.endswith("/languages") else b"[]"

        with mock.patch.object(activity, "http_get", get):
            activity.collect("someone", "secret")

        api_urls = [url for url in seen if url.startswith(activity.API)]
        web_urls = [url for url in seen if url.startswith(activity.WEB)]
        self.assertEqual(
            ["/users/someone/repos", "/repos/someone/one/languages", "/repos/someone/one/contributors"],
            [url.removeprefix(activity.API).split("?")[0] for url in api_urls],
        )
        self.assertEqual({"Bearer secret"}, {seen[url].get("Authorization") for url in api_urls})
        self.assertEqual({None}, {seen[url].get("Authorization") for url in web_urls})

    def test_authors_without_an_account_are_part_of_the_commit_count(self) -> None:
        requested: list[str] = []

        def get(url: str, headers: dict[str, str]) -> bytes:
            requested.append(url)
            if "/users/someone/repos" in url:
                return json.dumps([{"name": "one"}]).encode()
            if url.startswith(activity.WEB):
                return graph_markup({}, total=0).encode()

            return b"{}" if url.endswith("/languages") else b"[]"

        with mock.patch.object(activity, "http_get", get):
            activity.collect("someone", None)

        self.assertTrue([url for url in requested if "/contributors?anon=1&" in url])

    def test_an_empty_repository_listing_is_an_error_and_not_an_account_without_repositories(self) -> None:
        with mock.patch.object(activity, "http_get", mock.MagicMock(return_value=b"")):
            with self.assertRaisesRegex(ValueError, "empty body"):
                activity.collect("someone", None)


class WriteChartsTest(unittest.TestCase):
    def test_one_file_per_chart_and_theme_is_written(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            written = activity.write_charts(sample(), Path(directory) / "out")

            self.assertEqual(len(activity.CHARTS) * len(activity.THEMES), len(written))
            self.assertIn("activity-heatmap-dark.svg", {path.name for path in written})
            self.assertTrue(all(path.read_text().startswith("<svg") for path in written))


class MainTest(unittest.TestCase):
    def test_a_failed_collection_exits_with_one_and_writes_nothing(self) -> None:
        with tempfile.TemporaryDirectory() as directory, mock.patch.object(activity, "collect", side_effect=RuntimeError("markup changed")):
            stderr = io.StringIO()
            with mock.patch.object(sys, "argv", ["activity.py", "--out", directory]), redirect_stderr(stderr):
                code = activity.main()

            self.assertEqual(1, code)
            self.assertIn("markup changed", stderr.getvalue())
            self.assertEqual([], list(Path(directory).iterdir()))


if __name__ == "__main__":
    unittest.main()
