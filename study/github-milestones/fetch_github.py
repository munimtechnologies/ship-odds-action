#!/usr/bin/env python3
# Pre-registered GitHub study for Ship Odds: data fetch (read-only, no token needed).
# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Munim, Inc. Written by AI agents working for MV2 of Munim, Inc.
"""Fetch the study's data from the public GitHub API.

For every repository in repos.txt, in that order:
  A. every issue closed in WINDOW (search API; date ranges are split so that no
     query exceeds GitHub's 1,000-result cap);
  B. every milestone with a due date in MS_DUE and at least MIN_MS_ISSUES issues,
     with the issues in it (search API by milestone title).

Every raw reply is cached under --cache (one JSON per URL), so a later job can
resume without repeating a request. Search requests are spaced SEARCH_GAP_S
apart (GitHub allows 10 per minute without a token). After --budget-minutes
no new repository is started; fetch-status.json records what is complete.

    python fetch_github.py --repos repos.txt --cache /data/gh-milestones --out /out --budget-minutes 135
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import math
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))

WINDOW = ("2024-12-01", "2026-11-30")  # issues closed in this range (inclusive UTC dates)
MS_DUE = ("2023-12-01", "2026-10-31")  # milestone due dates considered
MAX_ISSUES = 12000  # a repository with more closed issues in the window is skipped
MIN_MS_ISSUES = 5
SEARCH_CAP = 1000
PER_PAGE = 100
SEARCH_GAP_S = 6.5
API = "https://api.github.com"
USER_AGENT = "ship-odds-github-study/0.1 (+https://github.com/munimtechnologies/ship-odds-action)"


def default_transport(url, headers, timeout=60):
    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, dict(resp.headers), resp.read()
    except urllib.error.HTTPError as e:
        return e.code, dict(e.headers), e.read()


class Fetcher:
    """Cached, paced GitHub reader. transport(url, headers) -> (status, headers, body)."""

    def __init__(self, cache, token=None, transport=None, sleep=time.sleep, clock=time.time,
                 search_gap=SEARCH_GAP_S):
        self.cache = cache
        self.token = token or None
        self.transport = transport or default_transport
        self.sleep = sleep
        self.clock = clock
        self.search_gap = search_gap
        self.last_search = None
        self.requests = 0
        self.cache_hits = 0
        os.makedirs(cache, exist_ok=True)

    def _headers(self):
        h = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28",
             "User-Agent": USER_AGENT}
        if self.token:
            h["Authorization"] = f"Bearer {self.token}"
        return h

    def _get(self, url, kind):
        for attempt in range(8):
            if kind == "search" and self.last_search is not None:
                wait = self.last_search + self.search_gap - self.clock()
                if wait > 0:
                    self.sleep(wait)
            self.requests += 1
            try:
                status, hdrs, body = self.transport(url, self._headers())
            except (urllib.error.URLError, OSError):
                self.sleep(10 * (attempt + 1))
                continue
            if kind == "search":
                self.last_search = self.clock()
            lower = {str(k).lower(): str(v) for k, v in (hdrs or {}).items()}
            if status in (403, 429):
                wait = 60.0
                if lower.get("retry-after"):
                    try:
                        wait = float(lower["retry-after"])
                    except ValueError:
                        pass
                elif lower.get("x-ratelimit-remaining") == "0" and lower.get("x-ratelimit-reset"):
                    try:
                        wait = max(5.0, float(lower["x-ratelimit-reset"]) - self.clock() + 2.0)
                    except ValueError:
                        pass
                self.sleep(min(wait, 3600.0))
                continue
            if status >= 500:
                self.sleep(15 * (attempt + 1))
                continue
            return status, lower, body
        raise RuntimeError(f"gave up after 8 attempts: {url}")

    def get_json(self, url, kind):
        key = hashlib.sha1(url.encode("utf-8")).hexdigest()
        path = os.path.join(self.cache, key + ".json")
        if os.path.exists(path):
            with open(path, encoding="utf-8") as fh:
                self.cache_hits += 1
                return json.load(fh)["data"]
        status, _hdrs, body = self._get(url, kind)
        if status != 200:
            raise RuntimeError(f"GitHub returned {status} for {url}: {body[:300]!r}")
        data = json.loads(body.decode("utf-8"))
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump({"url": url, "fetched": self.clock(), "data": data}, fh)
        os.replace(tmp, path)
        return data

    def search(self, query, page):
        q = urllib.parse.urlencode({"q": query, "per_page": PER_PAGE, "page": page})
        return self.get_json(f"{API}/search/issues?{q}", "search")

    def core(self, path, params):
        q = urllib.parse.urlencode(params)
        return self.get_json(f"{API}{path}?{q}", "core")


def _date(s):
    return dt.date.fromisoformat(s)


def slim_issue(it):
    ms = it.get("milestone") or None
    return {
        "number": it.get("number"),
        "state": it.get("state"),
        "created_at": it.get("created_at"),
        "closed_at": it.get("closed_at"),
        "state_reason": it.get("state_reason"),
        "is_pr": "pull_request" in it,
        "milestone": ({"number": ms.get("number"), "title": ms.get("title"), "due_on": ms.get("due_on")}
                      if isinstance(ms, dict) else None),
    }


def _pages(total):
    return max(1, min(SEARCH_CAP // PER_PAGE, int(math.ceil(total / PER_PAGE))))


def closed_issues(f, repo, a, b, log):
    """Raw search items for issues closed in [a, b], splitting ranges over the cap."""
    query = f"repo:{repo} is:issue is:closed closed:{a}..{b}"
    first = f.search(query, 1)
    total = int(first.get("total_count") or 0)
    da, db = _date(a), _date(b)
    if total > SEARCH_CAP and da < db:
        mid = da + (db - da) // 2
        left = closed_issues(f, repo, a, mid.isoformat(), log)
        right = closed_issues(f, repo, (mid + dt.timedelta(days=1)).isoformat(), b, log)
        return left + right
    items = list(first.get("items") or [])
    for page in range(2, _pages(total) + 1):
        items.extend(f.search(query, page).get("items") or [])
    if total > SEARCH_CAP:
        log.append(f"{repo}: {total} issues closed on {a}; only the first {SEARCH_CAP} could be read")
    return items


def fetch_repo_issues(f, repo, log):
    """(slim issues sorted by number, total) or (None, total) when the repository is too large."""
    query = f"repo:{repo} is:issue is:closed closed:{WINDOW[0]}..{WINDOW[1]}"
    first = f.search(query, 1)
    total = int(first.get("total_count") or 0)
    if total > MAX_ISSUES:
        return None, total
    seen = {}
    for it in closed_issues(f, repo, WINDOW[0], WINDOW[1], log):
        n = it.get("number")
        if n is not None and n not in seen:
            seen[n] = slim_issue(it)
    return sorted(seen.values(), key=lambda d: d["number"]), total


def milestone_eligible(m):
    """Pre-registered rule, applied before the milestone's issues are read."""
    due = m.get("due_on")
    if not due:
        return False, "no due date"
    d = str(due)[:10]
    if not (MS_DUE[0] <= d <= MS_DUE[1]):
        return False, "due date outside the window"
    n = int(m.get("open_issues") or 0) + int(m.get("closed_issues") or 0)
    if n < MIN_MS_ISSUES:
        return False, f"fewer than {MIN_MS_ISSUES} items"
    title = str(m.get("title") or "")
    if not title.strip() or '"' in title or "\\" in title:
        return False, "title cannot be searched"
    return True, ""


