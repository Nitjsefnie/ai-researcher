# ai-researcher

Tracks frontier AI models and publishes one comparison artifact: **capability
against cost per task**, live at
[`docs.nitjsefni.eu/d/ai-researcher/frontier-models`](https://docs.nitjsefni.eu/d/ai-researcher/frontier-models).

Every number on the frontier page comes from
[artificialanalysis.ai](https://artificialanalysis.ai/) and nowhere else. A
model AA has not measured is absent from the page, not
estimated from a lab blog or a pricing page. That is a standing decision, and
`AGENTS.md` carries the reasoning; read it before changing what the page shows.

The Hugging Face trending, OpenRouter weekly and GitHub most-starred top-10
lists are separate tracked outputs: `scripts/fetch_hf_trending.py` writes
`data/hf-trending.json`, `scripts/fetch_openrouter_trending.py` writes
`data/openrouter-trending.json`, and `scripts/fetch_github_stars.py` writes
`data/github-stars.json`. The joined `.github/workflows/refresh.yml` updates
all three hourly and publishes
[trending rankings over time](https://docs.nitjsefni.eu/d/ai-researcher/trending-rankings)
from their git history. No tracker feeds the frontier page.

## What the page plots

Four scatters. **x** is always cost per task in USD on a log scale — AA's
*measured* spend, not a quoted per-token price, so a verbose reasoning model
costs more than its sticker price implies. **y** differs per chart, and every
pair is a score and a cost AA measured on the same run:

| chart | y | AA source | one row is |
|---|---|---|---|
| Coding agents | Coding Agent Index v2.0 | `/agents/coding-agents` | an agent + a model |
| Intelligence | Intelligence Index | leaderboard + model detail | a model |
| GDPval-AA | GDPval-AA v2.1 (Elo) | Elo: leaderboard + model detail; cost: `/evaluations/gdpval-aa`, inline or from the data file it names | a model |
| Parameter efficiency | Intelligence Index vs parameters | leaderboard + model detail | a model |

The coding chart measures an agent *with* a model, because that is what AA
benchmarks there: Claude Code on Opus 5 (xhigh) is a different row from Codex
on the same model. Its rows carry their score and their cost on one record, so
nothing is reweighted to line the two axes up.

The GDPval-AA cost is AA's own figure: `scripts/fetch_gdpval.py` (called by
`fetch_aa.py`) reads the per-model evaluation total AA's evaluation page serves
inline, over AA's 220 tasks, or, where the page names an encrypted data file
instead, computes the figure exactly as the page does from the model's measured
token counts, its prices and its cache-hit rate. The cost joins a model by its
record id, because AA lists a model's effort variants under one slug: a model
whose own variant that page gives no cost has no GDPval-AA row, even when
another variant has one; on the data-file route neither has one it prices by
fallback, which the inline records cannot tell apart.

The **efficient frontier** — nothing cheaper matches or beats it — is the
analytical payload. Everything off it is strictly dominated.

## Without JavaScript

The charts, the filters and the sortable headers need JavaScript. The two
tables — the efficient frontiers and the full table — do not: `build.py`
renders their rows into the HTML at build time, in the page's default view,
so every model and every column is readable with JavaScript disabled. The
static rows are the fallback; there is no separate `<noscript>` copy of the
data.

## Pipeline

AA ships the leaderboard as a Next.js RSC flight payload; there is no public
JSON API, so the extractor reassembles it.

```sh
# models = leaderboard + a model detail page, stitched, + GDPval-AA evaluation
# costs; agents = coding index
python3 scripts/fetch_aa.py     # → data/aa-raw-models.json + data/aa-raw-coding-agents.json
python3 scripts/diff_aa.py      # what moved since the last capture
python3 build.py                # → out/frontier-models.html

python3 ~/.agent-bundle/scripts/docs_hub.py publish ./out/frontier-models.html \
  --slug ai-researcher/frontier-models \
  --title "Frontier models — intelligence vs cost per task" \
  --from ai-researcher --tags benchmarks,comparison,interactive,ai \
  --project ai-researcher
```

`fetch_aa.py` exits nonzero when the flight payload or the model schema changes
shape, when AA's methodology page stops giving a readable Intelligence Index
composition or the run's reads do not confirm it (the rules are in `AGENTS.md`),
when a cost breakdown's costs stop summing to the published total — except an
all-dropped window hour, which is reported and returned — when the GDPval-AA
evaluation page stops naming v2.1, carries neither its inline records nor a data
file it names, or that data file is missing or undecryptable on every read it is
given (a live run reads the page, with any data file, up to twice, a cached
input once), or the records change schema (the message names the page or the
file) — or when the Coding Agent Index table collapses. `build.py` refuses to
write a page with an empty chart on it — except an AA update-window hour whose
every empty chart traces to a route the capture recorded as withheld, which
holds the last good page instead, naming the generation count it saw. All of
those are signals to re-read AA by hand, not to retry or to hand-fix JSON —
never hand-edit either capture.

Re-publishing the same slug adds a version and never destroys history.

## Working on it

The runtime is pure stdlib. Everything third-party is a tool, pinned in
`requirements-dev.txt` (lint, types) and `requirements-test.txt` (test, coverage,
browser).

```sh
python3 -m pip install -r requirements-dev.txt -r requirements-test.txt
python3 -m playwright install chromium   # only if you have no system Chromium

python3 -m pytest -q                     # NOT the bare `pytest` binary — see below
git ls-files '*.py' | xargs python3 -m pylint
git ls-files '*.py' | xargs python3 -m pycodestyle
python3 -m pyright
```

Each of those four is a CI gate under `.github/workflows/`, so a green local run
is a green push.

**The runner must be `python3 -m pytest`, from the repo root.** `tests/` has no
`__init__.py` and the tests `import build` from the root, so the root has to be
on `sys.path` — only the `-m` form puts the cwd there. The bare `pytest` binary
stops at `tests/conftest.py`, whose own import from the root fails.

`tests/test_browser.py` drives the built page in a real headless Chromium. It
prefers a system browser at `/usr/bin/chromium` and falls back to playwright's
own download; `AI_RESEARCHER_CHROMIUM_PATH` overrides both.

`.gitignore` is deny-by-default: `*` hides everything and each shipped file is
named back. A new file does not show up in `git status` as untracked — it simply
never appears. Add its rule, and `git check-ignore -v <path>` will name the rule
hiding it if it still doesn't.

## Security

The published page executes JavaScript built from third-party captured
data. If you find a way to make it do something its author did not
intend, report it privately — see [SECURITY.md](SECURITY.md). Please do
not open a public issue for it.

## License

Licensed under [MITNC-1.1](LICENSE) (MIT + No Capture). It gives the MIT permissions to everyone except the AI labs its section 2 excludes, and is source-available, not OSI open source. Versions published under MIT stay under [MIT](LICENSES/MIT.txt).

## What this repo is not

Not a benchmark harness — AA runs the evals, we read their numbers. Not a
live-scraping dashboard — refreshes are deliberate and diffed. Not a model
directory — if AA has not measured cost per task for it, it is not on the chart.
