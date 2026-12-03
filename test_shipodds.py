# Tests for Ship Odds for GitHub milestones (offline; a fake GitHub API).
# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Munim, Inc. Written by AI agents working for MV2 of Munim, Inc.
import io
import json
import os
import random
import sys
import tempfile
import unittest
import urllib.parse

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import shipodds as so  # noqa: E402

NOW = so.parse_time("2026-11-27T12:00:00Z")
TODAY = so.day_index(NOW)
DEEP_PAGE_422 = json.dumps({"message": "Pagination with the page parameter is not supported for large datasets, "
                                       "please use cursor based pagination (after/before)"}).encode()


class FakeGitHub:
    """Serves /repos/acme/app/{issues,milestones} with page/per_page slicing."""

    def __init__(self, closed, milestones, open_by_ms):
        self.closed = closed
        self.milestones = milestones
        self.open_by_ms = open_by_ms
        self.urls = []

    def __call__(self, url, headers):
        self.urls.append(url)
        parsed = urllib.parse.urlparse(url)
        q = dict(urllib.parse.parse_qsl(parsed.query))
        base = "/repos/acme/app"
        if not parsed.path.startswith(base):
            return 404, {}, b'{"message": "Not Found"}'
        rest = parsed.path[len(base):]
        if rest == "/milestones":
            data = self.milestones
        elif rest == "/issues" and "milestone" in q:
            data = self.open_by_ms.get(int(q["milestone"]), [])
        elif rest == "/issues" and q.get("state") == "closed":
            data = self.closed
        else:
            return 404, {}, b'{"message": "Not Found"}'
        page = int(q.get("page", 1))
        per = int(q.get("per_page", 30))
        return 200, {}, json.dumps(data[(page - 1) * per:page * per]).encode()


class CursorFake:
    """Like GitHub on a large list: Link headers carry an opaque `after` cursor,
    and page numbers past 2 are refused with HTTP 422 (as GitHub does deep into big lists)."""

    def __init__(self, items, no_links=False, foreign=False):
        self.items = items
        self.no_links = no_links
        self.foreign = foreign
        self.urls = []

    def __call__(self, url, headers):
        self.urls.append(url)
        parsed = urllib.parse.urlparse(url)
        q = dict(urllib.parse.parse_qsl(parsed.query))
        if parsed.path != "/repos/acme/app/issues":
            return 404, {}, b'{"message": "Not Found"}'
        per = int(q.get("per_page", 30))
        if "after" in q:
            start = int(q["after"][1:])
        else:
            page = int(q.get("page", 1))
            if page > 2:
                return 422, {}, DEEP_PAGE_422
            start = (page - 1) * per
        batch = self.items[start:start + per]
        hdrs = {}
        if not self.no_links:
            first = '<https://api.github.com/repos/acme/app/issues?page=1>; rel="first"'
            end = start + per
            if end < len(self.items):
                host = "https://evil.example" if self.foreign else "https://api.github.com"
                nxt = f"{host}/repos/acme/app/issues?per_page={per}&state=closed&after=c{end}"
                hdrs["Link"] = f'<{nxt}>; rel="next", {first}'
            else:
                hdrs["Link"] = first
        return 200, hdrs, json.dumps(batch).encode()


def iso_at(day, hour=15):
    return f"{so.day_to_iso(day)}T{hour:02d}:00:00Z"


