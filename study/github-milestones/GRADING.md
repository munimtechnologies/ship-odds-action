# Grading: throughput Monte Carlo odds and dated milestones on GitHub

Graded on 2026-12-03 by AI agents working for MV2 of Munim, Inc., under the pre-registration in [`PREREGISTRATION.md`](PREREGISTRATION.md) (frozen 2026-12-02 before any fetch) and its dated note 2 (written after the preliminary numbers were seen; read it first). No human expert has checked this grading yet.

**Data:** the Dell run of the pinned code (commit `20657b7`, model `shipodds.py` v0.1.0, `--today 2026-12-01`), fetch 2026-12-02 22:14 to 2026-12-03 00:16 UTC, 894 public API requests, no token. Files: [`results/results.json`](results/results.json), [`results/RESULTS.md`](results/RESULTS.md), [`results/fetch-status.json`](results/fetch-status.json), [`results/origins.json`](results/origins.json) (every replayed forecast), [`results/milestones/`](results/milestones/) (every milestone and the issues of the eligible ones). The files say `Graded: False` because `analyze.py` treats the non-existent `gitea/gitea` as unfinished; the numbers below are its `preliminary` block, unchanged, graded under dated note 2.

**Candidates:** 22 listed. `gitea/gitea` does not exist on GitHub (dated note 2). 21 fetched completely; 3 had fewer than 200 counted issues (OpenRefine/OpenRefine 168, pallets/flask 40, pallets/click 171) and are excluded from part A only. **Part A: 18 repositories. Part B: 49 eligible dated milestones in 10 repositories.**

## Predictions

| | Prediction | Result | Held |
|---|---|---|---|
| P1 (primary) | Mean raw 85% hit rate at 14 days < 0.85 | **0.762** (mean stated 0.870) | yes |
| P2 | Hit rate below stated on more than half of repositories | **17 of 18** | yes |
| P3 | Shortfall larger at 28 days than at 14 | **0.162** vs 0.108 | yes |
| P4 | Corrected 85% hit rate closer to 0.85 than raw (paired origins) | corrected **0.844** vs raw 0.758 (18 repositories, 77 paired origins each) | yes |
| P5 | Corrected Brier better on fewer than half | **6 of 18** | yes |
| P6 | Fewer than half of dated milestones had every issue closed by the due date | **17 of 49** (35%); 25 by due + 7 days (51%); 33 by + 30 days (67%); median share closed by the due date 0.957 | yes |

All six predictions held. The Jira results replicate on GitHub: the raw 85% statements are too optimistic (here by 10.8 points, against 5.5 on the 28 Jira projects: 83.6% came true while 89.1% was stated), the self-correction repairs the 85% line, and it does not make the probabilities themselves more accurate on most repositories.

## Per repository (14 days, 85% statements)

| Repository | Stated | Came true | Corrected (paired) | Brier raw | Brier corrected |
|---|---|---|---|---|---|
| nextcloud/server | 86.9% | 81.1% | 84.4% | 0.1835 | 0.1874 |
| WordPress/gutenberg | 85.7% | 75.6% | 79.2% | 0.2134 | 0.2167 |
| woocommerce/woocommerce | 85.7% | 65.6% | 80.5% | 0.2447 | 0.2307 |
| jellyfin/jellyfin | 87.1% | 66.7% | 70.1% | 0.2597 | 0.2431 |
| pandas-dev/pandas | 86.0% | 80.0% | 79.2% | 0.1928 | 0.2003 |
| matplotlib/matplotlib | 87.8% | 75.6% | 83.1% | 0.1930 | 0.1939 |
| scikit-learn/scikit-learn | 87.1% | 81.1% | 80.5% | 0.1721 | 0.1784 |
| numpy/numpy | 87.4% | 84.4% | 88.3% | 0.1603 | 0.1646 |
| scipy/scipy | 87.2% | 83.3% | 90.9% | 0.1461 | 0.1550 |
| mastodon/mastodon | 87.2% | 78.9% | 81.8% | 0.2128 | 0.2117 |
| keycloak/keycloak | 85.5% | 82.2% | 88.3% | 0.1669 | 0.1730 |
| prometheus/prometheus | 87.8% | 90.0% | 88.3% | 0.1473 | 0.1505 |
| qgis/QGIS | 86.7% | 63.3% | 80.5% | 0.2581 | 0.2339 |
| zulip/zulip | 86.8% | 67.8% | 89.6% | 0.2307 | 0.2142 |
| element-hq/element-web | 86.8% | 84.4% | 88.3% | 0.1546 | 0.1616 |
| spyder-ide/spyder | 87.7% | 60.0% | 89.6% | 0.2655 | 0.2254 |
| jupyterlab/jupyterlab | 87.5% | 74.4% | 85.7% | 0.2035 | 0.2036 |
| sympy/sympy | 88.4% | 76.7% | 90.9% | 0.1935 | 0.1972 |

