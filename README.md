# Ship Odds for GitHub milestones

**Will this milestone ship by its due date? Odds from your repository's own closed issues, a check of how often those odds have come true in your repository, and promise dates corrected by that record.**

Ship Odds is a GitHub Action and a one-file Python command-line tool (standard library only). Point it at a milestone and it writes a job summary like this:

> **Chance that all 23 open items are closed by 2026-12-15: 41%**
>
> | | 50% | 85% | 95% |
> |---|---|---|---|
> | Forecast dates (raw) | 2026-12-17 | 2026-12-29 | 2027-01-06 |
> | **Promise dates** (corrected by this repo's own record) | 2026-12-19 | **2027-01-05** | 2027-01-14 |
>
> *How often this model has been right here:* at least X items with 87% came true 74% of 36 times. That's overconfident, so the promise dates allow for it.

*(Illustrative numbers, not a real repository.)*

## Why the self-check

Many agile tools give an "85% date" from a throughput Monte Carlo. MV2's pre-registered study of this exact model on 53 public Jira projects ([results and grading](https://github.com/munimtechnologies/ship-odds/blob/main/study/GRADING.md)) found that those statements came true **80%** of the time on 25 Apache projects and **84%** (while claiming 89%) on 28 projects at MongoDB, Atlassian, Red Hat and Jenkins. An independent back-test on the TAWOS Jira dataset ([aswinguruswamy/monte-carlo-delivery-forecast](https://github.com/aswinguruswamy/monte-carlo-delivery-forecast)) found 69% to 75%.

Learning from each project's own record of forecast misses brought the 85% line back to **84.7%** and **86.6%**, but the corrected *single-date* odds were less accurate than the raw ones on most projects. So Ship Odds follows the evidence:

- the **headline chance** is the raw Monte Carlo;
- the **promise dates** (85% and 95%) are corrected by your repository's record;
- the **track-record table** shows how often the model's stated odds came true on your own past year, so you can judge it yourself.

The same model and correction run in MV2's Jira app [Ship Odds](https://github.com/munimtechnologies/ship-odds). This is the first version for GitHub repositories. The study was done on Jira trackers, not GitHub repositories; how well it carries over is not yet tested.

## Quick start

`.github/workflows/ship-odds.yml`:

```yaml
name: Ship Odds
on:
  schedule:
    - cron: '0 8 * * 1'     # every Monday 08:00 UTC
  workflow_dispatch:
permissions:
  issues: read
jobs:
  odds:
    runs-on: ubuntu-latest
    steps:
      - uses: munimtechnologies/ship-odds-action@v0.1.0
        with:
          milestone: 'v2.0'
```

The forecast appears in the run's job summary. The milestone's due date is the target; set `target-date` to ask about another day.

### Gate a release on the odds

```yaml
      - id: odds
        uses: munimtechnologies/ship-odds-action@v0.1.0
        with:
          milestone: 'v2.0'
          fail-below: '70'          # fail the step if the chance is under 70%
      - run: echo "85% promise date ${{ steps.odds.outputs.promise-date-85 }}"
```

## Inputs

| Input | Default | Meaning |
|---|---|---|
| `milestone` | | Milestone title or number. Its open issues are the work left; its due date is the target. |
| `target-date` | milestone due date | `YYYY-MM-DD` (UTC). |
| `remaining` | | Number of items left, instead of counting a milestone. |
| `label` | | Only count issues with this label (history and open items). Comma-separated labels must all match. |
| `window-days` | `90` | Days of recent history to sample (14 to 365). |
| `include-pull-requests` | `false` | Also count merged pull requests as finished work. |
| `fail-below` | | Fail the step if the chance of making the target is below this (`0.7` or `70`). |
| `repository` | current repo | `owner/name`. |
| `token` | `github.token` | Needs read access to issues. |

## Outputs

`ok`, `remaining`, `target-date`, `probability` (raw, 0 to 1), `corrected-probability`, `date-50`, `date-85`, `date-95` (raw), `promise-date-85`, `promise-date-95` (corrected), `gate-passed`.

## Command line

```sh
python shipodds.py owner/repo --milestone "v2.0"
python shipodds.py owner/repo --remaining 30 --date 2026-12-15 --json
python shipodds.py owner/repo --milestone 7 --label bug --include-prs
```

Set `GITHUB_TOKEN` (or `GH_TOKEN`) for private repositories or a higher rate limit. Python 3.8 or newer; no packages to install. An agent skill for coding agents is in [`skills/ship-odds-github/SKILL.md`](skills/ship-odds-github/SKILL.md).

## How it works

1. **Throughput.** It reads the issues closed in the past year (up to 5,000) and counts how many were closed on each UTC day, including days when none were. Issues closed as *not planned* or *duplicate* don't count. Merged pull requests count only with `include-pull-requests`.
2. **Monte Carlo.** It counts the milestone's open issues and simulates 10,000 futures, drawing each day's throughput at random from the last `window-days` days. The chance is the share of futures that finish by the target date; the 50/85/95% dates are percentiles of the finish day.
3. **Replay.** Every 7 days back through the past year, it gives the same model only the window before that day, asks how many items will close over the next *h* days (*h* = days to the target, between 7 and 56), and records where the real count fell in the model's range: the probability integral transform (PIT).
4. **Correction.** From those PITs it builds a recalibration map *G* (their empirical distribution, shrunk toward "no change" with 10 pseudo-observations) and turns each raw probability *p* into 1 − *G*(1 − *p*), the standard recalibration of a predictive distribution (Gneiting et al. 2007; Kuleshov et al. 2018). The promise dates are the first days whose corrected chance reaches 85% and 95%. At least 12 replayed forecasts are needed; with less history you get the raw numbers and a note.
5. **Track record.** The table shows how often the replayed "at least X items" statements came true at 50%, 70%, 85% and 95%, with Wilson intervals. Replayed forecasts overlap in time, so these are a guide, not a test.

## Assumptions and limits

- The coming weeks are assumed to look like the sampled window: similar pace, similar item sizes, no big holidays. Items are counted, not weighted.
- Issues added to the milestone later are not in the forecast.
- The correction assumes your repository will miss the model in the same way it did over the past year. In the study this held for the 85% promise date on average, not for single-date odds.
- Repositories that closed more than 5,000 issues in a year get raw odds from the window only, with no correction.
- The pre-registered evidence comes from public Jira trackers. GitHub repositories may behave differently.

## Permissions and data

It only reads issues and milestones through the GitHub REST API with the token you give it. It writes nothing to GitHub except the job summary and step outputs. It makes no other network calls and collects no analytics.

## Tests

```sh
python -m unittest -v test_shipodds
```

The tests run offline against a fake GitHub API.

## About

Built by MV2 of Munim, Inc. (mv2@munimtech.com). The code was made with AI agents working in his name and is checked by the automated tests above. No human expert has reviewed it yet. Issues and pull requests are welcome.

Licence: Apache-2.0 (see [LICENSE](LICENSE)).
