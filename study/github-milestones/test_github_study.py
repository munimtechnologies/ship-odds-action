# Offline tests for the pre-registered GitHub study (a fake GitHub API, no network).
# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Munim, Inc. Written by AI agents working for MV2 of Munim, Inc.
import datetime as dt
import json
import os
import re
import sys
import tempfile
import unittest
import urllib.parse

HERE = os.path.dirname(os.path.abspath(__file__))
for _p in (HERE, os.path.abspath(os.path.join(HERE, "..", ".."))):
    if _p not in sys.path:
        sys.path.insert(0, _p)

try:
    import shipodds as so  # noqa: E402
except ImportError:  # the compute job has the study folder only; fetch the pinned model
    import urllib.request  # noqa: E402

    urllib.request.urlretrieve(
        "https://raw.githubusercontent.com/munimtechnologies/ship-odds-action/v0.1.0/shipodds.py",
        os.path.join(HERE, "shipodds.py"))
    import shipodds as so  # noqa: E402

import analyze  # noqa: E402
import fetch_github as fg  # noqa: E402

D0 = dt.date.fromisoformat(fg.WINDOW[0])
D1 = dt.date.fromisoformat(fg.WINDOW[1])
NDAYS = (D1 - D0).days + 1


def iso(day, hour=12):
    return f"{day.isoformat()}T{hour:02d}:00:00Z"


class FakeGitHub:
    """Serves search/issues and repos/*/milestones for two repositories.

    acme/app closes 1 issue per day of the window (730 items); acme/big closes
    RATE_BIG per day, which is over the 1,000-result cap and forces range splits.
    """

    RATE_BIG = 3

    def __init__(self):
        self.urls = []
        self.fail_first_search = 0  # how many search calls to answer with 403 first
        self.milestones = {
            "acme/app": [
                {"number": 1, "title": "v1", "state": "closed", "due_on": "2025-06-01T07:00:00Z",
                 "closed_at": "2025-06-03T10:00:00Z", "open_issues": 0, "closed_issues": 6},
                {"number": 2, "title": "v2", "state": "closed", "due_on": "2025-09-01T07:00:00Z",
                 "closed_at": "2025-08-30T10:00:00Z", "open_issues": 0, "closed_issues": 5},
                {"number": 3, "title": "someday", "state": "open", "due_on": None,
                 "closed_at": None, "open_issues": 9, "closed_issues": 1},
                {"number": 4, "title": "tiny", "state": "closed", "due_on": "2025-07-01T07:00:00Z",
                 "closed_at": None, "open_issues": 0, "closed_issues": 2},
                {"number": 5, "title": "old", "state": "closed", "due_on": "2022-01-01T07:00:00Z",
                 "closed_at": None, "open_issues": 0, "closed_issues": 40},
                {"number": 6, "title": 'say "hi"', "state": "closed", "due_on": "2025-05-01T07:00:00Z",
                 "closed_at": None, "open_issues": 0, "closed_issues": 9},
            ],
            "acme/big": [],
        }
        self.ms_issues = {
            "v1": [{"number": 9000 + i, "state": "closed", "closed_at": "2025-05-2%dT10:00:00Z" % i,
                    "state_reason": "completed"} for i in range(5)]
                  + [{"number": 9005, "state": "closed", "closed_at": "2025-06-04T10:00:00Z",
                      "state_reason": "completed"}],
            "v2": [{"number": 9100 + i, "state": "closed", "closed_at": "2025-08-1%dT10:00:00Z" % i,
                    "state_reason": "completed"} for i in range(5)],
        }

    def items_in_range(self, repo, a, b):
        rate = 1 if repo == "acme/app" else self.RATE_BIG
        out = []
        day = max(a, D0)
        while day <= min(b, D1):
            off = (day - D0).days
            for k in range(rate):
                n = off * rate + k + 1
                reason = "not_planned" if (n % 50 == 0) else "completed"
                out.append({"number": n, "state": "closed", "closed_at": iso(day), "created_at": iso(day - dt.timedelta(days=3)),
                            "state_reason": reason, "milestone": None})
            day += dt.timedelta(days=1)
        return out

    def __call__(self, url, headers):
        self.urls.append(url)
        parsed = urllib.parse.urlparse(url)
        q = dict(urllib.parse.parse_qsl(parsed.query))
        if parsed.path == "/search/issues":
            if self.fail_first_search > 0:
                self.fail_first_search -= 1
                return 403, {"Retry-After": "1", "X-RateLimit-Remaining": "0"}, b'{"message": "rate limited"}'
            query = q["q"]
            repo = re.search(r"repo:(\S+)", query).group(1)
            page = int(q.get("page", 1))
            per = int(q.get("per_page", 30))
            m = re.search(r'milestone:"([^"]*)"', query)
            if m:
                items = list(self.ms_issues.get(m.group(1), []))
            else:
                a, b = re.search(r"closed:(\d{4}-\d{2}-\d{2})\.\.(\d{4}-\d{2}-\d{2})", query).groups()
                items = self.items_in_range(repo, dt.date.fromisoformat(a), dt.date.fromisoformat(b))
            body = {"total_count": len(items), "incomplete_results": False,
                    "items": items[(page - 1) * per:page * per]}
            return 200, {}, json.dumps(body).encode()
        m = re.match(r"^/repos/([^/]+/[^/]+)/milestones$", parsed.path)
        if m:
            data = self.milestones.get(m.group(1), [])
            page = int(q.get("page", 1))
            per = int(q.get("per_page", 30))
            return 200, {}, json.dumps(data[(page - 1) * per:page * per]).encode()
        return 404, {}, b'{"message": "Not Found"}'


