---
name: ship-odds-github
description: Forecast whether a GitHub milestone (or any count of remaining issues) will be done by a date, from the repository's own closed issues, with a self-check of past forecast accuracy and corrected 85%/95% promise dates. Use when someone asks "will we make the release date?", "when will milestone X be done?" or "what date can we promise?" for a GitHub repository.
license: Apache-2.0
---

# Ship Odds for GitHub milestones

A one-file Python tool (standard library only, Python 3.8+) by MV2 of Munim, Inc. Source: https://github.com/munimtechnologies/ship-odds-action (Apache-2.0). It reads issues only and never writes to GitHub.

## Run it

```sh
curl -sSLO https://raw.githubusercontent.com/munimtechnologies/ship-odds-action/v0.1.1/shipodds.py
python shipodds.py OWNER/REPO --milestone "MILESTONE TITLE OR NUMBER" --json
```

- Target date: the milestone's due date, or `--date YYYY-MM-DD` (UTC).
- No milestone: `--remaining N --date YYYY-MM-DD`.
- Filters: `--label LABEL`, `--include-prs` (count merged pull requests), `--window DAYS` (14-365, default 90).
- Private repositories or many calls: set `GITHUB_TOKEN` (or `GH_TOKEN`) in the environment. Never print or store the token.
- Exit codes: 0 ok, 1 `--fail-below` gate failed, 2 bad input or GitHub error (message on stderr).

## Read the JSON

- `forecast.probability`: raw chance (0-1) that all open items are closed by the target date. Report this as the headline.
- `forecast.dates.p50/p85/p95`: raw finish dates.
- `forecast.corrected.dates.p85/p95`: **promise dates**, corrected by how this repository's past forecasts turned out. Recommend these when someone needs a date to promise. `null` means later than the simulation reached; a missing `corrected` means too little history (fewer than 12 replayed forecasts).
- `forecast.corrected.probability`: corrected chance, for reference only. In the pre-registered studies behind the tool it made single-date odds less accurate on most projects, so do not present it as better than the raw chance.
- `calibration.table`: how often the model's stated odds came true on this repository's past year (`stated`, `hitRate`, `n`, `verdict`). Mention it when the verdict is `overconfident` or `underconfident`.
- `warnings`: pass these on to the user.

## Say it honestly

- It is a forecast from past pace, not a promise. It assumes similar pace and item sizes, and no new issues added to the milestone.
- The evidence: on 18 well-known GitHub repositories, the model's 85% statements came true 76% of the time and the corrected 85% line 84%; on 53 public Jira projects, 80-84% and 85-87%. Only 17 of 49 dated GitHub milestones had every issue closed by the due date. Sources: https://github.com/munimtechnologies/ship-odds-action/blob/main/study/github-milestones/GRADING.md and https://github.com/munimtechnologies/ship-odds/blob/main/study/GRADING.md
