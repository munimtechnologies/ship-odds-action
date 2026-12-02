#!/usr/bin/env python3
# Pre-registered GitHub study for Ship Odds: analysis and grading.
# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Munim, Inc. Written by AI agents working for MV2 of Munim, Inc.
"""Grade the pre-registered study from the files fetch_github.py wrote.

    python analyze.py --data /out --out /out --today 2026-12-01

Reads <data>/fetch-status.json, <data>/issues/*.json and <data>/milestones/*.json,
replays the Action's model (shipodds.py, unchanged) week by week on each
repository with an out-of-sample self-correction, measures how often dated
milestones had every issue closed by the due date, and writes results.json,
origins.json (every replayed forecast) and RESULTS.md. Predictions P1-P6 are
graded only when the fetch is complete.
"""
from __future__ import annotations

import argparse
import bisect
import json
import os
import sys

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

WINDOW = ("2024-12-01", "2026-11-30")
LEVELS = (0.5, 0.7, 0.85, 0.95)
HORIZONS = (14, 28)
WINDOW_DAYS = 90
STEP_DAYS = 7
RUNS = 2000
SEED = 7
MIN_PITS = 12
MIN_ISSUES = 200
MIN_MS_ISSUES = 5


def counted_days(issues, start_day, end_day):
    """UTC day numbers of finished issues, by the Action's own rule."""
    days = []
    for it in issues:
        if it.get("is_pr") or it.get("state_reason") in ("not_planned", "duplicate"):
            continue
        t = it.get("closed_at")
        if not t:
            continue
        try:
            d = so.day_index(t)
        except ValueError:
            continue
        if start_day <= d < end_day:
            days.append(d)
    return days


def p_at_least(totals, x, runs):
    return (runs - bisect.bisect_left(totals, x)) / runs


def rolling(done_days, start_day, today, horizon, window_days=WINDOW_DAYS, step=STEP_DAYS,
            runs=RUNS, seed=SEED, levels=LEVELS, min_pits=MIN_PITS):
    """Replay the model forward in time; correct each forecast only from earlier, resolved ones."""
    counts = so.daily_counts(done_days, start_day, today)
    rng = so.mulberry32(seed)
    urng = so.mulberry32(seed + 1)
    first_origin = start_day + window_days
    last_origin = today - horizon
    pits = []  # (day the forecast was resolved, PIT)
    origins = []
    t = first_origin
    while t <= last_origin:
        samples = counts[t - window_days - start_day:t - start_day]
        if sum(samples) == 0:
            t += step
            continue
        totals = so.simulate_count(samples, horizon, runs, rng)
        actual = sum(counts[t - start_day:t + horizon - start_day])
        prior = [p for (resolved, p) in pits if resolved <= t]
        g = so.recalibrator(prior) if len(prior) >= min_pits else None
        rec = {"origin": so.day_to_iso(t), "actual": actual, "priorPits": len(prior), "levels": []}
        for lv in levels:
            x = so.quantile(totals, 1 - lv)
            p_raw = p_at_least(totals, x, runs)
            ent = {"level": lv, "x": x, "stated": p_raw, "hit": bool(actual >= x)}
            if g is not None:
                ent["correctedStated"] = so.correct_probability(p_raw, g)
                xc = x
                while xc > 0 and so.correct_probability(p_at_least(totals, xc, runs), g) < lv:
                    xc -= 1
                ent["xCorrected"] = xc
                ent["hitCorrected"] = bool(actual >= xc)
            rec["levels"].append(ent)
        pits.append((t + horizon, so.pit_of(totals, actual, urng())))
        origins.append(rec)
        t += step
    return origins


def _mean(xs):
    xs = [x for x in xs if x is not None]
    return sum(xs) / len(xs) if xs else None


def summarize(origins, levels=LEVELS):
    out = {"origins": len(origins), "levels": {}}
    for lv in levels:
        rows = [e for o in origins for e in o["levels"] if e["level"] == lv]
        n = len(rows)
        hits = sum(1 for e in rows if e["hit"])
        paired = [e for e in rows if "hitCorrected" in e]
        m = len(paired)
        d = {"n": n, "hits": hits, "hitRate": hits / n if n else None,
             "stated": _mean([e["stated"] for e in rows]),
             "wilson": list(so.wilson(hits, n)) if n else None, "paired": m}
        if m:
            d.update({
                "rawHitRatePaired": sum(1 for e in paired if e["hit"]) / m,
                "correctedHitRate": sum(1 for e in paired if e["hitCorrected"]) / m,
                "rawStatedPaired": _mean([e["stated"] for e in paired]),
                "correctedStatedPaired": _mean([e["correctedStated"] for e in paired]),
            })
        out["levels"][str(lv)] = d
    paired_all = [e for o in origins for e in o["levels"] if "correctedStated" in e]
    if paired_all:
        k = len(paired_all)
        out["brier"] = {
            "n": k,
            "raw": sum((e["stated"] - (1.0 if e["hit"] else 0.0)) ** 2 for e in paired_all) / k,
            "corrected": sum((e["correctedStated"] - (1.0 if e["hit"] else 0.0)) ** 2 for e in paired_all) / k,
        }
    else:
        out["brier"] = None
    return out


