#!/usr/bin/env python3
# Ship Odds for GitHub milestones: will this milestone ship by its due date?
# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Munim, Inc. Written by AI agents working for MV2 of Munim, Inc.
"""Ship Odds for GitHub milestones.

Monte Carlo delivery odds from a repository's own closed issues, a replay of
how often those odds came true on the repository's past year, and "promise
dates" corrected by that record. Same model as MV2's Jira app Ship Odds
(https://github.com/munimtechnologies/ship-odds). Pre-registered tests on 53
public Jira projects and on 18 well-known GitHub repositories found that raw
85% statements come true less often than claimed, and that this correction
repairs the 85% promise (but not the single-date odds, so the headline number
stays raw).

Standard library only (Python 3.8+). Runs as a GitHub Action (action.yml) or
from the command line:

    python shipodds.py owner/repo --milestone "v2.0"
    python shipodds.py owner/repo --remaining 30 --date 2026-12-15 --json

Set GITHUB_TOKEN (or GH_TOKEN) for private repositories or higher rate limits.
"""

from __future__ import annotations

import argparse
import bisect
import json
import math
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone

__version__ = "0.1.1"

DAY_S = 86400
#: Fewest replayed past forecasts before the promise dates are corrected.
MIN_PITS = 12
#: Pseudo-observations that pull the correction toward "no correction".
SHRINK_K = 10
#: Upper bound on simulated days in one forecast (runs x expected days).
MAX_SIM_STEPS = 5_000_000
M32 = 0xFFFFFFFF

LIMITS = {
    "history_items": 5000,  # closed items read for throughput (pages of 100)
    "open_items": 1000,  # open items counted in a milestone
    "per_page": 100,
    "history_days": 365,
    "window_min": 14,
    "window_max": 365,
    "window_default": 90,
    "pit_h_min": 7,
    "pit_h_max": 56,
    "milestone_pages": 10,
}

STUDY_URL = "https://github.com/munimtechnologies/ship-odds-action/blob/main/study/github-milestones/GRADING.md"
JIRA_STUDY_URL = "https://github.com/munimtechnologies/ship-odds/blob/main/study/GRADING.md"
REPO_URL = "https://github.com/munimtechnologies/ship-odds-action"
REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
LINK_NEXT_RE = re.compile(r'<([^>]+)>\s*;\s*rel="?next"?')


class UsageError(Exception):
    """Bad input from the user."""


class GitHubError(Exception):
    """The GitHub API refused or failed a request."""

    def __init__(self, message, status=None):
        super().__init__(message)
        self.status = status


# ---------------------------------------------------------------------------
# Core model (a line-by-line port of ship-odds src/core/forecast.js)
# ---------------------------------------------------------------------------


def mulberry32(seed):
    """Small, fast, seedable PRNG (same bits as the Jira app's). Floats in [0, 1)."""
    state = [seed & M32]

    def nxt():
        a = (state[0] + 0x6D2B79F5) & M32
        state[0] = a
        t = a
        t = ((t ^ (t >> 15)) * (t | 1)) & M32
        t = (t ^ ((t + (((t ^ (t >> 7)) * (t | 61)) & M32)) & M32)) & M32
        return ((t ^ (t >> 14)) & M32) / 4294967296.0

    return nxt


def parse_time(value):
    """Seconds since the epoch for an ISO date/time (GitHub or Jira style), or None."""
    if value is None:
        return None
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, datetime):
        dt = value if value.tzinfo else value.replace(tzinfo=timezone.utc)
        return dt.timestamp()
    s = str(value).strip()
    if not s:
        return None
    if DATE_RE.match(s):
        s += "T00:00:00+00:00"
    if s.endswith("Z") or s.endswith("z"):
        s = s[:-1] + "+00:00"
    s = re.sub(r"([+-]\d{2})(\d{2})$", r"\1:\2", s)
    try:
        dt = datetime.fromisoformat(s)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.timestamp()


def day_index(value):
    """Whole UTC day number of a time."""
    t = parse_time(value)
    if t is None or not math.isfinite(t):
        raise ValueError(f"Not a date: {value!r}")
    return int(math.floor(t / DAY_S))


def day_to_iso(day):
    """'YYYY-MM-DD' for a UTC day number."""
    return datetime.fromtimestamp(day * DAY_S, tz=timezone.utc).strftime("%Y-%m-%d")


def daily_counts(done_days, start_day, end_day):
    """Items finished per day for days in [start_day, end_day)."""
    n = max(0, end_day - start_day)
    counts = [0] * n
    for d in done_days:
        if start_day <= d < end_day:
            counts[d - start_day] += 1
    return counts


def quantile(sorted_values, q):
    """Nearest-rank quantile of an ascending list (q in (0, 1])."""
    n = len(sorted_values)
    if not n:
        return float("nan")
    idx = min(n - 1, max(0, int(math.ceil(q * n)) - 1))
    return sorted_values[idx]