def fake_repo():
    since = TODAY - 365
    closed = []
    n = 1
    # One completed issue per day for the whole past year: constant pace.
    for d in range(since, TODAY):
        closed.append({"number": n, "closed_at": iso_at(d), "state_reason": "completed"})
        n += 1
    # Not counted: issues closed as not planned or duplicate.
    for d in range(since, since + 15):
        closed.append({"number": n, "closed_at": iso_at(d), "state_reason": "not_planned"})
        n += 1
    closed.append({"number": n, "closed_at": iso_at(TODAY - 3), "state_reason": "duplicate"})
    n += 1
    # Closed before the year: filtered out by date.
    for d in range(since - 40, since - 30):
        closed.append({"number": n, "closed_at": iso_at(d), "state_reason": "completed"})
        n += 1
    # Pull requests: 20 merged, 5 closed unmerged.
    for i in range(25):
        merged = iso_at(TODAY - 10 - i) if i < 20 else None
        closed.append({"number": n, "closed_at": iso_at(TODAY - 10 - i),
                       "pull_request": {"merged_at": merged}})
        n += 1
    milestones = [
        {"number": 1, "title": "v1.0", "due_on": "2026-01-01T08:00:00Z", "state": "closed",
         "html_url": "https://github.com/acme/app/milestone/1"},
        {"number": 3, "title": "v2.0", "due_on": iso_at(TODAY + 9, 8), "state": "open",
         "html_url": "https://github.com/acme/app/milestone/3"},
    ]
    open_ms = {3: [{"number": 900 + i} for i in range(10)]
               + [{"number": 950, "pull_request": {"merged_at": None}},
                  {"number": 951, "pull_request": {"merged_at": None}}]}
    return FakeGitHub(closed, milestones, open_ms)


def client(fake):
    return so.GitHub(token="t", transport=fake, sleep=lambda s: None)