def grade_milestones(milestones):
    rows = []
    for m in milestones:
        if not m.get("eligible") or not m.get("issues"):
            continue
        issues = [i for i in m["issues"] if not i.get("is_pr")]
        n = len(issues)
        if n < MIN_MS_ISSUES:
            continue
        try:
            due = so.day_index(m["due_on"])
        except (ValueError, KeyError, TypeError):
            continue
        closed = []
        for i in issues:
            if i.get("closed_at"):
                try:
                    closed.append(so.day_index(i["closed_at"]))
                except ValueError:
                    pass
        by_due = sum(1 for d in closed if d <= due)
        by_due7 = sum(1 for d in closed if d <= due + 7)
        by_due30 = sum(1 for d in closed if d <= due + 30)
        ms_closed = None
        if m.get("closed_at"):
            try:
                ms_closed = so.day_index(m["closed_at"])
            except ValueError:
                ms_closed = None
        rows.append({
            "number": m.get("number"), "title": m.get("title"), "due": so.day_to_iso(due),
            "issues": n, "doneByDue": by_due, "shareByDue": by_due / n,
            "allByDue": by_due == n, "allByDue7": by_due7 == n, "allByDue30": by_due30 == n,
            "stillOpen": sum(1 for i in issues if i.get("state") == "open"),
            "milestoneClosedWithin1Day": ms_closed is not None and ms_closed <= due + 1,
        })
    return rows


def grade(results):
    repos = [r for r in results["repos"].values() if r.get("included")]
    h14 = [r["horizons"]["14"] for r in repos]
    h28 = [r["horizons"]["28"] for r in repos]
    g = {"repos": len(repos)}
    if not repos:
        g["gradable"] = False
        return g
    raw85 = _mean([h["levels"]["0.85"]["hitRate"] for h in h14])
    stated85 = _mean([h["levels"]["0.85"]["stated"] for h in h14])
    raw85_28 = _mean([h["levels"]["0.85"]["hitRate"] for h in h28])
    stated85_28 = _mean([h["levels"]["0.85"]["stated"] for h in h28])
    short = sum(1 for h in h14 if h["levels"]["0.85"]["hitRate"] is not None
                and h["levels"]["0.85"]["hitRate"] < h["levels"]["0.85"]["stated"])
    paired = [h for h in h14 if h["levels"]["0.85"]["paired"] > 0]
    corr = _mean([h["levels"]["0.85"]["correctedHitRate"] for h in paired])
    rawp = _mean([h["levels"]["0.85"]["rawHitRatePaired"] for h in paired])
    with_brier = [h for h in h14 if h.get("brier")]
    better = sum(1 for h in with_brier if h["brier"]["corrected"] < h["brier"]["raw"])
    ms_rows = [row for r in repos for row in r.get("milestones", [])]
    ms_rows += [row for r in results["repos"].values() if not r.get("included") for row in r.get("milestones", [])]
    all_by_due = sum(1 for row in ms_rows if row["allByDue"])
    g.update({
        "gradable": True,
        "P1": {"held": raw85 < 0.85, "meanRawHit85_h14": raw85, "meanStated85_h14": stated85},
        "P2": {"held": short > len(h14) / 2, "reposBelowStated": short, "repos": len(h14)},
        "P3": {"held": (stated85_28 - raw85_28) > (stated85 - raw85) if None not in (raw85_28, stated85_28) else None,
               "shortfall_h14": stated85 - raw85,
               "shortfall_h28": (stated85_28 - raw85_28) if None not in (raw85_28, stated85_28) else None},
        "P4": {"held": (abs(corr - 0.85) < abs(rawp - 0.85)) if corr is not None else None,
               "pairedRepos": len(paired), "meanRawHitPaired": rawp, "meanCorrectedHit": corr},
        "P5": {"held": (better < len(with_brier) / 2) if with_brier else None,
               "reposBrierBetter": better, "reposWithBrier": len(with_brier)},
        "P6": {"held": (all_by_due < len(ms_rows) / 2) if ms_rows else None,
               "milestones": len(ms_rows), "allByDue": all_by_due,
               "allByDue7": sum(1 for row in ms_rows if row["allByDue7"]),
               "allByDue30": sum(1 for row in ms_rows if row["allByDue30"]),
               "medianShareByDue": _median([row["shareByDue"] for row in ms_rows])},
    })
    return g