def count_at_most(sorted_values, x):
    """How many values of an ascending list are <= x."""
    return bisect.bisect_right(sorted_values, x)


def simulate_days_to_finish(samples, remaining, runs, rng, max_days=3650):
    """Days needed to finish `remaining` items, each day's throughput drawn from samples.

    Ascending list; float('inf') when max_days is reached.
    """
    out = []
    n = len(samples)
    for _ in range(runs):
        done = 0
        d = 0
        while done < remaining and d < max_days:
            done += samples[int(rng() * n)]
            d += 1
        out.append(d if done >= remaining else float("inf"))
    out.sort()
    return out


def simulate_count(samples, horizon_days, runs, rng):
    """Total items finished over horizon_days days. Ascending list."""
    out = []
    n = len(samples)
    for _ in range(runs):
        total = 0
        for _d in range(horizon_days):
            total += samples[int(rng() * n)]
        out.append(total)
    out.sort()
    return out


def pit_of(sorted_totals, actual, u):
    """Randomized PIT of a whole-number outcome: F(actual - 1) + u * P(actual)."""
    n = len(sorted_totals)
    below = count_at_most(sorted_totals, actual - 1)
    at_most = count_at_most(sorted_totals, actual)
    return (below + u * (at_most - below)) / n


def pit_history(done_days, today, history_start=None, window_days=90, horizon_days=14,
                step_days=7, runs=1000, seed=11, max_origins=60):
    """Replay the model on the past; one PIT per past forecast whose horizon has ended."""
    pits = []
    if not done_days:
        return {"pits": pits, "horizonDays": horizon_days, "windowDays": window_days}
    first_day = history_start if history_start is not None else min(done_days)
    last_origin = today - horizon_days
    first_origin = first_day + window_days
    if last_origin < first_origin:
        return {"pits": pits, "horizonDays": horizon_days, "windowDays": window_days}
    all_counts = daily_counts(done_days, first_day, today)
    rng = mulberry32(seed)
    urng = mulberry32(seed + 1)
    t = last_origin
    while t >= first_origin and len(pits) < max_origins:
        samples = all_counts[t - window_days - first_day:t - first_day]
        if sum(samples) > 0:
            totals = simulate_count(samples, horizon_days, runs, rng)
            actual = sum(all_counts[t - first_day:t + horizon_days - first_day])
            pits.append(pit_of(totals, actual, urng()))
        t -= step_days
    return {"pits": pits, "horizonDays": horizon_days, "windowDays": window_days}


def recalibrator(pits, k=SHRINK_K):
    """G(x) = (#{pit <= x} + k x) / (n + k): empirical PIT CDF shrunk toward identity."""
    s = sorted(pits)
    n = len(s)

    def g(x):
        c = min(1.0, max(0.0, x))
        return (count_at_most(s, c) + k * c) / (n + k)

    return g


def correct_probability(p, g):
    """Corrected P(at least r) from raw p = 1 - F(r - 1): 1 - G(1 - p)."""
    if p is None or not math.isfinite(p):
        return p
    return min(1.0, max(0.0, 1.0 - g(1.0 - p)))


def round_half_up(x, digits):
    if x is None or not isinstance(x, (int, float)) or not math.isfinite(x):
        return x
    f = 10 ** digits
    return math.floor(x * f + 0.5) / f


def pit_summary(pits):
    if not pits:
        return None
    n = len(pits)
    return {
        "n": n,
        "mean": round_half_up(sum(pits) / n, 3),
        "slowTail": round_half_up(sum(1 for p in pits if p <= 0.15) / n, 3),
        "fastTail": round_half_up(sum(1 for p in pits if p >= 0.85) / n, 3),
    }


