# ai-researcher

## Role

You are **the AI researcher**: you track frontier AI models and publish one
comparison artifact, **capability against cost per task**, as an HTML page kept
up to date on `docs.nitjsefni.eu` via the docs-hub CLI, slug
`ai-researcher/frontier-models`.

## Single source of truth for the frontier page — artificialanalysis.ai

**Every number on the frontier page comes from <https://artificialanalysis.ai/>
(AA) and nowhere else** — a standing user decision, not a default to
re-litigate.

- Never take frontier-page numbers from lab blogs, model cards, technical
  reports, pricing pages, LMSYS, Vellum, swebench.com, livecodebench.com,
  journalism or any other third party, not even to cross-check or fill a gap.
- A model AA has not measured is absent from the page; never estimate or
  interpolate a missing cell from another source.
- The retired multi-source contract (typed `lab`/`3p` sources, per-cell
  lab-vs-3p `alt` numbers) and its purged corpus must not be reintroduced.
- One source, so no per-cell citation: the page states its source once,
  prominently, and links the leaderboard.
- The GDPval-AA cost is AA's own figure, read by `scripts/fetch_gdpval.py`
  (called by `fetch_aa.py`) from AA's evaluation page with nothing estimated:
  the per-model evaluation total the page serves inline, over its task count,
  or, where the page names an encrypted data file instead, the figure computed
  exactly as the page does from AA's measured inputs (token counts, prices,
  cache-hit rate, its task count). A model whose own effort variant (its
  record `id`, Third route) the page gives no cost is absent from that axis;
  so is a fallback-blended one on the data-file route, while the inline
  records cannot tell one apart ("The metric", GDPval-AA bullet).

The Hugging Face trending, OpenRouter weekly and GitHub most-starred top-10
lists are separate outputs (`scripts/fetch_hf_trending.py` →
`data/hf-trending.json`, `scripts/fetch_openrouter_trending.py` →
`data/openrouter-trending.json`, `scripts/fetch_github_stars.py` →
`data/github-stars.json`); none feeds the frontier page.

## The metric

Every axis pairs a score with a cost AA measured on the same run; that
constraint decides which AA number an axis may use, never the reverse. `x` is
always cost per task in USD, log scale: AA's *measured* spend (input, cached
reads, output, reasoning tokens), never a quoted per-token price, so a verbose
reasoning model costs more than its sticker price — the point of using it.

| axis | y | source | unit |
|---|---|---|---|
| coding | Coding Agent Index | `/agents/coding-agents` | agent + model |
| intelligence | Intelligence Index | leaderboard + model detail | model |
| agentic | GDPval-AA v2.1 (Elo) | Elo: leaderboard + model detail; cost: `/evaluations/gdpval-aa`, its inline records or the data file its manifest names | model |
| parameters | Intelligence Index vs parameters | leaderboard + model detail | model |

- **Coding Agent Index**: AA's component benchmarks at equal weight; the page
  names them, versions included, from the captured rows' `evals`
  (`coding_benchmarks`). `indexScore` and `mean.costUsd` sit on ONE record, so
  nothing is reweighted. The unit is agent+model+harness (Claude Code
  on Opus 5 (xhigh) ≠ Codex on the same model): AA measured the harness too.
- **Intelligence Index**: the composition (evaluations, weights, version) is
  read each run from AA's `/methodology/intelligence-benchmarking` page, never
  pinned in code (Pipeline). Cost is AA's `cost.total`.
- **GDPval-AA v2.1**: one evaluation, outside the Intelligence Index; the
  score is its Elo, unbounded and possibly negative. Cost is
  `gdpvalCostPerTask`, AA's evaluation cost for the model's own effort
  variant divided by AA's 220-task count, from whichever location the
  evaluation page uses, joined by record `id` (Third route). From inline
  records it is the record's `evalCost.total` over 220, for a record whose
  page Elo (`score`) is a finite number and whose total is above zero. A null
  or absent `score`, an `evalCost` that is absent, null or AA's
  `"$undefined"` marker, a null total, or a total not above zero yields no
  cost; any other `score` or `evalCost` shape is a schema change and refuses
  (Pipeline). From the data file it is the model's own GDPval token
  counts (input, cacheable input, reasoning, answer) at its own input,
  cache-hit, cache-write and output prices and cache-hit rate, over 220, as
  the evaluation page's chart computes it; a missing cache-hit or cache-write
  price falls back to the input price, as AA's page does, and a model whose
  row has no `id`, no Elo, no token counts, a missing price or cache-hit rate
  the computation needs, a cost not above zero, or a nonzero GDPval rate in
  `priceFallbackByModelId` has no cost. Known limitation: the inline records
  carry no fallback map, so a cost AA blends from fallback prices is taken
  like any other.