def _median(xs):
    xs = sorted(x for x in xs if x is not None)
    if not xs:
        return None
    n = len(xs)
    return xs[n // 2] if n % 2 else (xs[n // 2 - 1] + xs[n // 2]) / 2


def _pct(x):
    return "-" if x is None else f"{100 * x:.1f}%"


def write_markdown(results, path):
    g = results["grading"]
    lines = ["# Results: throughput Monte Carlo odds and dated milestones on GitHub", "",
             f"Fetch complete: {results['fetchComplete']}. Graded: {g.get('gradable')}. "
             f"Today for the replay: {results['today']}. Model: shipodds.py v0.1.0, "
             f"window {WINDOW_DAYS} days, step {STEP_DAYS} days, {RUNS} runs, seed {SEED}.", ""]
    if g.get("gradable"):
        lines += ["## Predictions", "", "| Prediction | Held | Numbers |", "|---|---|---|"]
        for key in ("P1", "P2", "P3", "P4", "P5", "P6"):
            d = dict(g[key])
            held = d.pop("held")
            nums = ", ".join(f"{k}={round(v, 4) if isinstance(v, float) else v}" for k, v in d.items())
            lines.append(f"| {key} | {held} | {nums} |")
        lines.append("")
    lines += ["## Repositories (14-day horizon, 85% statements)", "",
              "| Repository | Counted issues | Included | Statements | Stated | Came true | Wilson 95% | Paired | Corrected came true | Brier raw | Brier corrected | Dated milestones | All issues done by due |",
              "|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for repo, r in results["repos"].items():
        h = (r.get("horizons") or {}).get("14") or {}
        lv = (h.get("levels") or {}).get("0.85") or {}
        br = h.get("brier") or {}
        ms = r.get("milestones") or []
        wil = lv.get("wilson")
        lines.append("| {} | {} | {} | {} | {} | {} | {} | {} | {} | {} | {} | {} | {} |".format(
            repo, r.get("countedIssues"), r.get("included"), lv.get("n", "-"), _pct(lv.get("stated")),
            _pct(lv.get("hitRate")), f"{_pct(wil[0])} to {_pct(wil[1])}" if wil else "-", lv.get("paired", "-"),
            _pct(lv.get("correctedHitRate")), "-" if not br else f"{br['raw']:.4f}",
            "-" if not br else f"{br['corrected']:.4f}", len(ms), sum(1 for m in ms if m["allByDue"])))
    lines += ["", "Equal-weight means over included repositories are in results.json under grading. "
              "Forecasts overlap in time, so intervals are a guide, not a test.", ""]
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--data", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--today", default="2026-12-01")
    ap.add_argument("--runs", type=int, default=RUNS)
    args = ap.parse_args(argv)
    os.makedirs(args.out, exist_ok=True)
    with open(os.path.join(args.data, "fetch-status.json"), encoding="utf-8") as fh:
        status = json.load(fh)
    today = so.day_index(args.today)
    start_day = so.day_index(WINDOW[0])
    end_day = so.day_index(WINDOW[1]) + 1
    results = {"today": args.today, "window": list(WINDOW), "fetchComplete": bool(status.get("complete")),
               "model": {"windowDays": WINDOW_DAYS, "stepDays": STEP_DAYS, "runs": args.runs, "seed": SEED,
                         "minPits": MIN_PITS, "levels": list(LEVELS), "horizons": list(HORIZONS)},
               "repos": {}}
    all_origins = {}
    for repo, st in status["repos"].items():
        rec = {"status": st["status"], "included": False}
        if st["status"] == "complete":
            slug = repo.replace("/", "__")
            with open(os.path.join(args.data, "issues", slug + ".json"), encoding="utf-8") as fh:
                issues = json.load(fh)["issues"]
            with open(os.path.join(args.data, "milestones", slug + ".json"), encoding="utf-8") as fh:
                milestones = json.load(fh)["milestones"]
            done = counted_days(issues, start_day, end_day)
            rec["countedIssues"] = len(done)
            rec["closedRead"] = len(issues)
            rec["milestones"] = grade_milestones(milestones)
            if len(done) >= MIN_ISSUES:
                rec["included"] = True
                rec["horizons"] = {}
                for h in HORIZONS:
                    origins = rolling(done, start_day, today, h, runs=args.runs)
                    rec["horizons"][str(h)] = summarize(origins)
                    all_origins[f"{repo}:{h}"] = origins
            else:
                rec["excludedWhy"] = f"fewer than {MIN_ISSUES} counted issues"
        results["repos"][repo] = rec
    results["grading"] = grade(results) if results["fetchComplete"] else {"gradable": False,
                                                                           "why": "fetch not complete"}
    results["preliminary"] = grade(results) if not results["fetchComplete"] else None
    with open(os.path.join(args.out, "results.json"), "w", encoding="utf-8") as fh:
        json.dump(results, fh, indent=1)
    with open(os.path.join(args.out, "origins.json"), "w", encoding="utf-8") as fh:
        json.dump(all_origins, fh)
    write_markdown(results, os.path.join(args.out, "RESULTS.md"))
    g = results["grading"] if results["fetchComplete"] else results["preliminary"]
    held = {k: v.get("held") for k, v in g.items() if isinstance(v, dict)} if g.get("gradable") else {}
    print("ANALYZE:", "graded" if results["fetchComplete"] else "preliminary", json.dumps(held))
    return 0


if __name__ == "__main__":
    sys.exit(main())