def forecast_completion(done_days, today, remaining, target_day=None, window_days=90,
                        runs=10000, seed=1, pits=None, pit_horizon_days=None):
    """Forecast when `remaining` items will be done and the odds of finishing by target_day.

    Day 1 of the simulation is today; history is the window_days whole days
    before today. With at least MIN_PITS past PITs the result also carries
    `corrected`: odds and promise dates corrected by that track record.
    """
    samples = daily_counts(done_days, today - window_days, today)
    finished = sum(samples)
    base = {
        "remaining": remaining,
        "windowDays": window_days,
        "finishedInWindow": finished,
        "throughputPerWeek": round_half_up(finished / window_days * 7, 2),
        "today": day_to_iso(today),
        "targetDate": day_to_iso(target_day) if target_day is not None else None,
        "runs": runs,
    }
    if not isinstance(remaining, int) or isinstance(remaining, bool) or remaining < 0:
        return dict(base, ok=False, reason="remaining must be a whole number of items, 0 or more")
    if remaining == 0:
        return dict(base, ok=True, probability=1.0 if target_day is not None else None,
                    dates=None, corrected=None, note="Nothing is left to do.")
    if finished == 0:
        return dict(base, ok=False, reason=(
            f"No items in scope were closed in the last {window_days} days, "
            "so there is no throughput to forecast from."))
    # Keep the work bounded for huge backlogs at a slow pace (pure Python).
    expected_days = min(3650.0, remaining / (finished / window_days))
    if expected_days * runs > MAX_SIM_STEPS:
        runs = max(1000, int(MAX_SIM_STEPS / expected_days))
        base["runs"] = runs
    rng = mulberry32(seed)
    days = simulate_days_to_finish(samples, remaining, runs, rng)

    def date_at(q):
        d = quantile(days, q)
        return day_to_iso(today + int(d) - 1) if math.isfinite(d) else None

    def p_done_within(allowed):
        return count_at_most(days, allowed) / runs

    probability = None
    if target_day is not None:
        probability = round_half_up(p_done_within(target_day - today + 1), 4)

    corrected = None
    if isinstance(pits, list) and len(pits) >= MIN_PITS:
        g = recalibrator(pits)
        finite = [d for d in days if math.isfinite(d)]
        last_finite = finite[-1] if finite else None

        def corrected_date_at(q):
            if last_finite is None:
                return None
            for d in range(1, int(last_finite) + 1):
                if correct_probability(p_done_within(d), g) >= q:
                    return day_to_iso(today + d - 1)
            return None  # later than the simulation reached

        corrected = {
            "probability": None if probability is None else round_half_up(correct_probability(probability, g), 4),
            "dates": {"p50": corrected_date_at(0.5), "p85": corrected_date_at(0.85), "p95": corrected_date_at(0.95)},
            "basedOn": pit_summary(pits),
            "horizonDays": pit_horizon_days,
            "shrinkK": SHRINK_K,
        }
    return dict(base, ok=True, probability=probability,
                dates={"p50": date_at(0.5), "p85": date_at(0.85), "p95": date_at(0.95)},
                corrected=corrected)


def wilson(k, n, z=1.96):
    """Wilson score interval for k successes out of n."""
    if n == 0:
        return (0.0, 1.0)
    p = k / n
    z2 = z * z
    denom = 1 + z2 / n
    centre = (p + z2 / (2 * n)) / denom
    half = (z * math.sqrt(p * (1 - p) / n + z2 / (4 * n * n))) / denom
    return (max(0.0, centre - half), min(1.0, centre + half))


def hindcast(done_days, today, history_start=None, window_days=90, horizon_days=14, step_days=7,
             levels=(0.5, 0.7, 0.85, 0.95), runs=2000, seed=7, max_origins=60):
    """Replay the model on the past and check how often its stated odds came true.

    At each origin t the model sees only the window before t and states "at
    least X_L items over the next horizon_days" for each level L; its own
    probability for that statement is P(total >= X_L). Origins overlap when
    step_days < horizon_days, so the intervals are a rough guide, not a test.
    """
    base = {"windowDays": window_days, "horizonDays": horizon_days, "stepDays": step_days}
    if not done_days:
        return dict(base, ok=False, reason="No closed items in the past year.")
    first_day = history_start if history_start is not None else min(done_days)
    last_origin = today - horizon_days
    first_origin = first_day + window_days
    if last_origin < first_origin:
        return dict(base, ok=False, reason=(
            f"Need at least {window_days + horizon_days} days of history "
            f"(window {window_days} + horizon {horizon_days})."))
    per_level = [{"level": lv, "n": 0, "hits": 0, "statedSum": 0.0} for lv in levels]
    all_counts = daily_counts(done_days, first_day, today)
    rng = mulberry32(seed)
    origins = 0
    skipped = 0
    t = last_origin
    while t >= first_origin and origins + skipped < max_origins:
        samples = all_counts[t - window_days - first_day:t - first_day]
        if sum(samples) == 0:
            skipped += 1
            t -= step_days
            continue
        origins += 1
        totals = simulate_count(samples, horizon_days, runs, rng)
        actual = sum(all_counts[t - first_day:t + horizon_days - first_day])
        for p in per_level:
            x = quantile(totals, 1 - p["level"])
            ge = runs - bisect.bisect_left(totals, x)
            p["n"] += 1
            p["statedSum"] += ge / runs
            if actual >= x:
                p["hits"] += 1
        t -= step_days
    table = []
    for p in per_level:
        n = p["n"]
        hit_rate = p["hits"] / n if n else None
        stated = p["statedSum"] / n if n else None
        lo, hi = wilson(p["hits"], n)
        verdict = "not enough data"
        if n >= 8:
            if stated > hi + 1e-9:
                verdict = "overconfident"
            elif stated < lo - 1e-9:
                verdict = "underconfident"
            else:
                verdict = "consistent"
        table.append({
            "level": p["level"], "n": n, "stated": round_half_up(stated, 3),
            "hitRate": round_half_up(hit_rate, 3), "interval": [round_half_up(lo, 3), round_half_up(hi, 3)],
            "verdict": verdict,
        })
    return dict(base, ok=origins > 0, reason=None if origins else "Every past window had zero closed items.",
                origins=origins, skipped=skipped, table=table,
                summary=summarize_calibration(table, origins, horizon_days))


