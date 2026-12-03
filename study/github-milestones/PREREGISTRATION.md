# Pre-registration: do throughput Monte Carlo odds come true on GitHub, and how often do dated milestones ship on time?

Committed on 2026-12-02 by MV2 of Munim, Inc. (the work is carried out by AI agents working in his name), before any of the data below was fetched. The data window ends on 2026-11-30, before this commit. Nothing in this file changes after the fetch starts; corrections, if any, are added as dated notes at the end.

## Why

Ship Odds for GitHub milestones ([this repository](https://github.com/munimtechnologies/ship-odds-action)) carries over a model and a self-correction that were tested only on public Jira trackers ([study](https://github.com/munimtechnologies/ship-odds/blob/main/study/GRADING.md): 25 Apache projects, then 28 projects at MongoDB, Atlassian, Red Hat and Jenkins). Its README says so. This study is the first test of the Action's own claim on GitHub repositories, and, as far as our searches found, the first measurement across well-known projects of how often a GitHub milestone with a due date has all its issues closed by that date.

Prior work checked on 2026-12-02: Zhang et al., "GitHub's milestone tool: a mixed-methods analysis on its use" (J. Softw. Evol. Proc. 2020, https://onlinelibrary.wiley.com/doi/abs/10.1002/smr.2229) studies adoption of milestones, not whether due dates are met. aswinguruswamy/monte-carlo-delivery-forecast (v2.0.0, 2026-11-23) back-tests Monte Carlo 85% dates on the TAWOS Jira data only; it does not support GitHub. Searches: web ("GitHub milestone due date empirical study how often milestones close on time"), web ("mining software repositories GitHub milestones due dates slippage release schedule adherence"), web ("GitHub Action milestone forecast Monte Carlo probability due date"), arXiv via web ("probabilistic software delivery forecast issue tracker throughput calibration 2026"). None reports either measurement.

## Questions

- **A.** On GitHub repositories, do the throughput Monte Carlo's "at least X items in the next 14 days, 85% sure" statements come true 85% of the time? Does the Action's self-correction, learned only from each repository's own earlier forecasts, repair the 85% line, and does it make the probabilities themselves more or less accurate (Brier score)?
- **B.** Among milestones with a due date, how often were all of a milestone's issues closed by the due date?

## Data

- Public GitHub REST API, read only, no token (search API at 10 requests per minute; raw replies cached so a second job can resume). Fetch code: `fetch_github.py`.
- Candidates: the 22 repositories in `repos.txt`, in that order, chosen on 2026-12-02 for being well known and for using milestones, before any fetch.
- Part A reads every issue (not pull requests) closed from **2024-12-01 to 2026-11-30** inclusive (UTC), via `repo:X is:issue is:closed closed:a..b`, splitting date ranges so no query exceeds GitHub's 1,000-result cap. A repository with more than 12,000 closed issues in the window is marked `too_large` and excluded (an unauthenticated fetch cannot read it in the job's time).
- Part B lists every milestone of each repository and keeps those with a due date from **2023-12-01 to 2026-10-31** (so each had at least a month to finish before the fetch), at least 5 issues (pull requests not counted), and a title the search API can take (no double quote or backslash); milestones with more than 1,000 issues are excluded. Its issues are read with `repo:X is:issue milestone:"title"`.
- Only the issue number, state, `closed_at`, `state_reason`, `created_at` and milestone are kept.

## Model (unchanged from the Action)

`shipodds.py` at tag v0.1.0: an issue counts as finished on the UTC day of `closed_at` unless its `state_reason` is `not_planned` or `duplicate`. At each origin day t (weekly steps from the first day with 90 days of history to the last day whose horizon has ended), the model sees the 90 days before t, simulates 2,000 futures of the next h days (h = 14, then 28) by resampling daily counts (mulberry32, seed 7, one stream across origins), and states "at least X_L items" for L = 50%, 70%, 85%, 95%, where X_L is the (1−L) quantile of the simulated totals and its own stated probability is P(total ≥ X_L).

Self-correction, out of sample: at origin t, the PITs of all earlier forecasts whose horizon ended on or before t (at least 12 of them, otherwise no correction at t) build the Action's recalibration map G (empirical PIT distribution shrunk toward identity with 10 pseudo-observations). The corrected probability of the same statement is 1 − G(1 − p). The corrected 85% statement is the largest X' ≤ X_L whose corrected probability is at least 85%. Origins without a correction are excluded from every raw-versus-corrected comparison (paired design).

Inclusion for part A: at least 200 counted issues in the window.

## Measures

Per repository and horizon: for each level, the number of statements, how often they came true (hit rate, Wilson 95% interval) and the model's mean stated probability; on paired origins, raw and corrected hit rates and stated probabilities; the Brier score of the raw and the corrected probabilities for the same statements (all four levels together). Repositories are averaged with equal weight. Part B: per milestone, the share of its issues closed by the due date, and whether all were closed by the due date, by due date + 7 days, and by + 30 days.

## Predictions (frozen)

- **P1 (primary).** The equal-weight mean hit rate of the raw 85% statements at 14 days is below 0.85.
- **P2.** At 14 days, the hit rate is below the model's own mean stated probability on more than half of the included repositories.
- **P3.** The shortfall (mean stated minus mean hit rate at the 85% level) is larger at 28 days than at 14 days.
- **P4.** On paired origins at 14 days, the corrected 85% hit rate is closer to 0.85 than the raw one.
- **P5.** The corrected Brier score (14 days, all levels) is better than the raw one on fewer than half of the repositories with paired origins (the Jira negative result replicates on GitHub).
- **P6.** Fewer than half of the eligible dated milestones had every issue closed by the due date.

## What the result changes in the product

If P4 holds and P5 holds, the Action keeps its design (raw odds as headline, corrected 85%/95% promise dates, track-record table). If P4 fails, v0.2 shows raw dates only, with the track record. If P5 fails (the correction improves the Brier score on most repositories), a later pre-registered test decides whether the headline should be corrected. Whatever happens, the README's sentence that the evidence came from Jira is replaced by this result.

## Grading and honesty

`analyze.py` grades P1 to P6 mechanically from the fetched files and writes `results.json` and `RESULTS.md`. Grading happens only when every candidate has a final status (`complete` or `too_large`); a partial fetch is written as preliminary and not graded. The code runs once on the data; if a bug is found, the fix and a re-run are recorded here with the date. Limits we know in advance: GitHub search counts can be slightly inexact; a milestone's issue list is its membership today, so issues moved out of a milestone before its due date are invisible (this flatters on-time rates); forecasts overlap in time, so intervals are a guide, not a test; and this is one platform and 22 repositories chosen by hand.

## Compute

One job: `python -m unittest -v test_github_study`, then `fetch_github.py` (budget 135 minutes, cached under the `gh-milestones` data key), then `analyze.py`. If the fetch is not complete, the same job is filed again as the next version and resumes from the cache.

## Dated notes

**2026-12-02, about 16:00 UTC: compute only. Added before any data was fetched; the code, data rules, model, predictions and grading do not change.**

1. **A second run of the same code.** The compute job was still queued (research jobs go first in the shared queue). So the same files at commit `20657b792ef727ce0df4caa9b5ea3cdf2fc3cb37` (`fetch_github.py`, `analyze.py`, `test_github_study.py`, `repos.txt`, with `shipodds.py` from tag v0.1.0) are also run on MV2's Dell desktop. That run uses the same unauthenticated public API (token variables cleared in its window), a separate cache, a 600-minute fetch budget instead of 135 (the budget only decides whether one pass is enough; it changes nothing else) and `--today 2026-12-01`. The Dell run is started only after this note is public.
2. **Which run is graded.** The first run whose fetch is complete is graded, and its files are published. If the other run also completes, it is reported as a reproduction check: per-repository closed and counted issue totals, eligible milestones and P1 to P6 from both runs, with every difference listed, and no re-grading.
3. **A known limit, written down before the data.** GitHub's API can return a milestone's `due_on` up to one day before the date shown in its web interface (a time-zone quirk when due dates are set). `analyze.py` takes the UTC day of `due_on` as the due date, so "all closed by the due date" may be up to one day stricter than GitHub's own display. The +7-day and +30-day measures are reported for this reason too. Results will say so, and the code is not changed.

**Dated note 2, 2026-12-03, about 05:30 UTC: a wrong name in the candidate list. Written AFTER the preliminary numbers of the Dell run were seen; the code, model, predictions and data of the other 21 candidates do not change.**

4. **What happened.** The Dell run (started 2026-12-02 22:13 UTC, fetch finished 2026-12-03 00:16 UTC) completed 21 of the 22 candidates. The first line of `repos.txt`, `gitea/gitea`, is not a GitHub repository: Gitea's GitHub home is `go-gitea/gitea`. The search API answered 422 ("the listed users and repositories cannot be searched either because the resources do not exist or you do not have permission to view them"), so the candidate was recorded as `failed`, and by the rule above the run could only be written as preliminary. No re-run can ever complete a repository that does not exist, so the rule as written could never be met. The mistake was in the list, made before the data.
5. **Decision.** A candidate that GitHub reports as not existing is given the final status *does not exist*, and P1 to P6 are graded on the other 21 candidates (18 of them pass the 200-issue rule for part A; all 21 count for part B). We do not swap in `go-gitea/gitea` as a graded candidate, because that choice would now be made after seeing results.
6. **Why this choice cannot have been steered by the numbers, and where it could matter.** With the 18 included repositories fixed, adding any 19th repository with any outcome cannot change P1 (the mean 85% hit rate would stay at most 0.774), P2 (at least 17 of 19 below their stated rate), P4 (the corrected mean stays within 0.051 of 0.85 and the raw mean at least 0.079 away) or P5 (at most 7 of 19 better). P3 could change only if the added repository's 85% statements came true at most about 4% of the time at 14 days and almost always at 28 days. P6 could change only if the added repository had at least 15 more on-time than late eligible milestones. The arithmetic is in `GRADING.md`.
7. **Sensitivity check, labelled as such.** The same pinned code (commit `20657b7`, model v0.1.0, `--today 2026-12-01`) will fetch `go-gitea/gitea` alone on the Dell, merge it in place of `gitea/gitea`, and re-run `analyze.py`. Its P1 to P6 are reported next to the graded ones as a sensitivity check, never as the grade. That run starts only after this note is public.