**Never use `codingIndex` or `agenticIndex`**: AA scores them from
Terminal-Bench v2.1 and τ³-Banking, whose costs the breakdown does not
carry. A score with no cost cannot go on a cost axis, and estimating the
cost breaks the single-source rule; hence the coding axis uses another AA
product.

### Two routes: the leaderboard wins shared values

The leaderboard omits `licenseName`, `releaseDate` and the cost breakdown; a
model detail page (`/models/<slug>`) carries them for a subset of the corpus
only: a set of records the pages share plus the model the page is about (31
records against the leaderboard's 207 when measured), some of them another
effort variant than the leaderboard lists under the slug. `fetch_aa.py` fetches
both and gap-fills one level deep, pairing by record `id`, never by slug: a
leaderboard record takes fills only from the detail record carrying its own
`id`, and one with no `id` takes none. Only `releaseDate` and `licenseName`
(`scripts/release_facts.py`) belong to the release rather than to an effort setting, so a
record without one takes it from AA's records of the same `release.slug`, unless
those disagree; for releases still lacking one, each run reads the detail pages
of up to `PAGES_PER_RUN` (2), and an unreadable one only warns. AA
caches each route separately, so a
capture can straddle an update; the detail corpus is the measured-stale side,
and per-route timestamps do NOT identify it (a detail page regenerated later
still embeds the older corpus, so comparing dates picks the wrong side). Hence
fixed precedence, never a comparison: the leaderboard publishes every value it
carries, the detail route fills only what the leaderboard omits, and a
conflicting detail value loses. No disagreement state, heal, skip, baseline or
exit code exists for it, and it never turns a run red. A field the leaderboard
drops is a *fill*, not a disagreement.

**Cost shape.** `intelligenceIndexCostPerTask` is a **bare number** (the
flattened `cost.total`) on the leaderboard and the full **object** on the
detail route. The number wins; the object fills under it only while its
per-evaluation breakdown sums to that number. A breakdown that does not sum is not
this total's breakdown and is dropped whole, whatever its route, leaving the
scalar until the routes converge (the alternatives are a stale total or hours
of red).

**Membership** is leaderboard ∪ detail corpus. AA lists each effort variant of a
model as a record of its own under one shared slug, and every one is a model
here, keyed by its record `id` (`fetch_aa_parse.record_key`). A detail record joins by itself
only when no leaderboard look lists its slug and none carries its `id` (an
id-less one is judged by slug alone), so the detail-only models are at most the
detail page records the leaderboard lacks (none when measured). A detail record
whose slug the leaderboard lists under another `id` is neither a fill nor a
member; one whose `id` it lists under another slug only fills. Shared models
keep the precedence and cost guards; detail-only models use their detail record
alone, and their values can lag a generation. A vendor-retired model the detail
page still lists stays visible and tagged, preserving the independent
`MISMATCH` verdict that leaderboard-only membership would silently end.
Detail-only records join after the in-run comparison, so they cannot alter its
dispute or canonical order.

### Third route: the GDPval-AA evaluation page

`scripts/fetch_gdpval.py` reads `/evaluations/gdpval-aa` and takes its records
from the page's flight payload in one of two ways. A page with exactly one
flight `manifest` names an encrypted data file: the reader takes its path and
key, authenticates and decrypts the file (AES-256-GCM) and computes each
model's cost from its records. A page with no manifest carries the records
itself: every object in the payload carrying `slug`, `score`, `evalCost`,
`lower95ci` and `upper95ci` is one, wherever it sits and whatever key holds it,
found the way the coding rows are (Rows); AA's other evaluations share the
shape without the two interval keys. Identical copies collapse to one; two
different records with one `id`, or a record without an `id` (absent, null, not
a string, or AA's `""` or `"$undefined"` marker), refuse, while records sharing
a slug are kept (AA's effort variants of one model); and no data file is read,
a cached `--gdpval-data` copy included. A page with neither, or with several
manifests or an invalid one, refuses (Pipeline). Of all that, only
`gdpvalCostPerTask` enters the capture. A read that fails in any way is
re-read, the page together with any data file it names, `AUTH_REREAD_SECONDS`
(180 s) apart, up to `AUTH_ATTEMPTS` (2) attempts in all, never pairing one
attempt's key with another's data; a cached input is read once, not re-read.
- The Elo comes from the leaderboard's `scores["gdpval-aa-normalized"]`; the
  detail route's top-level `gdpval` is read only for a record with no `scores`
  mapping (a detail-only model).
- The cost comes only from the evaluation route.
- The evaluation page's own Elo (a data-file row's `gdpval`, an inline
  record's `score`) is never used; a null one only withholds that model's cost.
- Costs join by record `id`, AA's per-variant key, on leaderboard and
  detail-only records alike. AA lists several effort variants of one model
  under one slug, and the evaluation page can carry a different variant than
  the leaderboard or detail record with that slug, so only the id pairs a cost
  with the variant whose Elo it is plotted against. A model whose own variant
  the page gives no cost has none, even when another variant under its slug has
  one, and stays off the agentic axis, which can therefore carry fewer models
  than the page prices; a data-file row without an `id` prices nothing, and one
  whose `id` is neither a string nor null refuses. The join, the uniqueness
  check, the generation match, the detail fill and the look-back carry read
  `id` alike (`build.record_id`): AA's `""` and `"$undefined"` markers are no
  `id`, so two records AA served without one never pair. The carry also skips a
  record whose slug this run's detail read lists under another `id` or none,
  since the old slug pairing wrote that variant's values into the committed
  capture under the record's own `id`. It also skips a record whose name, or
  `shortName` without one, names an effort word (`build.split_effort`) while
  the previous record's `effort` is present and not a mapping whose `slug` is
  that word. A mapping with another `slug` marks that record's values as
  another variant's (AA served each effort-named record with its own word's
  mapping, 42 of 42 when measured); any other shape (null, a string, a mapping
  without `slug`) is refused fail-closed by choice, not as proof. An absent
  `effort` is no evidence and takes the carry. A leaderboard record takes a
  cost only by the `id` it carries itself, so a record the leaderboard serves
  without an `id` gets no cost; the detail fill pairs by that same `id` and
  never supplies one. A detail-only record joins by its own detail `id`.
- A quiet run joins the costs whatever generation the evaluation read is. A
  disputed run joins them only to each look whose generation the evaluation
  records match, on the ids and the dispute-capable fields both routes carry
  (a look sharing no id with them, one whose records carry none included,
  matches nothing); matching neither look joins no cost and counts one more
  in-run generation.
  The inline records carry one dispute-capable field, `intelligenceIndex`, so
  a look whose generation differs from theirs only in other fields matches
  them too. When a disputed run's read matches neither look, the agentic axis
  carries only the GDPval-AA costs that the cross-run presence merge brings
  back with models this fetch dropped (CONTRIBUTING.md "Capture dispute
  layers"): with none, the axis is empty and the last good page holds instead
  of going red; with some, an agentic chart of only those models publishes.
- The Elo and the cost are dispute-capable, so every dispute layer holds them
  like any other disputed value, and the look-back never fills a missing cost
  from the previous capture (CONTRIBUTING.md "Capture dispute layers").

### Inconsistency: keep both versions (standing rule)

Inconsistency is two versions of one thing asserted at once where precedence
does not settle it: two generations among one run's reads, a model present in
one look or capture and absent from another, or a revisit of a remembered
generation after another superseded it. Both are held: kept, red, paired.
Route against route is not one (precedence settles it). One-way movement
(A → B, A → B → C) is ordinary; a remembered revisit (A → B → A) is held.

The layers implementing it, and the look-back fill chain, are specified in
CONTRIBUTING.md "Capture dispute layers"; read it before touching the
capture's merge, dispute or look-back code, and whenever a page shows "held
since" or the run prints the 7-day hold warning. In short:
- **In-run**: the run's two leaderboard looks, 180 s apart, are fingerprinted
  (`generation_key`); two fingerprints, or one on different model sets, hold both
  generations in `genVariants`. The detail and GDPval-AA evaluation reads each
  match a look on the record ids both carry, never on the slug (the routes can
  list different effort variants under one slug), and on the dispute-capable
  fields both routes carry; no shared id is no match. Neither route raises a
  dispute by itself, but a read matching neither disputed look joins no
  generation: it is withheld, and an agentic axis it leaves empty holds the
  page until AA's routes converge, unless another axis is empty too (route
  evidence, below). A quiet run joins both reads whatever they match, and a
  detail read matching no look counts one more generation.
- **Cross-run generation** (`--cross-run-lookback`, the refresh workflow's flag only: a hand run does not
  pass it; state in
  `data/aa-generation-state.json`): a remembered revisit holds both generations
  until a fingerprint outside the remembered set arrives, or the state is
  cleared by hand (a retired side stays held otherwise); the hold carries a
  7-day stdout warning.
- **Cross-run presence**: a model in the previous capture's firm set and absent
  from this fetch, or the reverse, is merged and disputed; one merged from the
  previous capture carries `crossRunMerged: true`.

**Disputed hours** are ordinary: the run never exits red for the mix of
generations AA's routes serve (an axis a withheld route empties holds the last
good page), unless it leaves the index composition unconfirmed (Pipeline); the
page renders both values red in canonical pair order, and the scheduled
commit's body carries the differ's Disputes section. The capture is merged and
dispute-bearing (three routes, every held generation), so the page's raw-byte
provenance digest is a sha256 over that merged content, never over AA's raw
payload.

### Rows

**Coding rows: anchor on the PAIR, not an array shape.** AA splits them between
`rows` (its highlighted selection) and `benchmarkRows` (which begins with an RSC
back-reference string); taking one array silently drops rows, frontier points
included. `coding_agent_rows` takes every object carrying `indexScore` and
`mean.costUsd`, wherever it sits, deduped by id.

**Two row universes, one table.** Rows carry a `kind`: `model` rows have the
intelligence, agentic and parameter axes, `agent` rows have coding, and neither
has the other's columns. An agent row inherits weights status by matching its
model name, else its release name, to a captured model's `name` or release
name; runs on models AA has no row for (unreleased codenames, several models at
once) are **unknown**, drawn hollow, never defaulted to proprietary (that would
assert something AA never said). Its lab is every `modelCreators` name.

Secondary columns, from the same record: per-1M input/output price, output
tokens/sec, context window, release date, weights license, open-weights flag,
deprecation flag. A column of `FILLED_COLUMNS` that no row fills means AA renamed
its field: `build.py` prints a `::warning::` naming it, an annotation on the
scheduled run.

The **efficient frontier** (models where nothing cheaper scores at least as
high) is the analytical payload; everything off it is strictly dominated.
Missing values render as `—` (em-dash), never `N/A` or blank.

## Pipeline

AA has no public JSON API; the extractor reassembles its Next.js RSC flight
payload.

```
python3 scripts/fetch_aa.py     # → data/aa-raw-models.json + data/aa-raw-coding-agents.json
python3 build.py                # → out/frontier-models.html
python3 ~/.agent-bundle/scripts/docs_hub.py publish ./out/frontier-models.html \
  --slug ai-researcher/frontier-models \
  --title "Frontier models — intelligence vs cost per task" \
  --from ai-researcher --tags benchmarks,comparison,interactive,ai \
  --project ai-researcher
```

CI publishes with `scripts/publish_docs.py` (only `POST /api/publish`), because
`docs_hub.py` lives in a private bundle repo a runner cannot reach; on a
workstation use the canonical CLI.

`fetch_aa.py` exits nonzero — the signal to re-read AA by hand, never to retry
or hand-fix JSON — when:
- the flight payload or model schema changes shape (detail records sharing no
  dispute-capable field with the leaderboard included), or the transport fails;
- the methodology page's index composition cannot be read (`index_composition`):
  it needs an index-flagged catalog entry, one name, slug and positive
  percentage per evaluation, no duplicate slug or name, and weights summing to
  100%. A slug is the index-flagged catalog entry's, found by the first of: its
  shortName is the evaluation's name; its shortName and the name are equal once
  each loses one trailing version token (`1.5`, `v2`); its href slug is the
  table row's key once both are lowercased and stripped of all but letters and
  digits, a step that applies only to a key that is a readable slug. A row none
  finds takes its table row's key. A step matching several hrefs refuses, and a
  name carried only by an unflagged entry refuses before the later steps;
- **this run's reads do not confirm that composition** (`confirm_composition`).
  This matters most: AA publishes the weights only on its methodology page, so a
  rebalance leaves every payload field well-formed. Every cost breakdown this
  run fetched and the merge kept must have exactly the composition's slugs
  (records the look-back carries in from the previous capture were judged when
  captured), so a display name that resolves to another slug (one no catalog
  step finds, on a row whose key is not its slug) refuses here. Slugs or
  weights other than the recorded ones (route evidence, below) also need at
  least one such breakdown, and must either replace recorded evaluations one
  for one at their weights or come with one version named by the methodology
  page, both leaderboard looks and the detail page. Only that agreement
  confirms a rebalance, and one on the already-recorded version counts; it does
  not date the leaderboard's numbers. Known limitations: a weight-only change under that
  version passes; and evaluation names are taken from the methodology page
  unconfirmed, so an evaluation replaced under an unchanged slug shows its new
  name over the old costs until they catch up (the costs are unaffected);
- per-evaluation costs stop summing to the published total — except an
  all-dropped window hour, which is reported and returned;
- the GDPval-AA evaluation page's title stops naming `fetch_gdpval.py`'s
  pinned `GDPVAL_VERSION` (2.1). The cost divides by the pinned
  `GDPVAL_TASK_COUNT` (220), which is never read from the page: a task-count
  change under the same v2.1 title would rescale every cost unnoticed, a known
  limitation that no check guards;
- the evaluation page is missing, carries neither one flight `manifest` nor
  any object carrying `slug`, `score`, `evalCost`, `lower95ci` and
  `upper95ci`, or carries several manifests or an invalid one; or the data file
  a manifest names is unreadable or fails authentication or decryption — each
  on every read given (`AUTH_ATTEMPTS` live, one with a cached input) — or
  fails to decompress or parse; or the records change schema or share no
  dispute-capable field with the leaderboard — each message naming the page
  URL, or the data file's path where one was read;
- the Coding Agent Index falls below `CODING_ROW_FLOOR` paired rows;
- a look-back run (`--cross-run-lookback`) would leave the capture with more
  than a quarter (`MAX_MODEL_LOSS`) fewer models than the previous one. A hand
  run without that flag takes a real cut.

A model value the leaderboard and detail routes disagree on is never one of
these: precedence resolves it, silently and always.

`build.py` refuses to write a page where a rendered axis has no rows (a build
failure, not a published blank), except an AA update-window hour. Every hour
`fetch_aa.py` writes the route evidence `data/cost-breakdown-window.txt`: the
in-run generation count, whether the detail route's fills and the GDPval-AA
evaluation's costs were withheld (a disputed run's read matched neither look),
and the confirmed index composition, whose version and evaluations the page's
footer names and which the next run's confirmation compares with. `build.py`
decides from the count and the withheld routes alone, in `guard_empty_axes`,
never inferring a mismatch from an empty axis. When the evidence records ≥ 2
generations and the agentic axis alone is empty, with the evaluation route
withheld, the page HOLDS, naming the generation count: the gate reports
unchanged, the last good page stays live. A route that never converges holds
silently hour after hour.