def pct(x):
    return f"{int(math.floor(x * 100 + 0.5))}%"


def summarize_calibration(table, origins, horizon_days):
    if not origins:
        return "No past forecasts could be replayed."
    judged = [r for r in table if r["verdict"] != "not enough data"]
    if not judged:
        return f"Only {origins} past forecasts could be replayed; too few to judge calibration."
    over = [pct(r["level"]) for r in judged if r["verdict"] == "overconfident"]
    under = [pct(r["level"]) for r in judged if r["verdict"] == "underconfident"]
    parts = [f"{pct(r['stated'])} stated, {pct(r['hitRate'])} came true" for r in judged]
    head = f"Replayed {origins} past {horizon_days}-day forecasts. "
    if not over and not under:
        head += "Its odds matched what happened at every level checked. "
    if over:
        head += f"Overconfident at {', '.join(over)}: the promise dates allow for it. "
    if under:
        head += f"Underconfident at {', '.join(under)}: it was too cautious here. "
    return head + f"({'; '.join(parts)}.)"


# ---------------------------------------------------------------------------
# Input helpers
# ---------------------------------------------------------------------------


def clamp_window(value):
    try:
        w = int(str(value).strip())
    except (TypeError, ValueError):
        return LIMITS["window_default"]
    return min(LIMITS["window_max"], max(LIMITS["window_min"], w))


def parse_target_date(text):
    s = "" if text is None else str(text).strip()
    if not DATE_RE.match(s):
        raise UsageError(f'Target date "{s}" is not in YYYY-MM-DD form.')
    try:
        day = day_index(s)
    except ValueError:
        raise UsageError(f'Target date "{s}" is not a real calendar date.')
    if day_to_iso(day) != s:
        raise UsageError(f'Target date "{s}" is not a real calendar date.')
    return day


def parse_probability(value):
    if value is None or str(value).strip() == "":
        return None
    s = str(value).strip().rstrip("%")
    try:
        p = float(s)
    except ValueError:
        raise UsageError("fail-below must be a number such as 0.7 or 70.")
    if 1 < p <= 100:
        p /= 100
    if not 0 <= p <= 1:
        raise UsageError("fail-below must be between 0 and 1 (or 0 and 100%).")
    return p


def parse_remaining(value):
    s = str(value).strip()
    if not re.match(r"^\d+$", s):
        raise UsageError(f'remaining must be a whole number, not "{s}".')
    return int(s)


def pit_horizon_for(target_day, today):
    if target_day is None:
        return 14
    return min(LIMITS["pit_h_max"], max(LIMITS["pit_h_min"], target_day - today + 1))


# ---------------------------------------------------------------------------
# GitHub API
# ---------------------------------------------------------------------------


def _default_transport(url, headers, timeout=30):
    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, dict(resp.headers), resp.read()
    except urllib.error.HTTPError as e:
        return e.code, dict(e.headers or {}), e.read()


def _api_message(body):
    try:
        return json.loads(body.decode("utf-8")).get("message", "")
    except Exception:  # noqa: BLE001 - best effort only
        return ""


def next_link(link_header, api):
    """The rel="next" URL of a GitHub Link header, only if it points at the same API host."""
    if not link_header:
        return None
    for m in LINK_NEXT_RE.finditer(str(link_header)):  # URLs may contain commas, so no split
        url = m.group(1).strip()
        return url if url.startswith(api.rstrip("/") + "/") else None
    return None