90 weekly origins per repository (77 with a correction). Only prometheus/prometheus came true more often than stated. The correction improved the Brier score on six repositories, mostly those where the raw model was furthest off (woocommerce, jellyfin, qgis, zulip, spyder, mastodon), and made it slightly worse on the other 12.

## Dated milestones (part B)

| Repository | Eligible milestones | All issues closed by the due date |
|---|---|---|
| pallets/click | 12 | 5 |
| keycloak/keycloak | 11 | 5 |
| nextcloud/server | 10 | 3 |
| scikit-learn/scikit-learn | 4 | 1 |
| pandas-dev/pandas | 3 | 1 |
| jupyterlab/jupyterlab | 3 | 0 |
| scipy/scipy | 2 | 0 |
| OpenRefine/OpenRefine | 2 | 1 |
| matplotlib/matplotlib | 1 | 1 |
| numpy/numpy | 1 | 0 |
| **Total** | **49** | **17 (35%)** |

Late milestones were usually late by a little: the median milestone had 95.7% of its issues closed by the due date, and half of all milestones were complete within a week of it. Eleven of the 21 repositories had no eligible dated milestone at all (no due dates, or fewer than 5 issues).

## Robustness to the missing candidate (dated note 2)

The 18 included repositories give these sums: 85% hit rates 13.711 (mean 0.7617), paired raw 13.649 (0.7583), paired corrected 15.195 (0.8442), shortfall at 14 days 1.941 and at 28 days 2.919. Adding a 19th repository with hit rate h, raw r, corrected c (each between 0 and 1):

- P1: mean ≤ (13.711 + 1) / 19 = 0.774 < 0.85. Cannot change.
- P2: at least 17 of 19 > 9.5. Cannot change.
- P3: fails only if its 14-day shortfall exceeded its 28-day shortfall by at least 2.919 − 1.941 = 0.978, which needs its 85% statements to come true at most about 4% of the time at 14 days and almost always at 28 days.
- P4: corrected mean between 0.800 and 0.852 (within 0.051 of 0.85); raw mean at most 0.771 (at least 0.079 from 0.85). Cannot change.
- P5: at most 7 of 19 < 9.5. Cannot change.
- P6: with n more eligible milestones of which a were on time, P6 fails only if 17 + a ≥ (49 + n) / 2, that is, if on-time milestones outnumber late ones by at least 15.

The sensitivity run with `go-gitea/gitea` (dated note 2, item 7) will be reported here when it has run.

## Limits

- Milestone membership is read today; issues moved out of a milestone before its due date are invisible, so on-time rates are, if anything, flattered. The due date is the UTC day of `due_on`, which can be one day stricter than GitHub's web display (pre-registered note 3); the +7-day figure covers that.
- Forecasts are weekly with 14- and 28-day horizons, so neighbouring forecasts overlap; per-repository intervals are a guide, not a test.
- 22 well-known open-source repositories chosen by hand; one of them was mis-named. Companies' private repositories may behave differently.
- The work was carried out with AI agents working for MV2; no human expert has reviewed it.