class FakeClock:
    def __init__(self):
        self.t = 1_000_000.0
        self.sleeps = []

    def clock(self):
        self.t += 0.01
        return self.t

    def sleep(self, s):
        self.sleeps.append(s)
        self.t += s


def fetcher(tmp, fake, clock=None, gap=0.0):
    c = clock or FakeClock()
    return fg.Fetcher(os.path.join(tmp, "cache"), transport=fake, sleep=c.sleep, clock=c.clock, search_gap=gap), c


class TestFetcher(unittest.TestCase):
    def test_small_repo_reads_every_issue_in_pages_of_100(self):
        with tempfile.TemporaryDirectory(prefix="gh-study-test-") as tmp:
            fake = FakeGitHub()
            f, _ = fetcher(tmp, fake)
            issues, total = fg.fetch_repo_issues(f, "acme/app", [])
            self.assertEqual(total, NDAYS)
            self.assertEqual(len(issues), NDAYS)
            self.assertEqual([i["number"] for i in issues], list(range(1, NDAYS + 1)))
            self.assertEqual(sum(1 for i in issues if i["state_reason"] == "not_planned"), NDAYS // 50)
            search_urls = [u for u in fake.urls if "/search/issues" in u]
            self.assertEqual(len(search_urls), -(-NDAYS // 100))  # one query, ceil(730/100) pages
            self.assertTrue(all("per_page=100" in u for u in search_urls))

    def test_big_repo_splits_ranges_over_the_cap(self):
        with tempfile.TemporaryDirectory(prefix="gh-study-test-") as tmp:
            fake = FakeGitHub()
            f, _ = fetcher(tmp, fake)
            log = []
            issues, total = fg.fetch_repo_issues(f, "acme/big", log)
            self.assertEqual(total, NDAYS * FakeGitHub.RATE_BIG)
            self.assertEqual(len(issues), NDAYS * FakeGitHub.RATE_BIG)
            self.assertEqual(len({i["number"] for i in issues}), len(issues))
            self.assertEqual(log, [])
            ranges = set()
            for u in fake.urls:
                m = re.search(r"closed%3A(\d{4}-\d{2}-\d{2})\.\.(\d{4}-\d{2}-\d{2})", u)
                if m:
                    ranges.add(m.groups())
            self.assertGreater(len(ranges), 2)
            self.assertIn((fg.WINDOW[0], fg.WINDOW[1]), ranges)

    def test_too_large_repo_is_skipped_after_one_request(self):
        with tempfile.TemporaryDirectory(prefix="gh-study-test-") as tmp:
            fake = FakeGitHub()
            old = fg.MAX_ISSUES
            fg.MAX_ISSUES = 100
            try:
                f, _ = fetcher(tmp, fake)
                issues, total = fg.fetch_repo_issues(f, "acme/app", [])
            finally:
                fg.MAX_ISSUES = old
            self.assertIsNone(issues)
            self.assertEqual(total, NDAYS)
            self.assertEqual(f.requests, 1)

    def test_cache_means_a_second_walk_makes_no_request(self):
        with tempfile.TemporaryDirectory(prefix="gh-study-test-") as tmp:
            fake = FakeGitHub()
            f, _ = fetcher(tmp, fake)
            fg.fetch_repo_issues(f, "acme/app", [])
            n = len(fake.urls)
            f2, _ = fetcher(tmp, fake)
            issues, _total = fg.fetch_repo_issues(f2, "acme/app", [])
            self.assertEqual(len(fake.urls), n)
            self.assertEqual(f2.requests, 0)
            self.assertEqual(len(issues), NDAYS)

    def test_search_requests_are_spaced(self):
        with tempfile.TemporaryDirectory(prefix="gh-study-test-") as tmp:
            fake = FakeGitHub()
            f, c = fetcher(tmp, fake, gap=6.5)
            fg.fetch_repo_issues(f, "acme/app", [])
            self.assertGreaterEqual(len(c.sleeps), 7)
            self.assertTrue(all(6.0 <= s <= 6.5 for s in c.sleeps), c.sleeps)

    def test_rate_limit_reply_is_retried_after_waiting(self):
        with tempfile.TemporaryDirectory(prefix="gh-study-test-") as tmp:
            fake = FakeGitHub()
            fake.fail_first_search = 2
            f, c = fetcher(tmp, fake)
            data = f.search("repo:acme/app is:issue is:closed closed:2025-01-01..2025-01-10", 1)
            self.assertEqual(data["total_count"], 10)
            self.assertEqual(f.requests, 3)
            self.assertEqual(c.sleeps[:2], [1.0, 1.0])

    def test_milestone_rule_and_issue_lists(self):
        with tempfile.TemporaryDirectory(prefix="gh-study-test-") as tmp:
            fake = FakeGitHub()
            f, _ = fetcher(tmp, fake)
            ms = fg.fetch_repo_milestones(f, "acme/app", [])
            by_title = {m["title"]: m for m in ms}
            self.assertTrue(by_title["v1"]["eligible"])
            self.assertEqual(len(by_title["v1"]["issues"]), 6)
            self.assertTrue(by_title["v2"]["eligible"])
            self.assertEqual(by_title["someday"]["why"], "no due date")
            self.assertEqual(by_title["tiny"]["why"], "fewer than 5 items")
            self.assertEqual(by_title["old"]["why"], "due date outside the window")
            self.assertEqual(by_title['say "hi"']["why"], "title cannot be searched")
            for title in ("someday", "tiny", "old", 'say "hi"'):
                self.assertIsNone(by_title[title]["issues"])

    def test_main_writes_status_and_files_and_respects_budget(self):
        with tempfile.TemporaryDirectory(prefix="gh-study-test-") as tmp:
            repos = os.path.join(tmp, "repos.txt")
            with open(repos, "w", encoding="utf-8") as fh:
                fh.write("# comment\nacme/app\nacme/big\n")
            fake = FakeGitHub()
            c = FakeClock()
            out = os.path.join(tmp, "out")
            # A tiny budget: the first repository starts (a few hundredths of a second have
            # passed on the fake clock), and after its paced searches the second does not.
            fg.main(["--repos", repos, "--cache", os.path.join(tmp, "cache"), "--out", out,
                     "--budget-minutes", "0.001"], transport=fake, sleep=c.sleep, clock=c.clock, search_gap=6.5)
            with open(os.path.join(out, "fetch-status.json"), encoding="utf-8") as fh:
                status = json.load(fh)
            self.assertEqual(status["repos"]["acme/app"]["status"], "complete")
            self.assertEqual(status["repos"]["acme/big"]["status"], "not_started")
            self.assertFalse(status["complete"])
            self.assertTrue(os.path.exists(os.path.join(out, "issues", "acme__app.json")))
            self.assertTrue(os.path.exists(os.path.join(out, "milestones", "acme__app.json")))
            # Second run with a real budget resumes: acme/app comes from the cache.
            n = len(fake.urls)
            fg.main(["--repos", repos, "--cache", os.path.join(tmp, "cache"), "--out", out,
                     "--budget-minutes", "600"], transport=fake, sleep=c.sleep, clock=c.clock, search_gap=0.0)
            with open(os.path.join(out, "fetch-status.json"), encoding="utf-8") as fh:
                status = json.load(fh)
            self.assertTrue(status["complete"])
            self.assertEqual(status["repos"]["acme/big"]["status"], "complete")
            app_urls_after = [u for u in fake.urls[n:] if "acme%2Fapp" in u or "acme/app" in u]
            self.assertEqual(app_urls_after, [])


class TestAnalyze(unittest.TestCase):
    START = so.day_index(fg.WINDOW[0])
    TODAY = so.day_index("2026-12-01")

    def test_constant_pace_statements_all_come_true(self):
        done = [d for d in range(self.START, self.TODAY) for _ in range(2)]
        origins = analyze.rolling(done, self.START, self.TODAY, 14, runs=200)
        self.assertGreater(len(origins), 80)
        s = analyze.summarize(origins)
        lv = s["levels"]["0.85"]
        self.assertEqual(lv["hitRate"], 1.0)
        self.assertEqual(lv["stated"], 1.0)
        self.assertGreater(lv["paired"], 0)
        self.assertEqual(lv["correctedHitRate"], 1.0)
        self.assertEqual(origins[0]["priorPits"], 0)
        self.assertNotIn("correctedStated", origins[0]["levels"][0])
        self.assertIn("correctedStated", origins[-1]["levels"][0])

    def test_noisy_pace_gives_sane_rates_and_brier(self):
        rng = so.mulberry32(99)
        done = []
        for d in range(self.START, self.TODAY):
            k = int(rng() * 5)  # 0..4 a day
            done.extend([d] * k)
        origins = analyze.rolling(done, self.START, self.TODAY, 14, runs=300)
        s = analyze.summarize(origins)
        for key, lv in s["levels"].items():
            self.assertEqual(lv["n"], len(origins))
            self.assertTrue(0.0 <= lv["hitRate"] <= 1.0)
            self.assertGreaterEqual(lv["stated"], float(key) - 1e-9)
            self.assertEqual(len(lv["wilson"]), 2)
        self.assertIsNotNone(s["brier"])
        self.assertTrue(0.0 <= s["brier"]["raw"] <= 1.0)
        self.assertTrue(0.0 <= s["brier"]["corrected"] <= 1.0)
        for o in origins:
            for e in o["levels"]:
                if "xCorrected" in e:
                    self.assertLessEqual(e["xCorrected"], e["x"])
                    self.assertGreaterEqual(e["xCorrected"], 0)

    def test_counted_days_follow_the_action_rule(self):
        issues = [
            {"closed_at": "2025-01-10T10:00:00Z", "state_reason": "completed"},
            {"closed_at": "2025-01-10T10:00:00Z", "state_reason": "not_planned"},
            {"closed_at": "2025-01-11T10:00:00Z", "state_reason": "duplicate"},
            {"closed_at": "2025-01-12T10:00:00Z", "state_reason": None, "is_pr": True},
            {"closed_at": None, "state_reason": "completed"},
            {"closed_at": "2023-01-12T10:00:00Z", "state_reason": "completed"},
            {"closed_at": "2025-01-13T23:59:59Z", "state_reason": None},
        ]
        days = analyze.counted_days(issues, self.START, self.TODAY)
        self.assertEqual(sorted(days), [so.day_index("2025-01-10"), so.day_index("2025-01-13")])

    def test_milestone_grading(self):
        fake = FakeGitHub()
        ms = []
        for m in fake.milestones["acme/app"]:
            ok, why = fg.milestone_eligible(m)
            rec = dict(m, eligible=ok, why=why, issues=fake.ms_issues.get(m["title"]) if ok else None)
            ms.append(rec)
        rows = analyze.grade_milestones(ms)
        by = {r["title"]: r for r in rows}
        self.assertEqual(set(by), {"v1", "v2"})
        self.assertFalse(by["v1"]["allByDue"])
        self.assertTrue(by["v1"]["allByDue7"])
        self.assertAlmostEqual(by["v1"]["shareByDue"], 5 / 6)
        self.assertFalse(by["v1"]["milestoneClosedWithin1Day"])
        self.assertTrue(by["v2"]["allByDue"])
        self.assertTrue(by["v2"]["milestoneClosedWithin1Day"])

    def test_grade_predictions_from_made_up_numbers(self):
        def repo(hit, stated, corr, rawp, braw, bcorr, hit28, stated28, ms_all):
            lv = {"n": 50, "hits": int(hit * 50), "hitRate": hit, "stated": stated, "wilson": [0, 1],
                  "paired": 30, "rawHitRatePaired": rawp, "correctedHitRate": corr}
            lv28 = dict(lv, hitRate=hit28, stated=stated28)
            return {"included": True, "horizons": {
                "14": {"levels": {"0.85": lv}, "brier": {"raw": braw, "corrected": bcorr}},
                "28": {"levels": {"0.85": lv28}, "brier": None}},
                "milestones": [{"allByDue": a, "allByDue7": True, "allByDue30": True, "shareByDue": 1.0 if a else 0.5}
                               for a in ms_all]}
        results = {"repos": {
            "a/a": repo(0.80, 0.89, 0.85, 0.80, 0.16, 0.17, 0.76, 0.88, [True, False, False]),
            "b/b": repo(0.78, 0.88, 0.84, 0.78, 0.15, 0.15, 0.75, 0.88, [False, False]),
            "c/c": repo(0.90, 0.89, 0.88, 0.90, 0.10, 0.09, 0.91, 0.88, [True]),
            "d/d": {"included": False, "milestones": [{"allByDue": False, "allByDue7": False, "allByDue30": True, "shareByDue": 0.3}]},
        }}
        g = analyze.grade(results)
        self.assertTrue(g["gradable"])
        self.assertEqual(g["repos"], 3)
        self.assertTrue(g["P1"]["held"])
        self.assertAlmostEqual(g["P1"]["meanRawHit85_h14"], (0.80 + 0.78 + 0.90) / 3)
        self.assertTrue(g["P2"]["held"])
        self.assertEqual(g["P2"]["reposBelowStated"], 2)
        self.assertTrue(g["P3"]["held"])
        self.assertTrue(g["P4"]["held"])
        self.assertTrue(g["P5"]["held"])
        self.assertEqual(g["P5"]["reposBrierBetter"], 1)
        self.assertEqual(g["P6"]["milestones"], 7)
        self.assertEqual(g["P6"]["allByDue"], 2)
        self.assertTrue(g["P6"]["held"])
        self.assertFalse(analyze.grade({"repos": {}})["gradable"])

    def test_end_to_end_fetch_then_analyze(self):
        with tempfile.TemporaryDirectory(prefix="gh-study-test-") as tmp:
            repos = os.path.join(tmp, "repos.txt")
            with open(repos, "w", encoding="utf-8") as fh:
                fh.write("acme/app\n")
            fake = FakeGitHub()
            c = FakeClock()
            out = os.path.join(tmp, "out")
            fg.main(["--repos", repos, "--cache", os.path.join(tmp, "cache"), "--out", out],
                    transport=fake, sleep=c.sleep, clock=c.clock, search_gap=0.0)
            analyze.main(["--data", out, "--out", out, "--today", "2026-12-01", "--runs", "200"])
            with open(os.path.join(out, "results.json"), encoding="utf-8") as fh:
                res = json.load(fh)
            self.assertTrue(res["fetchComplete"])
            r = res["repos"]["acme/app"]
            self.assertTrue(r["included"])
            self.assertEqual(r["countedIssues"], NDAYS - NDAYS // 50)
            self.assertEqual(set(r["horizons"]), {"14", "28"})
            self.assertEqual(len(r["milestones"]), 2)
            self.assertTrue(res["grading"]["gradable"])
            self.assertIn("P6", res["grading"])
            self.assertTrue(os.path.exists(os.path.join(out, "RESULTS.md")))
            self.assertTrue(os.path.exists(os.path.join(out, "origins.json")))


if __name__ == "__main__":
    unittest.main()