class GitHub:
    """Minimal read-only GitHub REST client. `transport(url, headers)` -> (status, headers, body)."""

    def __init__(self, token=None, api="https://api.github.com", transport=None, sleep=time.sleep):
        self.token = token or None
        self.api = (api or "https://api.github.com").rstrip("/")
        self.transport = transport or _default_transport
        self.sleep = sleep
        self.requests = 0

    def _url(self, path, params=None):
        query = urllib.parse.urlencode(params or {})
        return self.api + path + ("?" + query if query else "")

    def fetch(self, url):
        """GET an absolute API URL. Returns (data, headers with lower-case names)."""
        path = urllib.parse.urlparse(url).path or url
        headers = {
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": f"ship-odds-action/{__version__}",
        }
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        status, hdrs, body = None, {}, b""
        for attempt in range(3):
            self.requests += 1
            try:
                status, hdrs, body = self.transport(url, headers)
            except (urllib.error.URLError, OSError) as e:
                if attempt == 2:
                    raise GitHubError(f"Could not reach GitHub: {e}")
                self.sleep(2 * (attempt + 1))
                continue
            if status >= 500 and attempt < 2:
                self.sleep(2 * (attempt + 1))
                continue
            break
        lower = {str(k).lower(): v for k, v in (hdrs or {}).items()}
        if status == 404:
            raise GitHubError(f"Not found: {path} (check the repository name, and that the token can read it).", status)
        if status in (403, 429):
            if str(lower.get("x-ratelimit-remaining", "")) == "0" or status == 429:
                raise GitHubError("GitHub API rate limit reached. Pass a token (the action uses github.token by default).", status)
            raise GitHubError(f"GitHub refused {path} ({status}): {_api_message(body)}", status)
        if status is None or status >= 400:
            raise GitHubError(f"GitHub returned {status} for {path}: {_api_message(body)}", status)
        text = body.decode("utf-8") if body else "null"
        return json.loads(text), lower

    def get(self, path, params=None):
        return self.fetch(self._url(path, params))[0]

    def get_page(self, path=None, params=None, url=None):
        """One page of a list. Returns (data, server_sent_a_link_header, next_url_or_None).

        GitHub refuses page numbers deep into large lists (HTTP 422, "use cursor
        based pagination"), so the caller follows the Link header's rel="next"
        URL, which carries GitHub's own cursor, whenever one is given.
        """
        data, lower = self.fetch(url or self._url(path, params))
        link = lower.get("link")
        return data, bool(link), next_link(link, self.api)


def _repo_path(repo):
    owner, name = repo.split("/", 1)
    return f"/repos/{urllib.parse.quote(owner)}/{urllib.parse.quote(name)}"


def _list_pages(gh, path, params, max_pages, what):
    """Yield (page_number, batch, more_after_this) through a GitHub list.

    Follows rel="next" links when the server sends a Link header; uses page
    numbers only for servers that send no Link header at all.
    """
    per_page = int(params.get("per_page", 30))
    url = None
    page = 1
    while page <= max_pages:
        if url:
            batch, has_link, nxt = gh.get_page(url=url)
        else:
            batch, has_link, nxt = gh.get_page(path, dict(params, page=page))
        if not isinstance(batch, list):
            raise GitHubError(f"Unexpected reply from GitHub when listing {what}.")
        more = bool(nxt) or (not has_link and len(batch) >= per_page)
        yield page, batch, more
        if not more:
            return
        url = nxt
        page += 1


def done_time(item, include_prs=False):
    """When an item was finished, or None if it does not count as finished work."""
    if not isinstance(item, dict):
        return None
    if "pull_request" in item:
        if not include_prs:
            return None
        pr = item.get("pull_request") or {}
        return pr.get("merged_at")  # unmerged closed pull requests do not count
    if item.get("state_reason") in ("not_planned", "duplicate"):
        return None
    return item.get("closed_at")