def fetch_repo_milestones(f, repo, log):
    raw = []
    for page in range(1, 11):
        batch = f.core(f"/repos/{repo}/milestones", {"state": "all", "per_page": PER_PAGE, "page": page})
        if not isinstance(batch, list):
            raise RuntimeError(f"unexpected milestones reply for {repo}")
        raw.extend(batch)
        if len(batch) < PER_PAGE:
            break
    out = []
    for m in raw:
        ok, why = milestone_eligible(m)
        rec = {"number": m.get("number"), "title": m.get("title"), "state": m.get("state"),
               "due_on": m.get("due_on"), "closed_at": m.get("closed_at"),
               "open_issues": m.get("open_issues"), "closed_issues": m.get("closed_issues"),
               "eligible": ok, "why": why, "issues": None, "searchTotal": None}
        if ok:
            query = f'repo:{repo} is:issue milestone:"{m.get("title")}"'
            first = f.search(query, 1)
            total = int(first.get("total_count") or 0)
            rec["searchTotal"] = total
            if total > SEARCH_CAP:
                rec["eligible"], rec["why"] = False, f"more than {SEARCH_CAP} issues"
            elif total < MIN_MS_ISSUES:
                rec["eligible"], rec["why"] = False, f"fewer than {MIN_MS_ISSUES} issues"
            else:
                items = list(first.get("items") or [])
                for page in range(2, _pages(total) + 1):
                    items.extend(f.search(query, page).get("items") or [])
                seen = {}
                for it in items:
                    n = it.get("number")
                    if n is not None and n not in seen:
                        seen[n] = slim_issue(it)
                rec["issues"] = sorted(seen.values(), key=lambda d: d["number"])
        out.append(rec)
    return out