class TestCore(unittest.TestCase):
    def test_mulberry32_deterministic_and_in_range(self):
        a, b = so.mulberry32(42), so.mulberry32(42)
        xs = [a() for _ in range(10000)]
        self.assertEqual(xs[:50], [b() for _ in range(50)])
        self.assertTrue(all(0.0 <= x < 1.0 for x in xs))
        self.assertAlmostEqual(sum(xs) / len(xs), 0.5, delta=0.02)
        self.assertNotEqual(xs[:5], [so.mulberry32(43)() for _ in range(5)])

    def test_dates(self):
        d = so.day_index("2026-11-27")
        self.assertEqual(so.day_index("2026-11-27T23:59:59Z"), d)
        self.assertEqual(so.day_index("2026-11-27T10:00:00.000+0000"), d)
        self.assertEqual(so.day_to_iso(d), "2026-11-27")
        self.assertEqual(TODAY, d)
        with self.assertRaises(ValueError):
            so.day_index("not a date")
        self.assertEqual(so.parse_target_date("2026-12-15"), so.day_index("2026-12-15"))
        for bad in ("2026-02-30", "15/12/2026", ""):
            with self.assertRaises(so.UsageError):
                so.parse_target_date(bad)

    def test_parsers(self):
        self.assertEqual(so.parse_probability("70"), 0.7)
        self.assertEqual(so.parse_probability("0.7"), 0.7)
        self.assertEqual(so.parse_probability("85%"), 0.85)
        self.assertIsNone(so.parse_probability(""))
        with self.assertRaises(so.UsageError):
            so.parse_probability("abc")
        self.assertEqual(so.clamp_window("5"), 14)
        self.assertEqual(so.clamp_window("1000"), 365)
        self.assertEqual(so.clamp_window("x"), 90)
        self.assertEqual(so.parse_remaining(" 12 "), 12)
        with self.assertRaises(so.UsageError):
            so.parse_remaining("-1")
        self.assertEqual(so.pit_horizon_for(None, TODAY), 14)
        self.assertEqual(so.pit_horizon_for(TODAY + 1, TODAY), 7)
        self.assertEqual(so.pit_horizon_for(TODAY + 200, TODAY), 56)
        self.assertEqual(so.pit_horizon_for(TODAY + 20, TODAY), 21)

    def test_constant_pace_forecast_is_exact(self):
        done = [TODAY - i for i in range(1, 91)]
        r = so.forecast_completion(done, TODAY, 10, target_day=TODAY + 9)
        self.assertTrue(r["ok"])
        self.assertEqual(r["dates"], {"p50": "2026-12-06", "p85": "2026-12-06", "p95": "2026-12-06"})
        self.assertEqual(r["probability"], 1.0)
        self.assertIsNone(r["corrected"])
        self.assertEqual(r["throughputPerWeek"], 7.0)
        r2 = so.forecast_completion(done, TODAY, 10, target_day=TODAY + 8)
        self.assertEqual(r2["probability"], 0.0)

    def test_edge_cases(self):
        done = [TODAY - i for i in range(1, 91)]
        self.assertEqual(so.forecast_completion(done, TODAY, 0, target_day=TODAY + 3)["probability"], 1.0)
        self.assertFalse(so.forecast_completion([], TODAY, 5)["ok"])
        self.assertFalse(so.forecast_completion(done, TODAY, -1)["ok"])
        r = so.forecast_completion(done, TODAY, 5)
        self.assertTrue(r["ok"])
        self.assertIsNone(r["probability"])

    def test_big_backlog_is_bounded(self):
        done = [TODAY - 1]  # one item in 90 days
        r = so.forecast_completion(done, TODAY, 400, target_day=TODAY + 30)
        self.assertTrue(r["ok"])
        self.assertLess(r["runs"], 10000)
        self.assertGreaterEqual(r["runs"], 1000)
        self.assertEqual(r["probability"], 0.0)

    def test_recalibration(self):
        g = so.recalibrator([0.0] * 20)
        self.assertAlmostEqual(so.correct_probability(0.9, g), 0.3, places=9)
        g2 = so.recalibrator([i / 20 + 0.025 for i in range(20)])
        self.assertAlmostEqual(so.correct_probability(0.9, g2), 0.9, places=9)
        self.assertEqual(so.correct_probability(0.0, g), 0.0)
        self.assertIsNone(so.correct_probability(None, g))

    def test_slowing_team_is_caught_and_corrected(self):
        since = TODAY - 365
        done = []
        for d in range(since, TODAY):
            done.extend([d] * (3 if d < since + 260 else 1))
        pits = so.pit_history(done, TODAY, since, 90, 14)["pits"]
        self.assertGreaterEqual(len(pits), 30)
        summary = so.pit_summary(pits)
        self.assertLess(summary["mean"], 0.47)
        self.assertGreater(summary["slowTail"], 0.25)
        self.assertGreaterEqual(sum(1 for p in pits if p == 0.0), 2)
        r = so.forecast_completion(done, TODAY, 10, target_day=TODAY + 9, pits=pits, pit_horizon_days=14)
        self.assertEqual(r["probability"], 1.0)
        c = r["corrected"]
        self.assertIsNotNone(c)
        self.assertLess(c["probability"], 1.0)
        self.assertTrue(c["dates"]["p85"] is None or c["dates"]["p85"] >= r["dates"]["p85"])

    def test_hindcast_constant_and_random(self):
        since = TODAY - 365
        const = list(range(since, TODAY))
        h = so.hindcast(const, TODAY, since, 90, 14)
        self.assertTrue(h["ok"])
        for row in h["table"]:
            self.assertEqual(row["stated"], 1.0)
            self.assertEqual(row["hitRate"], 1.0)
            self.assertEqual(row["verdict"], "consistent")
        rnd = random.Random(5)
        done = []
        for d in range(since, TODAY):
            done.extend([d] * rnd.choice([0, 1, 1, 2, 3, 0, 4]))
        h2 = so.hindcast(done, TODAY, since, 90, 14)
        self.assertTrue(h2["ok"])
        self.assertEqual([r["level"] for r in h2["table"]], [0.5, 0.7, 0.85, 0.95])
        for row in h2["table"]:
            self.assertGreaterEqual(row["n"], 8)
            self.assertGreaterEqual(row["stated"], row["level"] - 1e-9)
            self.assertIn(row["verdict"], ("consistent", "overconfident", "underconfident"))
        self.assertIn("Replayed", h2["summary"])
        self.assertFalse(so.hindcast([], TODAY)["ok"])
        self.assertFalse(so.hindcast([TODAY - 5], TODAY, TODAY - 50, 90, 14)["ok"])

    def test_wilson(self):
        self.assertEqual(so.wilson(0, 0), (0.0, 1.0))
        lo, hi = so.wilson(5, 10)
        self.assertLess(lo, 0.5)
        self.assertGreater(hi, 0.5)