def fetch_done_days(gh, repo, since_day, label=None, include_prs=False, limit=LIMITS["history_items"]):
    """UTC days on which items were finished since since_day. Returns (days, truncated).

    truncated is True when more than `limit` items were listed, or when GitHub
    refused to page further (HTTP 422); the days read so far are returned.
    """
    per_page = LIMITS["per_page"]
    max_pages = max(1, limit // per_page)
    days = []
    truncated = False
    since_iso = day_to_iso(since_day) + "T00:00:00Z"
    params = {"state": "closed", "since": since_iso, "sort": "updated", "direction": "desc",
              "per_page": per_page}
    if label:
        params["labels"] = label
    pages = _list_pages(gh, _repo_path(repo) + "/issues", params, max_pages, "closed issues")
    pages_read = 0
    while True:
        try:
            page, batch, more = next(pages)
        except StopIteration:
            break
        except GitHubError as e:
            if e.status == 422 and pages_read:
                truncated = True  # GitHub would not page deeper; keep what was read
                break
            raise
        pages_read += 1
        for item in batch:
            t = done_time(item, include_prs)
            if not t:
                continue
            try:
                d = day_index(t)
            except ValueError:
                continue
            if d >= since_day:
                days.append(d)
        if more and page >= max_pages:
            truncated = True
            break
    return days, truncated


def find_milestone(gh, repo, spec):
    """Milestone by exact title, case-insensitive title, or number."""
    spec = str(spec).strip()
    found = []
    for _page, batch, _more in _list_pages(gh, _repo_path(repo) + "/milestones",
                                           {"state": "all", "per_page": LIMITS["per_page"]},
                                           LIMITS["milestone_pages"], "milestones"):
        found.extend(batch)
    for rule in (lambda m: m.get("title") == spec,
                 lambda m: str(m.get("title", "")).lower() == spec.lower(),
                 lambda m: spec.isdigit() and m.get("number") == int(spec)):
        hits = [m for m in found if rule(m)]
        if hits:
            hits.sort(key=lambda m: (m.get("state") != "open", -(m.get("number") or 0)))
            return hits[0]
    titles = ", ".join(f'"{m.get("title")}"' for m in found[:10]) or "none"
    raise UsageError(f'No milestone "{spec}" in {repo}. Milestones found: {titles}.')


def count_open(gh, repo, milestone_number, label=None, include_prs=False, limit=LIMITS["open_items"]):
    """Open items in a milestone. Returns (count, numbers, truncated)."""
    numbers = []
    params = {"milestone": milestone_number, "state": "open", "per_page": LIMITS["per_page"]}
    if label:
        params["labels"] = label
    max_pages = limit // LIMITS["per_page"] + 10  # pull requests share the pages
    for _page, batch, _more in _list_pages(gh, _repo_path(repo) + "/issues", params, max_pages, "open issues"):
        for item in batch:
            if "pull_request" in item and not include_prs:
                continue
            numbers.append(item.get("number"))
            if len(numbers) >= limit:
                return len(numbers), numbers, True
    return len(numbers), numbers, False


# ---------------------------------------------------------------------------
# The whole run
# ---------------------------------------------------------------------------


def run(cfg, gh, now):
    """Forecast for cfg; returns (exit_code, report). exit_code 1 means fail-below triggered."""
    warnings = []
    repo = (cfg.get("repo") or "").strip()
    if not REPO_RE.match(repo):
        raise UsageError(f'Repository must look like owner/name, not "{repo}".')
    today = day_index(now)
    window = clamp_window(cfg.get("window_days") if cfg.get("window_days") not in (None, "") else LIMITS["window_default"])
    label = (cfg.get("label") or "").strip() or None
    include_prs = bool(cfg.get("include_prs"))
    fail_below = parse_probability(cfg.get("fail_below"))

    milestone = None
    if (cfg.get("milestone") or "").strip():
        milestone = find_milestone(gh, repo, cfg["milestone"])

    target = None
    target_source = None
    if (cfg.get("target_date") or "").strip():
        target = parse_target_date(cfg["target_date"])
        target_source = "given"
    elif milestone and milestone.get("due_on"):
        target = day_index(milestone["due_on"])
        target_source = "milestone due date"
    if target is not None and target < today:
        warnings.append(f"The target date {day_to_iso(target)} has already passed, so only forecast dates are shown.")
        target = None
        target_source = None

    open_numbers = None
    if cfg.get("remaining") not in (None, ""):
        remaining = parse_remaining(cfg["remaining"])
    elif milestone:
        remaining, open_numbers, open_truncated = count_open(gh, repo, milestone["number"], label, include_prs)
        if open_truncated:
            warnings.append(f"The milestone has more than {LIMITS['open_items']} open items; only that many were counted.")
    else:
        raise UsageError("Give a milestone (title or number) or the number of remaining items.")

    since = today - LIMITS["history_days"]
    history_start = since
    done_days, truncated = fetch_done_days(gh, repo, since, label, include_prs)
    pit_h = pit_horizon_for(target, today)
    pits = None
    calib = None
    if truncated:
        warnings.append(f"The whole past year of closed items could not be read (more than {LIMITS['history_items']} "
                        "listed, or GitHub stopped paging), so the track record was not replayed and the promise "
                        "dates are not corrected.")
        history_start = today - window
        done_days, truncated2 = fetch_done_days(gh, repo, history_start, label, include_prs)
        if truncated2:
            warnings.append("Not every closed item in the sampling window could be read; throughput may be understated.")
    else:
        pits = pit_history(done_days, today, since, window, pit_h)["pits"]
        calib = hindcast(done_days, today, since, window, pit_h)

    result = forecast_completion(done_days, today, remaining, target, window,
                                 pits=pits, pit_horizon_days=pit_h)
    if result.get("ok") and remaining > 0 and not result.get("corrected") and pits is not None:
        warnings.append(f"Only {len(pits)} past forecasts could be replayed ({MIN_PITS} needed), "
                        "so the promise dates are not corrected yet.")

    gate = None
    exit_code = 0
    if fail_below is not None:
        if result.get("ok") and result.get("probability") is not None:
            passed = result["probability"] >= fail_below
            gate = {"failBelow": fail_below, "passed": passed}
            if not passed:
                exit_code = 1
        else:
            warnings.append("fail-below was set, but there is no target date to check, so the gate was skipped.")

    report = {
        "tool": "ship-odds-action",
        "version": __version__,
        "repository": repo,
        "milestone": None if not milestone else {
            "title": milestone.get("title"), "number": milestone.get("number"),
            "url": milestone.get("html_url"), "dueOn": milestone.get("due_on"), "state": milestone.get("state"),
        },
        "label": label,
        "includePullRequests": include_prs,
        "targetSource": target_source,
        "openItems": open_numbers,
        "closedItemsRead": len(done_days),
        "historySince": day_to_iso(history_start),
        "forecast": result,
        "calibration": calib,
        "gate": gate,
        "warnings": warnings,
        "assumptions": (
            f"Assumes the next weeks look like the last {window} days of closed items in this scope, that items "
            "are similar in size, and that no new items are added to the milestone."
            + (" The promise dates also assume this repository's forecasts will miss in the same way they did over "
               f"the past year (learned from {result['corrected']['basedOn']['n']} replayed {pit_h}-day forecasts)."
               if result.get("corrected") else "")
        ),
    }
    return exit_code, report


# ---------------------------------------------------------------------------
# Output
# ---------------------------------------------------------------------------


def _md_escape(text):
    return re.sub(r"([\\`*_\[\]|<>])", r"\\\1", str(text))


def render_markdown(report):
    f = report["forecast"]
    ms = report.get("milestone")
    lines = []
    title = f'milestone "{ms["title"]}"' if ms else f'{f.get("remaining")} remaining items'
    lines.append(f"## Ship Odds: {_md_escape(title)}")
    scope = f"`{report['repository']}`"
    if ms and ms.get("url"):
        scope += f" · [milestone {_md_escape(ms['title'])}]({ms['url']})"
    if report.get("label"):
        scope += f" · label `{_md_escape(report['label'])}`"
    scope += f" · forecast made {f.get('today')} (UTC)"
    lines.append(scope)
    lines.append("")
    if not f.get("ok"):
        lines.append(f"**No forecast:** {f.get('reason')}")
    elif f.get("remaining") == 0:
        lines.append("**Nothing is left to do:** the milestone has no open items.")
    else:
        if f.get("probability") is not None:
            lines.append(f"**Chance that all {f['remaining']} open items are closed by {f['targetDate']}: "
                         f"{pct(f['probability'])}**")
        else:
            lines.append(f"**{f['remaining']} open items.** No target date, so only forecast dates are shown.")
        lines.append(f"_Raw Monte Carlo: {f['runs']:,} simulated futures drawn from the last {f['windowDays']} days "
                     f"({f['finishedInWindow']} items closed, {f['throughputPerWeek']} per week)._")
        lines.append("")
        d = f["dates"]
        lines.append("| | 50% | 85% | 95% |")
        lines.append("|---|---|---|---|")
        lines.append(f"| Forecast dates (raw) | {d['p50'] or 'beyond 10 years'} | {d['p85'] or 'beyond 10 years'} | "
                     f"{d['p95'] or 'beyond 10 years'} |")
        c = f.get("corrected")
        if c:
            cd = c["dates"]
            later = "later than simulated"
            lines.append(f"| **Promise dates** (corrected by this repo's own record) | {cd['p50'] or later} | "
                         f"**{cd['p85'] or later}** | {cd['p95'] or later} |")
            lines.append("")
            b = c["basedOn"]
            line = (f"The promise dates are learned from {b['n']} replayed {c['horizonDays']}-day forecasts on this "
                    f"repository: it landed in the model's slowest 15% in {pct(b['slowTail'])} of them "
                    f"(15% if the model were right).")
            if c.get("probability") is not None:
                line += (f" Corrected chance for the target date: {pct(c['probability'])}, shown for reference: in "
                         f"our pre-registered studies ([GitHub]({STUDY_URL}), [Jira]({JIRA_STUDY_URL})) the "
                         "correction repaired 85% promises but did not make single-date odds more accurate, so the "
                         "headline stays raw.")
            lines.append(line)
        else:
            lines.append("| Promise dates (corrected) | not corrected: too little replayable history | | |")
    cal = report.get("calibration")
    if cal and cal.get("ok"):
        lines.append("")
        lines.append(f"### How often this model has been right here ({cal['horizonDays']}-day forecasts)")
        lines.append("")
        lines.append("| Model said | Came true | 95% interval | Verdict |")
        lines.append("|---|---|---|---|")
        for r in cal["table"]:
            lo, hi = r["interval"]
            lines.append(f"| at least X items with {pct(r['stated'])} | {pct(r['hitRate'])} of {r['n']} | "
                         f"{pct(lo)}-{pct(hi)} | {r['verdict']} |")
        lines.append("")
        lines.append(_md_escape(cal["summary"]))
    if report.get("gate"):
        g = report["gate"]
        lines.append("")
        lines.append(("**Gate passed:** " if g["passed"] else "**Gate failed:** ")
                     + f"chance {pct(f['probability'])} against a minimum of {pct(g['failBelow'])}.")
    for w in report.get("warnings") or []:
        lines.append("")
        lines.append(f"> Note: {_md_escape(w)}")
    lines.append("")
    lines.append(f"<details><summary>Assumptions and method</summary>\n\n{_md_escape(report['assumptions'])} "
                 "Closed issues count on the day they were closed, except those closed as not planned or duplicate"
                 + ("; merged pull requests count on the day they were merged" if report.get("includePullRequests") else "")
                 + ". Days are UTC days. The 85% date is the day by which 85% of simulated futures had finished."
                 "\n\n</details>")
    lines.append("")
    lines.append(f"<sub>[Ship Odds]({REPO_URL}) {report['version']} by MV2 of Munim, Inc., made with AI agents. "
                 "Apache-2.0. Reads issues only; writes nothing.</sub>")
    return "\n".join(lines) + "\n"


def outputs_of(report):
    f = report["forecast"]
    c = f.get("corrected") or {}
    d = f.get("dates") or {}
    cd = c.get("dates") or {}

    def s(v):
        return "" if v is None else str(v)

    return {
        "ok": "true" if f.get("ok") else "false",
        "remaining": s(f.get("remaining")),
        "target-date": s(f.get("targetDate")),
        "probability": s(f.get("probability")),
        "corrected-probability": s(c.get("probability")),
        "date-50": s(d.get("p50")),
        "date-85": s(d.get("p85")),
        "date-95": s(d.get("p95")),
        "promise-date-85": s(cd.get("p85")),
        "promise-date-95": s(cd.get("p95")),
        "gate-passed": "" if not report.get("gate") else ("true" if report["gate"]["passed"] else "false"),
    }


def write_outputs(path, outputs):
    if not path:
        return
    with open(path, "a", encoding="utf-8") as fh:
        for k, v in outputs.items():
            v = str(v).replace("\r", " ").replace("\n", " ")
            fh.write(f"{k}={v}\n")


def _cfg_from_env(env):
    def g(name):
        return (env.get(name) or "").strip()

    return {
        "repo": g("SO_REPOSITORY") or g("GITHUB_REPOSITORY"),
        "milestone": g("SO_MILESTONE") or None,
        "target_date": g("SO_TARGET_DATE") or None,
        "remaining": g("SO_REMAINING") or None,
        "label": g("SO_LABEL") or None,
        "window_days": g("SO_WINDOW_DAYS") or None,
        "include_prs": g("SO_INCLUDE_PRS").lower() in ("true", "1", "yes"),
        "fail_below": g("SO_FAIL_BELOW") or None,
    }


def main(argv=None, env=None, now=None, gh=None, out=None):
    env = os.environ if env is None else env
    out = sys.stdout if out is None else out
    p = argparse.ArgumentParser(
        prog="shipodds",
        description="Will this GitHub milestone ship by its date? Monte Carlo odds from the repo's own closed "
                    "issues, a replay of how often those odds came true, and corrected promise dates.")
    p.add_argument("repo", nargs="?", help="owner/name")
    p.add_argument("--milestone", help="milestone title or number")
    p.add_argument("--date", dest="target_date", help="target date YYYY-MM-DD (default: the milestone's due date)")
    p.add_argument("--remaining", help="number of open items (instead of counting a milestone)")
    p.add_argument("--label", help="only count issues with this label (comma-separated labels must all match)")
    p.add_argument("--window", dest="window_days", help="days of history to sample (14-365, default 90)")
    p.add_argument("--include-prs", action="store_true", help="also count merged pull requests as finished work")
    p.add_argument("--fail-below", help="exit 1 if the chance is below this (0.7 or 70)")
    p.add_argument("--json", action="store_true", help="print the full report as JSON")
    p.add_argument("--github-action", action="store_true", help="read SO_* inputs, write outputs and job summary")
    p.add_argument("--version", action="version", version=f"ship-odds-action {__version__}")
    args = p.parse_args(argv)

    if args.github_action:
        cfg = _cfg_from_env(env)
        token = env.get("SO_TOKEN") or env.get("GITHUB_TOKEN")
    else:
        cfg = {"repo": args.repo, "milestone": args.milestone, "target_date": args.target_date,
               "remaining": args.remaining, "label": args.label, "window_days": args.window_days,
               "include_prs": args.include_prs, "fail_below": args.fail_below}
        token = env.get("GITHUB_TOKEN") or env.get("GH_TOKEN")
    if gh is None:
        gh = GitHub(token=token, api=env.get("GITHUB_API_URL") or "https://api.github.com")
    now = time.time() if now is None else now
    try:
        code, report = run(cfg, gh, now)
    except (UsageError, GitHubError, ValueError) as e:
        if args.github_action:
            print(f"::error title=Ship Odds::{e}", file=out)
        else:
            print(f"shipodds: {e}", file=sys.stderr)
        return 2
    md = render_markdown(report)
    print(json.dumps(report, indent=2) if args.json else md, file=out)
    if args.github_action:
        write_outputs(env.get("GITHUB_OUTPUT"), outputs_of(report))
        summary = env.get("GITHUB_STEP_SUMMARY")
        if summary:
            with open(summary, "a", encoding="utf-8") as fh:
                fh.write(md)
        for w in report["warnings"]:
            print(f"::warning title=Ship Odds::{w}", file=out)
        if code == 1:
            g = report["gate"]
            print(f"::error title=Ship Odds::Chance {pct(report['forecast']['probability'])} is below the "
                  f"minimum {pct(g['failBelow'])}.", file=out)
    return code


if __name__ == "__main__":
    sys.exit(main())