def read_repos(path):
    repos = []
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            s = line.strip()
            if s and not s.startswith("#"):
                repos.append(s)
    return repos


def main(argv=None, transport=None, sleep=time.sleep, clock=time.time, search_gap=SEARCH_GAP_S):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--repos", default=os.path.join(HERE, "repos.txt"))
    ap.add_argument("--cache", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--budget-minutes", type=float, default=135.0)
    args = ap.parse_args(argv)

    repos = read_repos(args.repos)
    f = Fetcher(args.cache, token=os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN"),
                transport=transport, sleep=sleep, clock=clock, search_gap=search_gap)
    issues_dir = os.path.join(args.out, "issues")
    ms_dir = os.path.join(args.out, "milestones")
    os.makedirs(issues_dir, exist_ok=True)
    os.makedirs(ms_dir, exist_ok=True)
    started = clock()
    status = {"window": list(WINDOW), "milestoneDue": list(MS_DUE), "maxIssues": MAX_ISSUES,
              "minMilestoneIssues": MIN_MS_ISSUES, "repos": {}, "log": []}
    for repo in repos:
        slug = repo.replace("/", "__")
        elapsed_min = (clock() - started) / 60.0
        if elapsed_min > args.budget_minutes:
            rec = {"status": "not_started", "reason": f"budget of {args.budget_minutes} minutes used"}
        else:
            try:
                issues, total = fetch_repo_issues(f, repo, status["log"])
                if issues is None:
                    rec = {"status": "too_large", "closedTotal": total}
                else:
                    milestones = fetch_repo_milestones(f, repo, status["log"])
                    with open(os.path.join(issues_dir, slug + ".json"), "w", encoding="utf-8") as fh:
                        json.dump({"repo": repo, "window": list(WINDOW), "closedTotal": total, "issues": issues}, fh)
                    with open(os.path.join(ms_dir, slug + ".json"), "w", encoding="utf-8") as fh:
                        json.dump({"repo": repo, "milestones": milestones}, fh)
                    rec = {"status": "complete", "closedTotal": total, "closedRead": len(issues),
                           "milestones": len(milestones),
                           "eligibleMilestones": sum(1 for m in milestones if m["eligible"])}
            except Exception as e:  # noqa: BLE001 - record and go on to the next repository
                rec = {"status": "failed", "error": repr(e)}
        rec["requestsSoFar"] = f.requests
        rec["minutesSoFar"] = round((clock() - started) / 60.0, 1)
        status["repos"][repo] = rec
        print(json.dumps({"repo": repo, **rec}), flush=True)
    status["requests"] = f.requests
    status["cacheHits"] = f.cache_hits
    status["minutes"] = round((clock() - started) / 60.0, 1)
    status["complete"] = all(r["status"] in ("complete", "too_large") for r in status["repos"].values())
    with open(os.path.join(args.out, "fetch-status.json"), "w", encoding="utf-8") as fh:
        json.dump(status, fh, indent=1)
    counts = {}
    for r in status["repos"].values():
        counts[r["status"]] = counts.get(r["status"], 0) + 1
    print("FETCH:", "complete" if status["complete"] else "partial", json.dumps(counts),
          f"requests={f.requests} cacheHits={f.cache_hits} minutes={status['minutes']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