class TestGitHub(unittest.TestCase):
    def test_done_days_filter_and_pages(self):
        fake = fake_repo()
        days, truncated = so.fetch_done_days(client(fake), "acme/app", TODAY - 365)
        self.assertFalse(truncated)
        self.assertEqual(len(days), 365)
        self.assertEqual(min(days), TODAY - 365)
        self.assertGreaterEqual(len(fake.urls), 5)
        with_prs, _ = so.fetch_done_days(client(fake_repo()), "acme/app", TODAY - 365, include_prs=True)
        self.assertEqual(len(with_prs), 385)

    def test_truncation(self):
        days, truncated = so.fetch_done_days(client(fake_repo()), "acme/app", TODAY - 365, limit=200)
        self.assertTrue(truncated)
        self.assertLessEqual(len(days), 200)

    def test_milestone_lookup(self):
        gh = client(fake_repo())
        self.assertEqual(so.find_milestone(gh, "acme/app", "v2.0")["number"], 3)
        self.assertEqual(so.find_milestone(gh, "acme/app", "V2.0")["number"], 3)
        self.assertEqual(so.find_milestone(gh, "acme/app", "1")["title"], "v1.0")
        with self.assertRaises(so.UsageError) as ctx:
            so.find_milestone(gh, "acme/app", "v9")
        self.assertIn("v1.0", str(ctx.exception))

    def test_open_count_excludes_prs(self):
        gh = client(fake_repo())
        self.assertEqual(so.count_open(gh, "acme/app", 3)[0], 10)
        self.assertEqual(so.count_open(gh, "acme/app", 3, include_prs=True)[0], 12)

    def test_errors_and_retry(self):
        gh = client(fake_repo())
        with self.assertRaises(so.GitHubError):
            gh.get("/repos/nobody/none/issues")
        limited = so.GitHub(transport=lambda u, h: (403, {"X-RateLimit-Remaining": "0"}, b"{}"),
                            sleep=lambda s: None)
        with self.assertRaises(so.GitHubError) as ctx:
            limited.get("/repos/acme/app/issues")
        self.assertIn("rate limit", str(ctx.exception))
        calls = []

        def flaky(url, headers):
            calls.append(url)
            return (500, {}, b"{}") if len(calls) == 1 else (200, {}, b"[]")

        self.assertEqual(so.GitHub(transport=flaky, sleep=lambda s: None).get("/x"), [])
        self.assertEqual(len(calls), 2)
        seen = {}

        def capture(url, headers):
            seen.update(headers)
            return 200, {}, b"[]"

        so.GitHub(token="abc", transport=capture).get("/x")
        self.assertEqual(seen["Authorization"], "Bearer abc")
        self.assertTrue(seen["User-Agent"].startswith("ship-odds-action/"))


