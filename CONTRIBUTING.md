# Contributing to ai-researcher

Issues and pull requests are welcome — especially if the page shows a model
wrong. This repo republishes numbers Artificial Analysis measured, so the most
valuable report is "AA's leaderboard says X for this model, the page says Y",
with a link to the model on <https://artificialanalysis.ai/>.

## LLM and agent contributions are welcome

You may use an LLM or a coding agent to write your contribution. There is no
penalty, no separate review queue, and no expectation that you rewrite its
output by hand. Most of this repo was built that way.

Two conditions, and they are about honesty rather than provenance:

1. **Disclose the model** with a trailer on each commit it authored:

   ```
   Co-Authored-By: <Model Name> <noreply@example.com>
   ```

   e.g. `Co-Authored-By: Claude Opus 5 <noreply@anthropic.com>`. One
   primary-author trailer per commit, and the plain model name — no
   context-window or deployment suffixes.

2. **Do not submit claims you have not verified.** Paste the command and its
   real output. "Tests pass" without the run is not evidence, and a change to
   the page is easy to check — rebuild it and open it.

If a maintainer's reply reads like it was drafted by an agent, it probably was.
That is fine in both directions.

## The constraints that reject the most patches

- **Every number on the frontier page comes from artificialanalysis.ai, and
  nowhere else.** Not lab blogs, model cards, technical reports, pricing pages,
  LMSYS, Vellum, swebench.com, livecodebench.com or journalism — not even to
  cross-check or to fill one gap on the frontier page. A model AA has not
  measured is **absent from the frontier page**, not interpolated. A patch that
  adds a second source to the frontier page will be declined no matter how
  good the source is: two sources with different harnesses produce numbers
  that cannot be compared on one axis, which is the only thing the frontier
  page does.

  The Hugging Face trending, OpenRouter weekly and GitHub most-starred top-10
  lists are separate tracked outputs: `scripts/fetch_hf_trending.py` writes
  `data/hf-trending.json`, `scripts/fetch_openrouter_trending.py` writes
  `data/openrouter-trending.json`, and `scripts/fetch_github_stars.py` writes
  `data/github-stars.json`. The joined `.github/workflows/refresh.yml` updates
  all three hourly and publishes
  [rankings over time](https://docs.nitjsefni.eu/d/ai-researcher/trending-rankings)
  from their git history. No tracker feeds the frontier page.

- **`data/aa-raw-models.json` is a captured artifact — never hand-edit it.**
  `scripts/fetch_aa.py` reassembles it from AA's Next.js RSC flight payloads
  (the leaderboard, a model detail page, and the GDPval-AA evaluation page,
  whose records sit inline or in an encrypted data file it names) and exits
  nonzero when a payload, that data file or the model schema changes shape.
  That exit status is the signal to go re-read the page, not to patch the JSON
  into passing.

- **Cost is measured, not quoted.** The x-axis is AA's own spend running the
  model through the benchmark — input, cached reads, output and reasoning
  tokens.
  A verbose reasoning model therefore lands well right of its sticker price,
  which is the entire reason the page uses the measured figure. Do not
  substitute per-1M pricing.

- **One function computes the frontier layer.** The chart's dashed line, the
  frontier table, the table's frontier tag and the Hide-superseded chip all
  call it, over the same slice. Never precompute that into the data: a
  build-time flag once disagreed with the live chart under a lab filter, and
  the two views silently reported different frontiers.

- **"Superseded" means beaten on the metric**, not retired by the vendor —
  another model at least as smart *and* at least as cheap. The two verdicts are
  independent, and `build.py` prints `MISMATCH` when a vendor-retired model is
  still on the frontier. That is a finding to report in the PR, not a bug to
  make quiet.

- **Read effort levels from the name.** AA's detail and coding pages can
  carry `effort.slug` on a model, but the leaderboard omits it.
  Only the effort component may be stripped — `(Adaptive Reasoning, Max
  Effort)` → `(Adaptive Reasoning)`. `(Reasoning)`, `(Non-reasoning)` and date
  snapshots like `(Jan '25)` identify genuinely different models and must
  survive.

- **Charts follow the house dataviz rules.** Three categorical hues maximum in
  a scatter (lab identity is 23 labs — it lives in the tooltip and the filters,
  never in color), log x-axis, direct labels only on frontier points,
  nearest-point hover, and one filter row above everything it scopes. **On the frontier page, the
  table view is mandatory**: nothing may be reachable only by hovering.
  Dark mode is declared under both the media query and the `data-theme` scope.

## Getting it running

The runtime is pure stdlib — no install step to build the page:

```sh
python3 scripts/fetch_aa.py     # → data/aa-raw-models.json
python3 scripts/diff_aa.py      # what moved since the last capture
python3 build.py                # → out/frontier-models.html
```

`diff_aa.py` takes `git:REV` for either side, so `python3 scripts/diff_aa.py
git:HEAD~5` diffs the working capture against an older one.

**A page committed to the repository carries its source-commit stamp.** The
footer stamp is rendered only when `AI_RESEARCHER_AA_SOURCE_COMMIT` is set at build time,
and nothing but the refresh workflow sets it for you. Build with

```sh
AI_RESEARCHER_AA_SOURCE_COMMIT="$(git rev-parse HEAD)" python3 build.py
```

immediately before committing, and change no build input afterwards. When the
change touches no line a refresh rewrites (data, tables, dates, counts) and none
next to one, pass the SHA the committed page already names instead: an hourly
refresh then usually merges without a conflict. Rebuild if the merged page fails
the check. CI (the
`page` job) refuses a committed page that lacks the stamp or differs from its
own stamp-less rebuild.

## Tests

```sh
python3 -m pytest -q
```

**The runner is `python3 -m pytest`, from the repo root — not the bare `pytest`
binary.** `tests/` has no `__init__.py` and the tests `import build` from the
root, so the root has to be on `sys.path`; only the `-m` form puts the cwd
there. The bare binary stops at `tests/conftest.py`, whose own import from the
root fails. `unittest discover` refuses outright.

What the tests create in the system temp directory goes into one `ai-res-*`
directory there, which `tests/conftest.py` makes the default for `tempfile` and
`TMPDIR`. The run removes it when it ends, and the next run reclaims what a
killed run left, never a live run's (Windows skips the reclaim). pytest's own
`tmp_path` trees stay outside it, under pytest's retention. The tests also bind
Unix sockets below that directory, ssh-agent's in the refresh workflow's push
tests and Chromium's in the browser tests, and a socket path has a length cap,
so on Linux the suite needs a system temp directory path of at most 18
characters; `/tmp` fits.

`tests/conftest.py` also drops every inherited `GIT_*` variable for the whole
run, so a `GIT_DIR` exported by a hook or `git rebase -x` cannot redirect the
tests' git calls to the enclosing repository.

`tests/test_browser.py` drives the built page in a real headless Chromium
through playwright. It prefers a system browser at `/usr/bin/chromium` and
falls back to playwright's own download (`python3 -m playwright install
chromium`); `AI_RESEARCHER_CHROMIUM_PATH` overrides both. Half the page's behaviour — the
frontier line, the tooltip, the filter chips, the sortable table — is only
reachable through those tests, so a change to the emitted JavaScript needs one.

## CI

Sixteen workflows run. Five of them you can run locally:

```sh
python3 -m pytest -q                                             # tests
python3 -m coverage run --source=. -m pytest -q \
  && python3 -m coverage report                                  # coverage
git ls-files '*.py' | xargs python3 -m pylint                    # lint
git ls-files '*.py' | xargs python3 -m pycodestyle               # lint
python3 -m pyright                                               # types
pip-audit -r requirements-dev.txt -r requirements-test.txt       # audit
actionlint .github/workflows/*.yml \
  && zizmor .github/workflows/ .github/actions/                  # actionlint
```

`python3 -m pip install -r requirements-dev.txt -r requirements-test.txt` gets
the pinned toolchain. The suite runs through
[test-ratchet](https://github.com/Nitjsefnie-Actions/test-ratchet): tests.yml's
`plan` job splits the test files into shards balanced by the run times in
`.github/test-times.json`, each `test` job runs one shard with coverage
measured, and ci-gate.yml's `report` job merges the shards' coverage of the
ubuntu-latest / Python 3.15 cell and gates it against the floors in
`.github/ci-thresholds.json`, a **ratchet**, not a fixed target. On a push to
`main` whose gate passed, `report` raises a record whose coverage rose more
than 1.5 points above its recorded `measured` (`floor` becomes the figure minus
1.5) and commits it as `chore(ratchet): update the test-ratchet records` with
the `main-push` environment's deploy key; a workflow_call callee cannot read an
environment secret, which is why `report` is a job of ci-gate.yml. Its
`records-only-rise` refuses a change that lowers or removes a record. On a pull
request `report` comments the totals and the diff coverage of the added lines;
its job checks out the tree and holds no conversation write, so
test-ratchet-comment.yml writes that comment once the ci gate run completes.
There are two floors: Python statement coverage of `--cov=.` (setup.cfg omits
`tests/*`), and JavaScript code-line coverage of the page's inline script,
measured through the browser suite: `tests/test_browser.py` writes each
class's V8 coverage into `TEST_RATCHET_V8_DIR` when it is set, naming the
committed `out/frontier-models.html`, and the run step counts only lines holding
code and places the fixture pages, which differ only in data lines. Scripts are
counted deliberately because they run unattended in CI. Note what the numbers can and cannot speak
to: what coverage counts as statements in `build.py` is a small fraction of
its size, because most of its lines are HTML, CSS and JavaScript in string
literals. The browser tests are what cover those.

The page carries a second ratchet: **performance budgets** in
`.github/perf-budgets.json`, and every budgeted number is code-only. The
page's budgeted byte count is `code_bytes` — the page's weight once every
build-time-rendered data region (the `const DATA` payload, the two static
tbody bodies and the text of each `data-built` element) is excised — so capture growth moves nothing the ratchet gates.
Of the reader journeys (load, filter, sort, hover) only hover's DOM mutation
count and every journey's long-task count are gated; the load/filter/sort DOM
counts are measured and reported by `scripts/ci/perf_budgets.py --measure`
but never gated, because they carry the capture's frontier geometry (the
frontier tables refill one node-set per frontier row, and frontier sizes are
data, not code). Long-task budgets are absolute: a count is threshold physics,
not a per-row cost, and normalizing it would blind the guard to real
regressions. The ratchet is **tighten-only**: `--check` measures fresh and
fails on any budget exceeded, a budget may only fall, and **there is no
automated raise** — the coverage ratchet's auto-raise has no perf analogue, by
design. A deliberate raise has exactly one route onto `main`: it
lands **as its own commit** — nothing else rides along — and the commit
message carries one declaration line per raised leaf,

    Budget-Raise: <document> <key> <from> -> <to>

naming the exact values the diff carries. The guard honors the lines on a
main **push** and on a **pull request** whose raise commit touches nothing
outside the two budget documents, with both routes requiring a `feat: ` or
`feat(<scope>): ` commit subject in `base..head` — a raise cannot ride
feature work onto main on either shape; a declaration whose values do not
match the diff exactly refuses too. Merge a raise pull request with **rebase**:
the lines live in the raise commit's message. A squash merge may replace them
with the pull request's title — GitHub's squash message can also prefill the
commit's own message — and a squash that drops them makes the raise refuse on
main's push; the rebase merge is the deterministic route. Seeding
headroom: code_bytes at the measured value exactly (builds are
byte-deterministic), hover DOM at measured + 2% (rounded up), long tasks at
measured + 1 (machine-load flap). The browser suite's `PerfBudgetTests` is
the gate CI actually runs — it measures the same journeys through the same
harness and asserts the same committed budgets, so the ratchet and its gate
cannot drift.

The pipeline carries a third ratchet: **instruction budgets** in
`.github/instruction-budgets.json`. `scripts/ci/instruction_budgets.py`
measures `build.py`, `scripts/capture_gate.py` and `scripts/diff_aa.py`
under valgrind callgrind on the committed miniature capture in
`tests/fixtures/pipeline/` — never the live `data/` captures, so the
budgets are invariant to capture size — subtracts the bare interpreter
startup (`python3 -c pass` under the same harness) from every count, and
holds each target under its integer maximum. Tighten-only like the perf
budgets: the default check mode fails on any budget exceeded, the ratchet
guard refuses a budget that rises, and there is no automated raise. A
deliberate raise follows the perf budgets' route: its own
commit, one `Budget-Raise: <document> <key> <from> -> <to>` line
per raised leaf with the exact values the diff carries — the lines count
on a main push or a pull request's own raise commit, from a commit
touching nothing outside the two budget documents, with both routes
requiring a `feat: ` or `feat(<scope>): ` commit subject in
`base..head`. Budgets are pinned to
the CI cell that runs the gate —
the budgets job's ubuntu-latest runner, CPython 3.15.1 / valgrind
3.26.0 — and were seeded from that cell's measured counts
(build 215,934,993, capture_gate 316,217,922, diff_aa 282,204,262
startup-subtracted Ir), each plus 3% rounded up to the next million.
The budgets follow the CI cell because it is the only place the
gate runs. The observed run-to-run spread under the pinned environment
(`PYTHONDONTWRITEBYTECODE`, `PYTHONHASHSEED=0`, `PYTHONNOUSERSITE=1` —
without the first, a .pyc compile-then-load pair was measured swinging
1.6%) was under 0.002%; the 3% margin covers that jitter. CI's coverage
job still prints its own measured counts in the step summary, so a
tighten-only PR calibrates against fresh CI numbers. Re-measure with
`python3 scripts/ci/instruction_budgets.py --measure`.

Four run only on GitHub. `ci gate` aggregates every merge gate into one
`aggregate` verdict: it starts on every push and pull request,
classifies the changed paths, and narrows the legs a documentation-only or
bot-data-only change skips while its `ci gate / aggregate` check still
reports — the one context a required-check ruleset can require, so a
docs-only pull request can still merge once that ruleset exists. `codeql` is
gated on repository visibility, because
code scanning is free on public repositories and needs Code Security on private
ones. `claim` watches issue comments: `/claim` assigns the commenter to an
unassigned open issue, and `/unclaim` and `/release` remove the commenter's own
assignment — self-service issue claiming for contributors without write access.

On pushes and pull requests, `ci-gate.yml` calls `lint.yml`, `types.yml` and
`codeql.yml` after classifying the paths. This keeps a single set of trigger
rules. The `types` leg names its job `pyright` so a failed check identifies
the tool. It runs pyright directly rather than through type-ratchet: any
pyright error fails the job, so there is no error count to record or lower.
CodeQL groups runs by pull request so a newer revision can cancel work on an
older one.

Dependabot groups version and security updates separately to keep CodeQL's
init and analyze pins in sync for both kinds of update. The version group
spells out `applies-to: version-updates`, Dependabot's default, because
`tests/test_ci_workflows.py` checks that line: a group switched to
`security-updates` would no longer cover the weekly bump, and the two pins
could arrive in separate pull requests.

The audit retries the whole pip-audit install so transient failures outside
pip's own retry list get another attempt. Its `window` schedule kills a
pip-audit attempt still running after 45 seconds and retries it, so a single
stall does not use up the job's 15-minute timeout. For each manifest, a retry
starts only within 75 seconds of the first attempt's start.

The actionlint job downloads its archive with `scripts/ci/download.py`, the
retry helper other workflows here also use, rather than a separate `curl`
retry. Given the job's token, the helper fetches the release through GitHub's
authenticated API, because GitHub has throttled anonymous release downloads.
The job then verifies the archive's checksum. It has no PyYAML step: sibling
repositories use one to wrap a root `action.yml` in a workflow for actionlint,
and this repository has no root `action.yml`. Its one composite action,
`.github/actions/download-artifact`, is read by zizmor, and
`tests/test_ci_download_sites.py` exercises its retry steps.

The joined `.github/workflows/refresh.yml` captures, commits and publishes the
frontier page and refreshes the three trending trackers. Its `schedule` requests
hourly runs (`11 * * * *`); GitHub delivers schedules best-effort. Each run
captures AA and fetches the three trackers (the GitHub search call
authenticates with the job's read-only token), then pushes at most one bot
commit carrying every changed source: the AA capture with its rebuilt
`out/frontier-models.html`, the three trending lists, and
`out/trending-rankings.html`. The commit keeps one subject line; each changed
source contributes its full message as a block under its own subject line:
AA's `diff_aa.py` report and each tracker's NEW/OUT/MOVE lines under its own line.
A failed source fetch, or a red AA gate or suite, leaves that source out while
the sources that succeeded still commit. A run in which nothing changed
pushes nothing. The single push job uses its write deploy key (the `main-push`
environment, restricted to main), so bot commits start workflow runs and get
a real `ci gate` aggregate verdict.

Before the commit, `rankings` runs `python3 scripts/build_rankings.py` with full
git history and this run's changed tracker snapshots, with no network input.
The builder keeps up to ten columns per list; each changed list's newest
column uses the run and its fetch time, since a commit cannot contain its own
SHA and committer time. Each page is published to docs-hub after the commit lands;
`rankings-hub` publishes the same-run artifact to the
[rankings page](https://docs.nitjsefni.eu/d/ai-researcher/trending-rankings),
skipping an upload when the live bytes already match. Each hub job holds the
docs-hub key only in its upload step, which runs `scripts/publish_docs.py` from
the run's own commit and retries a 429, a 5xx, a timeout or a dropped
connection inside `scripts/ci/download.py`'s backoff window.

A hub unavailable through that whole window leaves the step green the first
time, with a warning annotation and a step summary line saying the upload is
outstanding until the next hourly run, and red once it is found unavailable
`OUTAGE_BOUND_SECONDS` (30 minutes) or more after that, naming since when. A
refusal fails at once. The run cannot read this from the hub, which cannot
be relied on to answer in an outage, or from the committed page's age, so each hub job keeps
its own record of when the outage was first and last seen in the Actions cache,
restored before the upload and saved when the upload step changes it, a red one
included. An accepted upload, or a hub already serving the page, empties the
record. A record last seen more than `OUTAGE_GAP_SECONDS` (6 hours) ago belongs
to an earlier outage, because a frontier outage can end with no later run of
that job to empty it.

`download.py --run` retries a command inside the same window on any nonzero
exit by default. `--retry-on STATUS,...` narrows that to the statuses named.
`--retry-stderr REGEX` narrows it further to attempts whose stderr matches,
searched as a multiline pattern on the stderr with CRLF and a lone CR turned
into LF, so `^` and `$` anchor per line on every platform. That stderr is
captured and written to the log unaltered once the attempt ends.
`--timeout SECONDS` kills an attempt that runs longer and retries it whatever
the other options say. When the window is spent on a killed attempt, the run
prints that the last attempt timed out and exits 124. The kill reaches only the
direct child, not a process tree (issue #426). A callable command handed to
`run_retrying` in process is asked for its argv again before every attempt.

git's network calls retry on exit 128 alone (issue #426). 128 is git's fatal
exit, and it is how a refused, dropped or timed-out connection or an HTTP 5xx
ends a fetch, an `ls-remote` or a push, while a rejected push exits 1 and is
never retried.
128 also ends a fetch of a ref the remote lacks and a refused credential; those
fail red only once the window is spent. Every call is wrapped alone, so a
push's `if` still sends a rejection to its race branch and an `ls-remote` command
substitution keeps its value. A push that lands but loses its reply reruns as
"Everything up-to-date" and exits 0. A fetch that may add `--unshallow` asks
before every attempt whether the history is still shallow, because
`--unshallow` on a complete history exits 128 every time. None passes
`--timeout`: git runs its transport as a child (`git-remote-http`, or `ssh`)
that the kill would not reach, so a stalled attempt waits for the job's
`timeout-minutes`.

The refresh workflow's push job and committer execute no artifact byte. Their
only repository code is `scripts/ci/download.py`, `scripts/fetch_http.py` and
`.github/actions/download-artifact/action.yml`, sparse-checked-out at
`github.sha` (the commit the workflow text itself came from) with
`persist-credentials: false`, before any step loads the deploy key.

Every artifact-download step this repository's workflows define runs
`.github/actions/download-artifact`, which wraps `actions/download-artifact` in
five attempts; a test refuses a direct use of it in a workflow or a local
action. A download inside an external action, such as test-ratchet's report, is
outside this retry. Any failed attempt is retried, because an empty
artifact list is an answer, not an HTTP error, and the wrapped action fails on
it at once. Between attempts `download.py --pause ATTEMPT LABEL` waits one
backoff step and logs it as the other retries do: 5, 10, 20 and 40 s, 75 s in
all. The wrapped action's own time comes on top, including its own retries of a
429, 500, 502, 503 or 504. The fifth failure is the step's, so an artifact that
was never uploaded fails the run after those 75 s.

`download.py --run --gh` is for `gh api` (issue #426). gh exits 1 for every
failure and retries none, so `--gh` reruns an exit 1 only when a stderr line is
an HTTP 429 or 5xx, Go's transport error (`Get "<url>": ...`), a DNS failure,
a dropped body (`unexpected EOF`) or an HTML error page read through `--jq`,
each measured from gh 2.98.0; a 404, 401, 403 or 422 fails at once. It keeps
only the last attempt's stdout, where gh prints an error body. The change
classifier's reads pass `--timeout 60`, since gh sets no timeout.

Both hub jobs' live-page checks and the refresh job's republish check fetch
the page with `download.py URL DEST`. A fetch that still fails after the window
keeps its old verdict: the page is treated as stale and published.

The ci gate's zizmor step runs its online audits as `download.py --run
--retry-on 1 --timeout 60`. zizmor documents exit 1 for an error during the
audit, which is how an HTTP error status or a refused or dropped connection
reaches it, and exits 11-14 for findings, which fail on the first run. Any
other error that exits 1, such as an unreadable input, fails red too, but only
once the window is spent. zizmor applies no network timeout of its own, so a
stalled connection would hang until the job timeout. The 60 s bound is about
12 times its slowest local online run (4.9 s), and lets four attempts start
inside the 300 s window.

For a build-only frontier change, `workflow_dispatch` with `force: true`
rebuilds and republishes even when the fresh capture would render the identical
page. The workflow also repairs a stale live frontier page on an unchanged
capture. AGENTS.md "Update cadence" and `scripts/capture_gate.py` explain the
rendered no-change gate, and the workflow's header the republish check.

One hourly-flow case reads differently since #200: AA's two routes are
independently cached and can serve two generations of the same data, and the
refresh used to react to that with a skip, a heal, or a **disputed page** whose
cells showed both routes' values. It no longer reacts at all, because there is
nothing to react to: the leaderboard route is the fresh one and is published,
the detail route fills fields a shared leaderboard record omits. A disagreement
is resolved by fixed precedence rather than by a state. So the only scheduled
commit is `chore(capture): N models, …`, there is no value disagreement that
turns a run red, and the published document only moves forward. The two rules
that matter when you touch the capture are in AGENTS.md — the leaderboard-wins
precedence and the breakdown-drop guard at the cost shape split. The dispute-layer
detail is in "Capture dispute layers" below.
Membership is the union of both routes (issue #266): detail-only retired models
remain visible, with their detail lab and no leaderboard-only speed; their
values can lag a generation.

Every hour `fetch_aa.py` writes the route evidence
`data/cost-breakdown-window.txt` beside the capture (issue #441): the in-run
generation count, whether the detail and GDPval-AA evaluation reads were
withheld, and the confirmed index composition (its version, then each
evaluation's slug, weight and name). Its content is the evidence, not its
presence: `build.match_route_evidence` is its one parser, and a text other than
an exact rendering records nothing; the three lines alone record no composition.
`read_index_composition` reads the composition for the page's footer and for
the next run's `confirm_composition`; `guard_empty_axes` decides from what
`read_route_evidence` returns. With ≥ 2 generations, an agentic axis that
alone is empty, and the evaluation read withheld, the last good page holds and
the message names the count.
Other empty axes refuse, naming the count when there are several; only absent,
unparseable or one-generation evidence reads as a shape change. The capture
gate stages HEAD's committed copy and the fresh one into its two builds, and
the committed-page check stages HEAD's; neither parses it.

**Actions are hash-pinned**, with the version in a trailing comment. Do not
"tidy" one back to `@v4`: a tag is a moving pointer, and these jobs hold a
repository token. Dependabot keeps the hashes current.

**`.gitignore` is deny-by-default**: `*` first, then each shipped path named
back, with every kept directory re-opened and its contents denied again. A new
file of an unlisted type is invisible to git and will NOT appear in `git
status` as untracked — it simply never appears. `git check-ignore -v <path>`
names the rule hiding it.

## Capture dispute layers

How `fetch_aa.py` merges and disputes `data/aa-raw-models.json`. AGENTS.md
carries the rules these implement (single source, leaderboard-wins precedence,
the cost-shape guard, keep both versions of an inconsistency); this section is
binding detail for anyone touching the capture's merge, dispute or look-back
code. Every layer identifies a model by `fetch_aa_parse.record_key`: its record
`id`, else its slug, since AA lists each effort variant of a model as a record
of its own under one shared slug (issue #554).

**Routes.** The leaderboard ships scored records in `initialModels` beside a
three-field `models` index and omits `licenseName`, `releaseDate` and the cost
breakdown; a model detail page (`/models/<slug>`) carries them as rich `models`
arrays for a subset of the corpus only (31 records against the leaderboard's
207 when measured), some of them another effort variant than the leaderboard
lists under the slug. Gap-fills pair a leaderboard record with the detail
record carrying its own `id` (`build.record_id`), never by slug, and a record
with no `id` takes none (issue #520). They go one level deep: the split runs
*through* the cost object (the leaderboard drops its `evaluations`), so a
key-level merge would let a surviving stub shadow the complete breakdown.
`releaseDate` and `licenseName` (`scripts/release_facts.py`) belong to the release, so
after the cross-run layers a record lacking one takes it by `release.slug`
(issue #566): from this run's detail read, then, after the look-back carry, from
the other records of its release, then from the detail pages of up to
`PAGES_PER_RUN` plotted releases that still lack one, picked by the
hour. A value a source's own variants disagree on is not taken, and an
unreadable page prints a `::warning::` and costs only its values.
Detail-only models (membership is leaderboard ∪ detail corpus by slug and
record `id`, issue #266): leaderboard-only speed stays absent; `creator.name`,
when a string on a mapping, fills an absent `modelCreatorName`; retired values
rarely change. Union membership adds at most the detail page records whose slug
no leaderboard look lists and whose `id` none carries (an id-less one is judged
by slug alone; none when measured), which the presence layer then counts as
served. A detail record whose slug the leaderboard lists under another `id` is
neither a fill nor a member; one whose `id` it lists under another slug only
fills (issue #524).

A detail page carries a set of records the pages share plus the model the page
is about (30 and one when measured), so the host adds only its own record.
`detail_host_slug` picks the first unpriced model, sorted, so the capture does
not churn.
Field renames absorbed: `totalParameters` → `parameters` (identical values);
`name` falls back to `shortName`. `modelCreatorCountry` is gone from every
route; nothing rendered it.

**Look-back fills** (`--cross-run-lookback`): the chain is leaderboard > this
run's detail route > the previous committed capture's carried detail fill.
- A final pass, after every in-run, presence and revisit decision, fills absent
  detail keys from the previous record with the same record `id`, never the
  slug, which can name another variant there. A record with no `id` takes none.
  Neither does one whose slug this run's detail read lists under another `id`
  or none: the slug pairing wrote that variant's values into the previous
  capture under this record's `id` (issue #520). Nor does one whose name, or
  `shortName` without one, names an effort word (`build.split_effort`) while
  the previous record has an `effort` that is not a mapping whose `slug` is
  that word. A mapping with another `slug` is measured evidence: the
  leaderboard serves no `effort`, and AA's detail route served every
  effort-named record with a mapping whose `slug` is its own word when measured
  (42 of 42), so that `effort`, and the values the slug pairing wrote beside
  it, came from another variant. Any other present shape (null, a string, a
  mapping without `slug`) was never measured; it is refused fail-closed by
  choice, not as proof of another variant. A name naming no effort, or a
  previous record without `effort`, is no evidence and takes the carry. Known
  limitation: a matching `effort` proves only the effort word, not the variant,
  and a missing one proves nothing, so values from a variant that shares the
  word and differs in another name component (such as `Default Fallback`), or
  from any variant where `effort` is missing, still carry. The pass changes
  neither decision inputs nor `run_corpora`.
- A key in this run's leaderboard universe stays absent when the current record
  lacks it (serving movement, owned by the dispute layers). Present values,
  including null and `$undefined`, keep precedence.
- `build.merge_captures` supplies the nested cost fill under the current total
  and its `SUM_TOLERANCE` guard; a carried breakdown failing the sum check is
  dropped whole.
- `genVariants`, `crossRunMerged` and `carriedDetailFills` are synthetic and
  never carried as fills. Records receiving fills list their keys, sorted, in
  `carriedDetailFills`; the marker stays outside generation fingerprints,
  universes, variants and held state, changes no rendered field, and the news
  summary counts carries in one clause.
- `gdpvalCostPerTask` counts as a leaderboard-universe key for this pass, so a
  record lacking it never takes the previous capture's cost.
- `intelligenceIndexTimePerTask` is eligible as a detail fill and stays
  never-red. While a revisit hold renders, both `HELD_SPEED_FIELDS` retain their
  frozen values or canonical absence and are excluded from carry-forward.

**In-run dispute layer.** AA serves the leaderboard from its own Vercel cache,
so the run's two looks, `DISPUTE_LOOK_SPACING_SECONDS` (180 seconds) apart, can
land on different generations while a publish window is live. Each look is
fingerprinted by `generation_key`: a 16-hex sha256 prefix over the key-sorted
records normalized on the leaderboard field universe minus the never-red
speed/latency family; absent, null, `""` and `$undefined` fold to one missing
marker before any comparison, and a cost object compares as the scalar of its
own `cost.total`. One fingerprint on the same model set → the plain merge, byte
for byte. Two fingerprints, or one fingerprint on different model sets (a model
present in one look and absent from the other: an inconsistency between the
generations, issue #211) → the capture holds both, and leaderboard records
carry `genVariants`: one flat map per generation whose fields are that
generation's own published values.

The detail and GDPval-AA evaluation reads are matched with each look by record
id, never by slug: AA lists several effort variants of one model under one
slug, and those routes can carry another variant than the leaderboard under it
(issue #517). `same_generation` compares a read with a look on the record ids
both carry (`build.record_id`, so AA's `""` and `$undefined` markers are no
id, and none shared is no match), their records sorted by id, and on the
dispute-capable fields both routes carry minus the evaluation's own cost field
(the narrowing `revisit_key` uses: the routes' other fields differ in shape
from the leaderboard's); an empty comparison field set refuses as a schema
change. The detail route joins whichever generation it matches and never raises
a dispute by itself (a stale detail corpus is the known, precedence-handled
state); a quiet run takes its fills whatever it matches, counting one more
in-run generation when it matches no look.

GDPval-AA costs join by record `id`, never by slug, so a model whose own
variant the evaluation page gives no cost has none (AGENTS.md "Third route").
During a disputed run only looks the evaluation read matches receive its
costs, and matching neither counts one more in-run generation; detail-only
records receive costs only when at least one look matched. A quiet run uses
the plain join. The evaluation page's inline records share only
`intelligenceIndex` with the leaderboard, so a look whose generation differs
from theirs only in other fields matches them too.

**`genVariants` encoding: canonical order, canonical-first silence.**
- Variants are ordered by ascending `generation_key`, so the corpus bytes do not
  depend on which look a run read first. A record's plain fields are the first
  carrying variant's (the canonical generation's) value, gap-filled only where
  it lacks the field (a missing marker is a fill, never a winner). The
  cross-run generation hold has one exception: a rendered speed missing from the
  canonical carrying generation stays absent, never filled from another held
  generation.
- The map list is padded to one entry per generation, with `{}` at every
  generation that does not carry the model: `{}` means *not carried* (rendered
  as an em-dash side), and a carried variant is never `{}` (a carried record
  always publishes at least one variant field).
- Presence in one look and absence from the other keeps the model in the union,
  disputed by presence: a model AA added or retired between the looks is a
  conflict, not a plain corpus union (issue #211).
- Never disputed, rendering the canonical value silently (the canonical-first
  rule): identity and flag fields (`name`, `shortName`, `slug`, `creator`,
  `modelCreatorName`, `isOpenWeights`, `deprecated`, `isReasoning`,
  `intelligenceIndexIsEstimated`) and everything outside the variant map's
  fields (`ii`, `cost`, `gdpval`, `gdpvalCost`, `ctx`, `pin`, `pout`).
  Licence and release date are detail-fills with a single in-run source, and
  parameters are outside those fields, so none of them disputes.
- The never-red family (`NEVER_RED_FIELDS`, hardcoded, never widened silently:
  a new speed-shaped field joins it only by a reviewed change) is the
  speed/latency set. It re-samples every hour, so two looks of the SAME
  generation routinely disagree on it and a dispute there would hold the page
  red permanently.

**Cross-run generation layer** (`--cross-run-lookback`):
- Remembers the newest 1000 distinct fingerprints in
  `data/aa-generation-state.json`, beside the capture. `revisit_key`
  fingerprints the published merged corpus over `DISPUTE_CAPABLE` and, when
  the corpus carries one, the GDPval-AA Elo only, excluding speed and
  unrendered payload churn.
- One-way movement (A → B, A → B → C) stays ordinary; a remembered revisit
  (A → B → A) holds both generations with `genVariants`. The state stores their
  AA-sourced `HELD_FIELDS`, including each side's cost breakdown, GDPval-AA
  cost and Elo, and renders their union in ascending revisit-key order.
  Other fields follow the current capture, so a hold does not manufacture
  payload removals in the differ; capture bytes may change while built rows
  stay fixed.
- Both rendered speed fields (`outputSpeed` and
  `intelligenceIndexTimePerTask`) stay frozen for the length of a hold,
  including canonical absence.
- Alternating held members leaves the state and held render unchanged; a
  remembered nonmember joins without resetting the hold date. Only a fingerprint
  outside the remembered set ends the hold automatically and publishes alone;
  an evicted fingerprint counts as new. A retired side stays held until a new
  generation arrives or the state is cleared by hand.
- In-run disagreements leave this state unchanged: they render the frozen hold
  only if all their revisit keys are held, otherwise the in-run dispute renders.
- The date is written once at hold entry and rendered as "held since <date>"
  beside the dispute explanation; no state or no hold renders no such text. A
  hold older than 7 days prints a stdout warning without changing state.
- The repository tracks a bootstrap generated from its committed capture, so a
  quiet refresh's `git checkout -- data/` restores state too and a republish
  does not commit an untracked bootstrap. Later state changes are committed with
  data-moving hours, so runs remember the published hold without deriving it
  from git history. A missing state bootstraps from the previous capture; a
  no-hold `last` inconsistent with that capture is re-bootstrapped before a
  clean run's transition.
- The flag always writes state atomically on success; without it state is
  neither read nor written. The gate stages HEAD's state from git and fresh
  state from disk, including the fresh-only `--fresh-held` probe; unchanged
  held alternation answers `false`, while hold entry and a new generation change
  the page.

**Cross-run presence layer** (issue #211's cross-run half). The in-run layer
cannot see a flip between runs: a run whose looks agree holds one generation,
and an AA-side serving change lands as a one-model flip of the published set.
So the hourly refresh (`fetch_aa.py --cross-run-lookback`, the refresh
workflow's flag) reads the previous committed capture before the fetch
overwrites it, and a model present in that capture's **firm set** (records
without the `crossRunMerged` marker) and absent from this run's fetch, or the
reverse, is merged and marked disputed: kept, both generations shown, red,
paired.
- Presence-only: the previous corpus participates only through the diff keys,
  and shared models take no previous-generation slot here.
- A record merged from the previous capture carries `crossRunMerged: true`: this
  run's fetch did not serve it, and the marker lets the NEXT run read its
  look-back correctly. A marked record is dispute state, not serving evidence,
  so this layer neither merges nor disputes it again. Outside a generation hold,
  a stable retirement settles within one further hour; the hold's frozen union
  can retain a retired side until its exit rule fires.
- A re-added model (served now, absent from the firm set; a brand-new model
  included, which therefore disputes red for its first hour) takes the
  empty-map previous slot and carries no marker: it is serving evidence the
  moment the run's own fetch returned it.
- A cross-run-disputed record's `genVariants` extends to one entry per
  generation the record is disputed across (the run's own generations plus the
  previous run's), the previous slot positioned by ascending `generation_key`
  over the joint field universe.

**Disputed hours.** A run whose looks disagree counts a third in-run
generation when the detail read matches neither look (by record id, In-run
dispute layer), or when the GDPval-AA evaluation read matches neither, and a
fourth when both miss; each such route is recorded as withheld in the route
evidence. A detail read matching neither gives shared models no detail fills
from that run; the final look-back pass can restore their previous fills.
Without the cross-run look-back, a run whose looks agree writes no `genVariants`
key anywhere and is byte-identical to the single-generation capture; with it,
the same holds when the two model sets agree, no generation hold renders and no
detail fill needs carrying. A caught presence flip or generation revisit writes
the disputed shape above.

## Commit subjects

Every commit a pull request adds follows
[Conventional Commits 1.0.0](https://www.conventionalcommits.org/en/v1.0.0/):
`type(scope)!: summary`, the scope and `!` optional, the type one of `build`,
`chore`, `ci`, `docs`, `feat`, `fix`, `perf`, `refactor`, `revert`, `style`
or `test`. The pr gate workflow refuses a human-authored pull request carrying
any other subject (merge commits are not checked); older history predates
the rule.
One more rule is enforced on every pull request by the `actionlint` job's
`Nitjsefnie-Actions/commit-scopes` step, which fails a commit in
`origin/main..HEAD` whose scope names a workflow while its type is not `ci`.
The type disambiguates shared names: `ci(refresh)` changes the refresh
workflow, while `fix(refresh)` would be a change no reader can place.

The commits this repository's automation writes follow the same format: the
refresh workflow's scheduled commit leads with `chore(capture)`,
`chore(trending)`, `chore(openrouter)`, `chore(github-stars)`, `chore(page)` or
`chore(rankings)`, test-ratchet's records commit with `chore(ratchet)`, and Dependabot's
pull requests with `build(deps)`, `build(deps-dev)` or `ci(deps)` (its
`commit-message` setting in `.github/dependabot.yml`).

## House style

- **Python** — stdlib only in the runtime, type hints where they help, no
  framework. Third-party packages belong in the toolchain files, not in
  `build.py` or the scripts.
- **The page is emitted as plain strings.** There is no template engine and no
  DOM library; match the surrounding code.
- Missing values render as `—` (em-dash), never `N/A` and never blank.
- pylint's DESIGN limits are raised rather than disabled, and file length is
  gated by the size-baseline workflow instead of pylint. If your patch trips
  a DESIGN limit, that is worth a look before you raise it further.

## Pull requests

Small and single-purpose beats large and comprehensive. The repository's PR
template is the form — fill it in rather than writing freehand. For anything
that changes the page, include the `diff_aa.py` output or a screenshot of the
before and after; a frontier that gains or loses a point is the kind of change
a reviewer cannot see in a diff of string literals.

If you are unsure whether something is a bug or intended, open an issue and
ask. A wrong premise caught early is cheaper than a correct fix to the wrong
problem.

## License

The repository and the page it builds are licensed under
MITNC-1.1 — see [LICENSE](LICENSE).