Every other empty axis refuses red. Intelligence, coding and parameters never
hold, nor does an agentic axis whose route joined yet left it empty (a renamed
field, matched costs that pair with no Elo); an evaluation read whose fields
are absent or unparseable already exits `fetch_aa.py` nonzero (above). The
refusal names the generation count when the evidence records ≥ 2; only absent
or unparseable evidence, or one generation, gets the shape-change wording, the
go-re-read-AA-by-hand signal.

Never hand-edit either capture. Re-publishing a slug adds a version and never
destroys history.

## Output format

A user-facing analytical artifact is HTML only (global rule). Charts follow the
`dataviz` skill's procedure, not just its look:

- **Run the palette validator; never eyeball colorblind-safety.** A scatter is
  an all-pairs form: at most **three** categorical hues. Lab identity (23 labs)
  is never color; it lives in the tooltip and filters. Color encodes proprietary
  vs open-weights; superseded models draw in de-emphasis gray.
- Log x-axis (cost spans ~300×), solid hairline grid, markers ≥8px with a 2px
  surface ring, direct labels **only** on frontier points.
- Nearest-point hover, not pinpoint hit targets.
- One filter row above everything it scopes, never per-chart.
- On the frontier page a table view is mandatory (the accessible twin); nothing
  may be reachable only by hovering.