class TestCursorPagination(unittest.TestCase):
    """v0.1.1: GitHub refuses page numbers deep into large lists (seen on pallets/click, 2026-12-02)."""

    def test_next_link_parsing(self):
        api = "https://api.github.com"
        hdr = ('<https://api.github.com/repositories/1/issues?per_page=100&after=Y3Vyc29y>; rel="next", '
               '<https://api.github.com/repositories/1/issues?per_page=100>; rel="first"')
        self.assertEqual(so.next_link(hdr, api), "https://api.github.com/repositories/1/issues?per_page=100&after=Y3Vyc29y")
        self.assertIsNone(so.next_link('<https://api.github.com/x?page=1>; rel="first"', api))
        self.assertIsNone(so.next_link("", api))
        self.assertIsNone(so.next_link(None, api))
        self.assertIsNone(so.next_link('<https://evil.example/x?after=1>; rel="next"', api))

    def test_follows_cursor_links_past_the_page_limit(self):
        fake = CursorFake(fake_repo().closed)
        days, truncated = so.fetch_done_days(client(fake), "acme/app", TODAY - 365)
        self.assertFalse(truncated)
        self.assertEqual(len(days), 365)
        self.assertEqual(len(fake.urls), 5)
        self.assertTrue(all("after=" in u for u in fake.urls[1:]))
        self.assertFalse(any("page=3" in u for u in fake.urls))

    def test_deep_page_refusal_keeps_what_was_read(self):
        fake = CursorFake(fake_repo().closed, no_links=True)
        days, truncated = so.fetch_done_days(client(fake), "acme/app", TODAY - 365)
        self.assertTrue(truncated)
        self.assertEqual(len(days), 200)
        self.assertEqual(len(fake.urls), 3)

    def test_first_page_error_is_still_raised(self):
        gh = so.GitHub(transport=lambda u, h: (422, {}, DEEP_PAGE_422), sleep=lambda s: None)
        with self.assertRaises(so.GitHubError) as ctx:
            so.fetch_done_days(gh, "acme/app", TODAY - 365)
        self.assertEqual(ctx.exception.status, 422)

    def test_never_follows_a_link_to_another_host(self):
        fake = CursorFake(fake_repo().closed, foreign=True)
        days, truncated = so.fetch_done_days(client(fake), "acme/app", TODAY - 365)
        self.assertEqual(len(fake.urls), 1)
        self.assertFalse(any("evil.example" in u for u in fake.urls))
        self.assertEqual(len(days), 100)
        self.assertFalse(truncated)