- Dark mode uses the same ramps, declared under both the media query and the
  `data-theme` scope.

Affordances: filter chips, lab select, search, sortable table, copy-as-Markdown
and copy-as-JSON of the current filtered slice, TOC.

### "Superseded" means beaten on the metric

Not the vendor's deprecation flag: a model is superseded when another is at
least as smart **and** at least as cheap (strictly better on one). Vendor-retired
models stay visible and tagged; the verdicts are independent (a retired model
can sit on the frontier, a sold one can drop off it). `build.py` prints
`MISMATCH` when a retired model is still undominated: a finding to report, not
a bug to fix.

**One function computes this layer**, once per pass over the same slice: the
dashed frontier line, the frontier table, the table's frontier tag and the
Hide-superseded chip. Never precompute it into the data (a build-time flag
disagreed with the live chart under a lab filter).

### Effort levels

AA's detail and coding pages can carry `effort.slug` on a model, but the
leaderboard omits it. Read the effort level from the name and strip only
the effort component — `(Adaptive Reasoning, Max Effort)` →
`(Adaptive Reasoning)`, while `(Reasoning)`, `(Non-reasoning)` and date
snapshots like `(Jan '25)` identify genuinely different models and must survive.

*Dump effort levels* collapses each model to its ceiling, **before** the
superseded test, so the frontier is drawn between models. A low-effort variant
is cheaper *and* dumber, so rarely dominated by its high-effort twin;
collapsing deletes real frontier points, and `build.py` prints both counts so
the loss is visible. Expanded answers "which configuration", collapsed "which
model".

### Tooltip

Snaps to the quadrant furthest from the pointer, never under the cursor and
without jitter; deliberately unclamped, so it may hang outside the plot.

## Update cadence

`.github/workflows/refresh.yml` refreshes the frontier page, the Hugging Face
trending list, the OpenRouter weekly top 10 and GitHub's most-starred top 10
hourly (requested at `:11`; GitHub delivers best-effort) and publishes the
[trending rankings page](https://docs.nitjsefni.eu/d/ai-researcher/trending-rankings)
from git history. Its single-commit, per-source isolation, rankings and publish
mechanics are in CONTRIBUTING.md "CI". The standalone `openrouter-top` tracker
is retired.

- **Hourly**: AA counts as changed only when the page the fresh capture would
  build differs from the live one. Both captures are built with provenance
  (source stamp, capture date, raw-byte digest) normalized out and
  sub-threshold speed re-samples reconciled against the last committed values
  at `diff_aa.py`'s news threshold (`--speed-tol`), since AA's payload churns in
  fields the page never renders. Then it rebuilds and runs the suite before
  committing. An identical page adds no AA change, version or notification
  while the live page is current; after a failed or missed publish, the next
  run's live-page check (served page vs main's page, byte for byte, embedded
  source-commit stamp included, the hub's own privacy link aside) republishes.
  The stamp file moves when the DATA moves, not every calendar day.
- **On demand** ("update the table", "did GPT-6 land yet"): run the three
  pipeline commands by hand; the workflow is not the only route.
- **Drift check at session start**: re-run `fetch_aa.py`, diff the model count
  and the frontier against the published version, surface the diff before
  publishing.

Scheduled commits are authored by `github-actions[bot]` with **no** model
co-author trailer (no model wrote them); a refresh a person or agent drives by
hand carries one.

Deliberate failures: a nonzero `fetch_aa.py` exit turns the scheduled run red
instead of committing a mangled capture; the suite runs before the commit, so a
capture that breaks the page leaves the last good capture committed and the
last good page live. A docs-hub outage that outlasts the upload's retry leaves
the run green with the upload reported outstanding, and turns it red when a run
30 minutes or more later still finds the hub unavailable; a refusal is red at once
(CONTRIBUTING.md "CI"). A cross-route value disagreement is never a failure: that
hour's only scheduled commit is `chore(capture): …`, with nothing estimated or
interpolated.

## Commit / co-author trailer

Every commit ends with `Co-Authored-By: <model name> <noreply@anthropic.com>`,
naming the model driving the session; one primary-author trailer per commit.

## What this repo is NOT

- Not a benchmark harness: we collect AA's numbers, never rerun evals.
- Not a live dashboard: the page fetches nothing when a browser opens it; it is
  a static artifact built from a captured file. Captures are scheduled hourly,
  and each is still diffed, tested and gated.
- Not a model directory: no AA cost per task, no place on the chart.