class TestRun(unittest.TestCase):
    def test_milestone_forecast(self):
        code, rep = so.run({"repo": "acme/app", "milestone": "v2.0"}, client(fake_repo()), NOW)
        self.assertEqual(code, 0)
        f = rep["forecast"]
        self.assertEqual(f["remaining"], 10)
        self.assertEqual(f["targetDate"], so.day_to_iso(TODAY + 9))
        self.assertEqual(rep["targetSource"], "milestone due date")
        self.assertEqual(f["probability"], 1.0)
        self.assertEqual(f["dates"]["p85"], so.day_to_iso(TODAY + 9))
        self.assertIsNotNone(f["corrected"])
        self.assertTrue(rep["calibration"]["ok"])
        md = so.render_markdown(rep)
        self.assertIn("Ship Odds", md)
        self.assertIn("Promise dates", md)
        self.assertIn("made with AI agents", md)
        out = so.outputs_of(rep)
        self.assertEqual(out["probability"], "1.0")
        self.assertEqual(out["date-85"], so.day_to_iso(TODAY + 9))
        self.assertEqual(out["gate-passed"], "")

    def test_gate_and_overrides(self):
        cfg = {"repo": "acme/app", "milestone": "3", "target_date": so.day_to_iso(TODAY + 8), "fail_below": "0.99"}
        code, rep = so.run(cfg, client(fake_repo()), NOW)
        self.assertEqual(code, 1)
        self.assertEqual(rep["forecast"]["probability"], 0.0)
        self.assertFalse(rep["gate"]["passed"])
        self.assertIn("Gate failed", so.render_markdown(rep))
        code2, rep2 = so.run({"repo": "acme/app", "remaining": "5", "fail_below": "70"}, client(fake_repo()), NOW)
        self.assertEqual(code2, 0)
        self.assertIsNone(rep2["gate"])
        self.assertTrue(any("fail-below" in w for w in rep2["warnings"]))

    def test_past_due_and_bad_input(self):
        code, rep = so.run({"repo": "acme/app", "milestone": "v1.0"}, client(fake_repo()), NOW)
        self.assertEqual(code, 0)
        self.assertIsNone(rep["forecast"]["targetDate"])
        self.assertTrue(any("passed" in w for w in rep["warnings"]))
        so.render_markdown(rep)
        with self.assertRaises(so.UsageError):
            so.run({"repo": "acme/app"}, client(fake_repo()), NOW)
        with self.assertRaises(so.UsageError):
            so.run({"repo": "not a repo", "remaining": "3"}, client(fake_repo()), NOW)

    def test_empty_repo_renders(self):
        fake = FakeGitHub([], [], {})
        code, rep = so.run({"repo": "acme/app", "remaining": "4"}, client(fake), NOW)
        self.assertEqual(code, 0)
        self.assertFalse(rep["forecast"]["ok"])
        self.assertIn("No forecast", so.render_markdown(rep))
        self.assertEqual(so.outputs_of(rep)["ok"], "false")
        code0, rep0 = so.run({"repo": "acme/app", "remaining": "0"}, client(fake_repo()), NOW)
        self.assertIn("Nothing is left", so.render_markdown(rep0))

    def test_main_as_action(self):
        with tempfile.TemporaryDirectory() as tmp:
            out_path = os.path.join(tmp, "out.txt")
            sum_path = os.path.join(tmp, "summary.md")
            env = {"SO_REPOSITORY": "acme/app", "SO_MILESTONE": "v2.0", "SO_WINDOW_DAYS": "90",
                   "SO_INCLUDE_PRS": "false", "GITHUB_OUTPUT": out_path, "GITHUB_STEP_SUMMARY": sum_path}
            buf = io.StringIO()
            code = so.main(["--github-action"], env=env, now=NOW, gh=client(fake_repo()), out=buf)
            self.assertEqual(code, 0)
            with open(out_path, encoding="utf-8") as fh:
                outputs = fh.read()
            self.assertIn("probability=1.0\n", outputs)
            self.assertIn(f"date-85={so.day_to_iso(TODAY + 9)}\n", outputs)
            with open(sum_path, encoding="utf-8") as fh:
                self.assertIn("## Ship Odds", fh.read())
            buf2 = io.StringIO()
            code2 = so.main(["--github-action"], env={"SO_REPOSITORY": "bad"}, now=NOW,
                            gh=client(fake_repo()), out=buf2)
            self.assertEqual(code2, 2)
            self.assertIn("::error", buf2.getvalue())

    def test_main_cli_json(self):
        buf = io.StringIO()
        code = so.main(["acme/app", "--remaining", "10", "--date", so.day_to_iso(TODAY + 9), "--json"],
                       env={}, now=NOW, gh=client(fake_repo()), out=buf)
        self.assertEqual(code, 0)
        rep = json.loads(buf.getvalue())
        self.assertEqual(rep["forecast"]["probability"], 1.0)


class TestPackaging(unittest.TestCase):
    def read(self, name):
        with open(os.path.join(HERE, name), encoding="utf-8") as fh:
            return fh.read()

    def test_action_yml(self):
        text = self.read("action.yml")
        self.assertIn("using: 'composite'", text)
        self.assertIn("--github-action", text)
        for name in ("milestone", "target-date", "remaining", "label", "window-days",
                     "include-pull-requests", "fail-below", "repository", "token"):
            self.assertIn("${{ inputs.%s }}" % name, text)
        for key in so.outputs_of({"forecast": {}, "gate": None}):
            self.assertIn("steps.shipodds.outputs.%s }}" % key, text)
        desc = [ln for ln in text.splitlines() if ln.startswith("description:")][0]
        self.assertLess(len(desc.split(":", 1)[1].strip().strip("'")), 125)

    def test_licence_is_apache(self):
        lic = self.read("LICENSE")
        self.assertIn("Apache License", lic)
        self.assertIn("Version 2.0", lic)
        self.assertNotIn("MIT License", lic)
        self.assertIn("SPDX-License-Identifier: Apache-2.0", self.read("shipodds.py"))


if __name__ == "__main__":
    unittest.main()
