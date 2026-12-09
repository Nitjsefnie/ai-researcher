#!/usr/bin/env python3
"""Extract Artificial Analysis models from the leaderboard and detail routes.

artificialanalysis.ai is a Next.js app; scored records ship inside the embedded
RSC flight payload rather than via a public JSON API. Select the richest models
or initialModels array, not the lightweight model index.

Writes two captures, both from artificialanalysis.ai and nothing else:

  data/aa-raw-models.json         the model leaderboard WIDENED with a model
                                  detail page -- the leaderboard publishes
                                  every value it carries, and the detail route
                                  fills omitted fields and adds detail-only
                                  models, whose values can lag a generation
  data/aa-raw-coding-agents.json  the Coding Agent Index -- agent+model rows
                                  carrying indexScore and mean.costUsd on the
                                  SAME record, so no reweighting is needed

alongside data/captured-at.txt, the date the capture was taken.

Usage:  python3 scripts/fetch_aa.py [--html F] [--detail-html F]
        [--methodology-html F] [--agents-html F]
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import importlib
import json
import os
import pathlib
import re
import sys
import time
import typing

import fetch_http
import fetch_aa_parse
import fetch_gdpval

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent / "ci"))
download = importlib.import_module("download")

CODING_ROW_FLOOR = fetch_aa_parse.CODING_ROW_FLOOR
balanced_array = fetch_aa_parse.balanced_array
coding_agent_rows = fetch_aa_parse.coding_agent_rows
named_version = fetch_aa_parse.named_version
richest_models_array = fetch_aa_parse.richest_models_array

ROOT_FOR_IMPORT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_FOR_IMPORT))

from build import (  # noqa: E402  # pylint: disable=wrong-import-position
    ROUTE_EVIDENCE_NAME,
    SUM_TOLERANCE,
    gdpval_elo,
    merge_captures,
    read_index_composition,
    render_route_evidence,
)

URL = "https://artificialanalysis.ai/leaderboards/models"
# The leaderboard's payload was trimmed once, and it still omits licenceName,
# releaseDate, the parameter count and the per-evaluation cost breakdown. Those
# ship, on any model detail page, which embeds the whole corpus for its
# comparison widgets. The two routes are NOT the same generation, though: the
# detail corpus is MEASURED to lag the leaderboard, and the per-route generation
# timestamps do not identify the stale one -- a detail page regenerated later
# still embeds the older corpus (issue #200). So the leaderboard is the
# authority for models it lists: it publishes every value it carries, and the
# detail route fills omitted fields. capture also keeps detail-only models
# (issue #266); their values can lag. See merge_captures in build.py.
MODEL_DETAIL_URL = "https://artificialanalysis.ai/models/{slug}"
# The Coding Agent Index. This is a DIFFERENT AA product from the
# leaderboard's `codingIndex` field: it scores agent+model+harness
# combinations (Claude Code - Opus 5 (xhigh), Codex - GPT-6 Astra (max))
# rather than bare models. It is the only /agents/* route carrying a
# benchmark; the other six are marketing comparison pages with no index
# and no cost.
AGENTS_URL = "https://artificialanalysis.ai/agents/coding-agents"
# The Intelligence Index composition -- the evaluations, their weights and
# cost-breakdown slugs -- and its live version are read from THIS page (issues
# #220 and #455); no other page carries the weights.
METHODOLOGY_URL = "https://artificialanalysis.ai/methodology/intelligence-benchmarking"
UA = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126 Safari/537.36"
)
ROOT = pathlib.Path(__file__).resolve().parent.parent
OUT = ROOT / "data" / "aa-raw-models.json"
AGENTS_OUT = ROOT / "data" / "aa-raw-coding-agents.json"
# When the capture happened. build.py stamps this on the page, so it cannot be
# derived at build time: rebuilding an old capture tomorrow would relabel it with
# tomorrow's date, and the page's copy-as-JSON export would carry the lie too.
STAMP = ROOT / "data" / "captured-at.txt"

# The flight payload escapes the model array into JS string chunks.
CHUNK_RE = re.compile(r'self\.__next_f\.push\(\[1,("(?:[^"\\]|\\.)*")\]\)')

# One page-fetch ATTEMPT's stall bound -- urlopen's socket timeout, the most a
# single attempt may stall before the retry (issue #154) declares it dead and
# backs off. Tighter than the pre-#154 90 s on purpose: with the retry as the
# recovery path a stall costs one attempt instead of the whole page.
FETCH_TIMEOUT_SECONDS = 25
# The page-fetch retry (issue #154): a transient upstream answer -- HTTP
# 429, a 5xx, a timeout, a dropped connection -- is retried inside download.py's
# backoff window (5 s, doubling) cut to PAGE_WINDOW_SECONDS (issue #426): the
# window that still starts PAGE_ATTEMPTS attempts when every one stalls its full
# FETCH_TIMEOUT_SECONDS, (3 - 1) * 25 + 5 + 10 = 65 s; quicker failures fit
# more. A non-retryable 4xx is an ANSWER, not an outage, and fails on attempt
# 1; the classifier's precedent is dependency-audit's retry (issue #128).
#
# Against refresh.yml's timeout-minutes: 30 (1800 s), sized for a FULL run:
# checkout, installs, browser suite, build, commit, publish. A page fetch ends
# by 65 + 25 = 90 s (the last attempt may start at 65 s and stall 25 s). The
# capture's worst case is nine fetches at that bound (the methodology
# page, two spaced leaderboard looks, the detail page, the coding agents, and
# the GDPval-AA page and data, fetch_gdpval.AUTH_ATTEMPTS times), 810 s, plus
# the dispute-look spacing wait and AUTH_REREAD_SECONDS (180 s each): 1170 s,
# if every fetch succeeds slowly; transport exhaustion exits in one page bound,
# GDPval-AA's after a re-read. These are per-attempt BOUNDS: a slow-drip body
# can exceed a timeout.
PAGE_ATTEMPTS, PAGE_BACKOFF_SECONDS = 3, download.BACKOFF_SECONDS
PAGE_WINDOW_SECONDS = (PAGE_ATTEMPTS - 1) * FETCH_TIMEOUT_SECONDS + sum(PAGE_BACKOFF_SECONDS * 2 ** k for k in range(PAGE_ATTEMPTS - 1))

# Issue #208: AA's two routes can serve two different generations of the
# corpus at once, and a single leaderboard read takes whichever half is
# cached at that instant. So each run reads the leaderboard TWICE, this
# many seconds apart -- far enough that the two reads land on different
# Vercel cache generations when a window is live -- plus the detail page.
# The spacing is a lower bound on how long an update stays detectable, not
# a retry: both looks are published, both are kept when they disagree.
DISPUTE_LOOK_SPACING_SECONDS = 180

# Fields that NEVER go red and never identify a generation: AA's speed and
# latency family re-samples every hour BY DESIGN (median/quartile output
# speed, time-to-first-token, end-to-end latency, and the timescale chart
# data built from them), so two looks of the SAME generation routinely
# disagree on them and a dispute raised on that movement would hold the
# page red permanently. The set is hardcoded and never widened silently:
# a new speed-shaped field starts as a generation-identity difference that
# never reds (it is not dispute-capable) and joins this set only by a
# reviewed change to this constant.
NEVER_RED_FIELDS = frozenset({
    "endToEndResponseTime",
    "intelligenceIndexTimePerTask",
    "medianEndToEndResponseTimeSeconds",
    "medianOutputTokensPerSecond",
    "medianReasoningTimeSeconds",
    "medianTimeToFirstAnswerTokenSeconds",
    "medianTimeToFirstTokenSeconds",
    "quartile25OutputTokensPerSecond",
    "quartile25TimeToFirstTokenSeconds",
    "quartile75OutputTokensPerSecond",
    "quartile75TimeToFirstTokenSeconds",
    "timeToFirstAnswerToken",
    "timeToFirstChunkVariance",
    "timescaleData",
})

# The record fields a DISPUTE-CAPABLE value can come from -- the variant
# axes' own sources. Everything else is canonical-first silent: a field
# outside this list never renders twice, so two published values for it
# are not a dispute (the canonical generation's value simply wins).
DISPUTE_CAPABLE = ("intelligenceIndex", "intelligenceIndexCostPerTask",
                   "contextWindowTokens", "price1mInputTokens",
                   "price1mOutputTokens", fetch_gdpval.COST_FIELD)


def fill_gdpval_elo(plain, record):
    """Fill `plain`'s missing Elo from `record` the way a top-level field fills
    (a missing marker is a fill, never a winner), writing back where
    gdpval_elo reads it; other nested scores are left alone."""
    elo = gdpval_elo(record)
    if normalize_for_comparison(gdpval_elo(plain)) is not None or normalize_for_comparison(elo) is None:
        return
    if isinstance(plain.get("scores"), dict):
        plain["scores"] = {**plain["scores"], "gdpval-aa-normalized": elo}
    else:
        plain["gdpval"] = elo


def _sleep(seconds: float) -> None:
    """The wait between re-read attempts, as a seam so tests can record the
    waits without sleeping."""
    time.sleep(seconds)


# The pages whose own citations Capture.cited holds, in the order read.
CITING_PAGES = ("first leaderboard look", "model detail page", "second leaderboard look")

# The per-evaluation costs are the index weights already applied, so they sum
# to the published total within SUM_TOLERANCE, merge_captures' own constant.


def fetch_html(cached: str | None, url: str = URL) -> str:
    """The page text, from the pinned copy or a bounded set of live attempts.

    Each page carries its own bounded retry (issue #154): a transient answer is
    retried inside PAGE_WINDOW_SECONDS of download.py's backoff window, and
    the refusal -- exhaustion or a non-retryable 4xx -- is the same one-line
    guarded exit as before the retry existed.
    """
    if cached:
        return pathlib.Path(cached).read_text(encoding="utf-8", errors="replace")
    body = fetch_http.fetch_bytes(url, {"User-Agent": UA}, FETCH_TIMEOUT_SECONDS, window=PAGE_WINDOW_SECONDS, sleep=_sleep)
    return body.decode("utf-8", errors="replace")


def flight_payload(html: str, page: str = "page") -> str:
    chunks = CHUNK_RE.findall(html)
    if not chunks:
        sys.exit(f"no flight chunks found -- {page} structure changed")
    return "".join(json.loads(c) for c in chunks)


def methodology_version(page: str) -> str | None:
    """The version the methodology page names, or None with a note: absence
    proves nothing, and confirm_composition decides what it leaves unconfirmed."""
    version = named_version(page)
    if version is None:
        # BOTH streams: the refresh's capture step tees only stdout into its
        # log on a green run, stderr on the failure branch alone.
        note = ("the methodology page named no Intelligence Index version, which proves "
                f"nothing -- if AA moved the version, re-read {METHODOLOGY_URL} by hand")
        print(note, file=sys.stderr)
        print(note)
    return version


class IndexPage(typing.NamedTuple):
    version: str | None
    composition: list


def read_index(cached: str | None) -> IndexPage:
    """The methodology page's version and suite."""
    page = fetch_html(cached, METHODOLOGY_URL)
    return IndexPage(methodology_version(page),
                     fetch_aa_parse.index_composition(flight_payload(page, METHODOLOGY_URL), METHODOLOGY_URL))


def read_models(cited: list, cached: str | None, url: str = URL) -> list[dict]:
    """A page's model records; the index version it names joins `cited`."""
    page = fetch_html(cached, url)
    cited.append(named_version(page))
    return richest_models_array(flight_payload(page))


def label(m: dict) -> str:
    """How a guard names the offending model.

    Deliberately not `name` alone: these messages fire precisely WHEN AA's
    schema moved, and `name` is one of the fields it has already deleted once
    -- which turned a real diagnostic into "None: cost breakdown lost its
    evaluations". `slug` is the join key, so it is the last thing to go.
    """
    for key in ("slug", "name", "shortName"):
        value = m.get(key)
        if isinstance(value, str) and value:
            return value
    return "<unidentifiable model>"


def confirm_composition(captured: Capture, recorded: tuple[str | None, list] | None) -> None:
    """Refuse a methodology composition this run's own reads do not confirm.

    Every breakdown this run fetched has exactly its slugs (records carried
    from the previous capture were judged when captured). The payload carries
    no weights, so beyond that a composition is confirmed by having the
    recorded slugs and weights or, given such a breakdown, by replacing recorded
    slugs one for one at their weights or by the one version every page names.
    """
    weights = {slug: weight for slug, weight, _ in captured.composition}
    breakdowns = []
    for m in captured.fetched:
        outer = m.get("intelligenceIndexCostPerTask")
        evaluations = outer.get("evaluations") if isinstance(outer, dict) else None
        if isinstance(evaluations, list):
            breakdowns.append((label(m), {e.get("slug") for e in evaluations if isinstance(e, dict)}))
    for name, slugs in breakdowns:
        if slugs != weights.keys():
            sys.exit(
                f"{name}: cost breakdown slugs left the methodology page's -- missing "
                f"{sorted(weights.keys() - slugs)}, unexpected {sorted(slugs - weights.keys(), key=str)}. "
                f"The costs and the composition name different evaluations: re-read {METHODOLOGY_URL}.")
    old = {slug: weight for slug, weight, _ in recorded[1]} if recorded else {}
    if weights == old:
        return
    if not breakdowns:
        sys.exit("the Intelligence Index composition is not the recorded one and no fetched cost breakdown "
                 f"confirms its evaluations: re-read {METHODOLOGY_URL}.")
    kept = weights.keys() & old.keys()
    if all(weights[slug] == old[slug] for slug in kept) and sorted(weights.values()) == sorted(old.values()):
        return
    named = dict(zip(("methodology page", *CITING_PAGES), (captured.version, *captured.cited)))
    if captured.version is None or set(named.values()) != {captured.version}:
        sys.exit(
            "the Intelligence Index composition is not the recorded one, nor a one-for-one replacement in it, and "
            "the pages do not all name one index version: "
            + ", ".join(f"{page} {f'v{version}' if version else 'no version'}" for page, version in named.items())
            + f". Costs of another composition would publish under this one: re-read {METHODOLOGY_URL}.")


def check_cost_breakdown(models: list[dict]) -> tuple[int, list[str]]:
    """Every usable cost breakdown is well-formed and sums to its total.

    Returns (models carrying a usable breakdown, models whose breakdown
    merge_captures DROPPED). The second is not an error: a detail-route
    breakdown that does not sum to the leaderboard's total is not that total's
    breakdown, so the merge leaves the leaderboard's number alone until the
    routes converge (issue #200). When the merge dropped EVERY breakdown, the
    hour is a cross-generation window the merge is holding honest through, not
    a schema change: it is reported and returned as (0, dropped). These are
    whole-union validation counts, reported in the capture log; the build's
    hold reads the route evidence main() records instead (issue #441).
    """
    checked = 0
    dropped: list[str] = []
    for m in models:
        outer = m.get("intelligenceIndexCostPerTask")
        if not isinstance(outer, dict):
            if isinstance(outer, (int, float)) and not isinstance(outer, bool):
                dropped.append(label(m))
            continue
        evaluations = outer.get("evaluations")
        total = (outer.get("cost") or {}).get("total")
        if not isinstance(evaluations, list) or not isinstance(total, (int, float)):
            sys.exit(f"{label(m)}: cost breakdown lost its evaluations or total "
                     "-- schema changed")
        summed = sum(e["weightedCostPerTask"] for e in evaluations
                     if isinstance(e, dict)
                     and isinstance(e.get("weightedCostPerTask"), (int, float)))
        if abs(summed - total) > SUM_TOLERANCE * max(1.0, abs(total)):
            sys.exit(
                f"{label(m)}: per-evaluation costs sum to {summed!r} but the "
                f"published total is {total!r} -- the parts no longer make up the "
                "whole, so AA changed what the breakdown contains."
            )
        checked += 1
    if not checked:
        if dropped:
            # The merge dropped every breakdown, so nothing is left to check.
            # That is a window, not a schema change: AA's two routes are
            # serving two generations and the merge is refusing to decompose
            # one generation's total with another's breakdown. Reported and
            # returned, never refused -- during a window the refresh
            # publishes from the fresh route or leaves the page as-is, and
            # only a real schema change fails the capture (issue #217).
            print(
                f"every model's cost breakdown was dropped as another "
                f"generation's ({len(dropped)} model(s), first "
                f"{dropped[0]!r}) -- AA's leaderboard and detail routes are "
                "serving two generations at once; nothing is wrong with the "
                "schema, and the page will recover on its own once they "
                "converge"
            )
            return 0, dropped
        sys.exit("no model carries a cost breakdown -- schema changed")
    return checked, dropped


def detail_host_slug(models: list[dict]) -> str:
    """Which model's page to pull the corpus from.

    A detail page lists every model EXCEPT the one it is about, so whichever
    slug is picked loses its detail-only fields. Picking one with no measured
    cost per task makes that free: without a cost it cannot appear on any
    chart, so the loss is confined to table columns the merge back-fills from
    the leaderboard anyway. Sorted, so the choice -- and therefore the capture
    -- is stable between runs instead of churning the diff.
    """
    def measured(m):
        # Two shapes: the object {"cost": {"total": x}, ...} on the detail
        # route, and a bare number -- just the total -- on the leaderboard
        # since AA flattened it. Either means AA spent money on this model.
        # AA writes ABSENT fields as the string "$undefined", which is why
        # the type checks are explicit rather than truthiness.
        outer = m.get("intelligenceIndexCostPerTask")
        if isinstance(outer, (int, float)):
            return True
        cost = outer.get("cost") if isinstance(outer, dict) else None
        total = cost.get("total") if isinstance(cost, dict) else None
        return isinstance(total, (int, float))

    slugged = [m for m in models if isinstance(m.get("slug"), str)]
    unpriced = sorted(m["slug"] for m in slugged if not measured(m))
    if not unpriced:
        sys.exit("every model carries a cost -- no free detail host; schema changed" if slugged else "no model record carries a slug (read from slug, then release.slug) -- schema changed")
    return unpriced[0]


# The dispute layer (issues #208 and #211). Detection is IN-RUN -- the two
# spaced leaderboard looks are compared on their shared slugs over the
# leaderboard field universe, and a disagreement holds BOTH generations in
# the capture rather than picking one -- plus a CROSS-RUN presence
# look-back (cross_run_presence_merge below): the hourly refresh passes
# --cross-run-lookback, and a model present in the previous committed
# capture's firm set and absent from this run's own fetch, or the reverse,
# is merged and marked disputed the same way, because a flip that happens
# between runs is invisible to any number of in-run looks.


def _number(value):
    """The value when it is a published number, else None. AA writes absent
    fields as the string "$undefined" and unmeasured ones as null; neither
    is a number to plot."""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return value
    return None


def normalize_for_comparison(value):
    """One comparison form for a published value.

    The missing markers AA writes -- null, the empty string, the literal
    "$undefined" -- fold to ONE marker, so a look that stopped carrying a
    field is a fill and never a dispute; a cost object compares as the
    scalar of its own cost.total, so the leaderboard's flattened shape and
    the detail route's full object compare equal whenever they publish the
    same measurement. Everything else compares as itself, recursively.
    """
    if value is None or value == "" or value == "$undefined":
        return None
    if isinstance(value, dict):
        cost = value.get("cost")
        if isinstance(cost, dict) and "total" in cost:
            return normalize_for_comparison(cost.get("total"))
        return {k: normalize_for_comparison(v) for k, v in sorted(value.items())}
    if isinstance(value, list):
        return [normalize_for_comparison(v) for v in value]
    return value


def generation_key(records: list[dict], universe: set[str], order: str = "slug") -> str:
    """One corpus generation's fingerprint: a 16-hex sha256 prefix over the
    `order`-sorted records normalized on `universe - NEVER_RED_FIELDS`.

    Equal keys mean every shared field carries the same published value,
    so grouping the reads by key is the dispute test; the speed and latency
    family is excluded first, because it moves every hour by design and
    never means a generation. The key is order-stable: records are sorted
    by `order` and the field dict is built in sorted order, so two runs that
    read the same bytes compute the same key.
    """
    fields = sorted(universe - NEVER_RED_FIELDS - {CARRIED_DETAIL_KEY})
    normalized = [
        {f: normalize_for_comparison(rec.get(f)) for f in fields}
        for rec in sorted((r for r in records if isinstance(r, dict)),
                          key=lambda r: str(r.get(order, "")))
    ]
    blob = json.dumps(normalized, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:16]


def leaderboard_universe(looks: list[list[dict]]) -> set[str]:
    """Every field carried by at least one leaderboard look -- the field set
    generation comparisons run on. The detail-only fields (parameters,
    licence, release date, the per-evaluation cost breakdown) are absent by
    construction: they are computed from the leaderboard reads alone.
    """
    universe: set[str] = set()
    for look in looks:
        for rec in look:
            if isinstance(rec, dict):
                universe.update(rec)
    return universe - {CARRIED_DETAIL_KEY}


def _cost_total(record):
    """The record's measured cost total in either published shape: the bare
    scalar AA flattened the leaderboard to, or the object's cost.total."""
    outer = record.get("intelligenceIndexCostPerTask")
    total = _number(outer)
    if total is None and isinstance(outer, dict):
        cost = outer.get("cost")
        if isinstance(cost, dict):
            total = _number(cost.get("total"))
    return total


def variant_fields(record) -> dict:
    """The per-generation flat map the page renders from: {"ii", "cost",
    "gdpval", "gdpvalCost", "ctx", "pin", "pout"}, absent keys absent.
    """
    fields: dict = {}
    ii = _number(record.get("intelligenceIndex"))
    if ii is not None:
        fields["ii"] = ii
    total = _cost_total(record)
    if total is not None:
        fields["cost"] = total
    elo = _number(gdpval_elo(record))
    if elo is not None:
        fields["gdpval"] = elo
    gdpval_cost = _number(record.get(fetch_gdpval.COST_FIELD))
    if gdpval_cost is not None:
        fields["gdpvalCost"] = gdpval_cost
    ctx = _number(record.get("contextWindowTokens"))
    if ctx is not None:
        fields["ctx"] = ctx
    pin = _number(record.get("price1mInputTokens"))
    if pin is not None:
        fields["pin"] = pin
    pout = _number(record.get("price1mOutputTokens"))
    if pout is not None:
        fields["pout"] = pout
    return fields


def _dispute_columns(record):
    """The record's dispute-capable values, normalized, in DISPUTE_CAPABLE
    order -- one column per field for the pairwise conflict test."""
    return ([normalize_for_comparison(record.get(f)) for f in DISPUTE_CAPABLE]
            + [normalize_for_comparison(gdpval_elo(record))])


def _conflicting(values) -> bool:
    """Whether two PUBLISHED values in one field's column differ.

    The missing marker never conflicts: absent/null/""/"$undefined" fold to
    one marker, so a look that stopped carrying a field is a fill, and a
    model a look did not price is not a dispute with one that did.
    """
    for i, a in enumerate(values):
        if a is None:
            continue
        for b in values[i + 1:]:
            if b is not None and a != b:
                return True
    return False


def cross_generation_merge(corpora: list[list[dict]], universe: set[str] | None = None) -> list[dict]:
    """Union the per-generation corpora by slug and hold every generation.

    The corpora arrive in any order; canonical order is ASCENDING
    generation_key, so corpora with differing keys give identical bytes
    whichever look a run read first (corpora ranking equal keep input
    order -- the one shape a disputed run cannot reach, since presence
    and value disagreements both imply differing keys). A record's plain
    fields are the first CARRYING variant's --
    the canonical generation's published value where that generation
    carries the record, filled only where that record lacks the field (a
    missing marker is a fill, never a winner).
    When any record is disputed -- by a value conflict on its
    dispute-capable fields, or by PRESENCE, one generation carrying the
    model and another not (issue #211) -- EVERY record gets genVariants:
    one entry per ranked corpus, padded to the run's generation count
    with the empty map at every position whose corpus does not carry the
    record (`{}` = this generation does not carry this model), whose
    fields are that generation's own values -- so the page's dispute
    layer can hold the whole run red; otherwise the corpus is exactly
    the single-generation union and no genVariants key exists.

    Identity/flag fields and every field outside DISPUTE_CAPABLE are
    never disputed: they render the canonical generation's value, silent.
    """
    if universe is None:
        universe = leaderboard_universe(corpora)
    ranked = sorted(corpora, key=lambda c: generation_key(c, universe))
    by_slug = [{m["slug"]: m for m in corpus if isinstance(m.get("slug"), str)}
               for corpus in ranked]
    slugs = sorted(set().union(*by_slug))
    rows = []
    disputed = False
    for slug in slugs:
        present = [(i, by_slug[i][slug]) for i in range(len(ranked))
                   if slug in by_slug[i]]
        plain = dict(present[0][1])
        for _, rec in present[1:]:
            for k, v in rec.items():
                if ((k not in plain or normalize_for_comparison(plain[k]) is None)
                        and normalize_for_comparison(v) is not None):
                    plain[k] = v
            fill_gdpval_elo(plain, rec)
        columns: list = []
        if len(present) > 1:
            columns = list(zip(*[_dispute_columns(rec) for _, rec in present]))
        record_disputed = ((len(present) < len(ranked))
                           or (len(present) > 1
                               and any(_conflicting(list(col))
                                       for col in columns)))
        disputed = disputed or record_disputed
        rows.append((plain, [by_slug[i][slug] if slug in by_slug[i] else None
                             for i in range(len(ranked))]))
    if not disputed:
        return [plain for plain, _ in rows]
    return [dict(plain, genVariants=[variant_fields(rec) if rec is not None
                                     else {} for rec in recs])
            for plain, recs in rows]


# The synthetic key a record merged from the PREVIOUS committed capture
# carries (issue #211's cross-run half): this run's own fetch did not serve
# the model; the record is the previous generation's, held across the run
# boundary. The next run strips it when it reads its own look-back -- the
# model's presence in that file is dispute state, not serving evidence --
# and that is what lets a stable retirement settle within one further hour:
# a look-back that pinned a model disputed forever would be wrong.
CROSS_RUN_KEY = "crossRunMerged"
CARRIED_DETAIL_KEY = "carriedDetailFills"
SYNTHETIC_FIELDS = frozenset({"genVariants", CROSS_RUN_KEY, CARRIED_DETAIL_KEY})
GENERATION_STATE_FILE = "aa-generation-state.json"
REMEMBERED_GENERATION_LIMIT = 1000
HELD_SPEED_FIELDS = frozenset({
    "medianOutputTokensPerSecond", "intelligenceIndexTimePerTask",
})
HELD_FIELDS = frozenset(DISPUTE_CAPABLE) | HELD_SPEED_FIELDS | {"scores", "gdpval"} | {
    "slug", "name", "shortName", "modelCreatorName", "parameters",
    "isOpenWeights", "deprecated", "isReasoning", "intelligenceIndexIsEstimated",
    "licenseName", "releaseDate", CROSS_RUN_KEY,
}


def _today() -> dt.date:
    return dt.date.today()


def revisit_key(records: list[dict]) -> str:
    # The Elo joins under its own key, so a nested-only change is a new
    # generation; a corpus carrying no Elo keeps its earlier fingerprint.
    if all(gdpval_elo(r) is None for r in records):
        return generation_key(records, set(DISPUTE_CAPABLE))
    return generation_key([dict(r, gdpval=gdpval_elo(r)) for r in records],
                          set(DISPUTE_CAPABLE) | {"gdpval"})


def remember_generation(state, key):
    if key not in state["remembered"]:
        state["remembered"].append(key)
        state["remembered"] = state["remembered"][-REMEMBERED_GENERATION_LIMIT:]
    state["last"] = key


def load_generation_state(prev_records):
    """Read tracked state, or bootstrap a missing-state checkout from its capture.

    The checked-in seed uses this fallback so quiet refreshes restore a
    tracked state file instead of leaving an untracked bootstrap behind.
    """
    path = OUT.with_name(GENERATION_STATE_FILE)
    if path.exists():
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (ValueError, OSError) as exc:
            sys.exit(f"{path}: generation state does not read back as JSON ({exc})")
    state = {"remembered": [], "last": None, "held": None}
    if prev_records:
        remember_generation(state, revisit_key(prev_records))
    return state


def held_records(records):
    out = []
    for rec in sorted(records, key=lambda r: r.get("slug", "")):
        saved = {k: rec[k] for k in sorted(HELD_FIELDS) if k in rec}
        cost = saved.get("intelligenceIndexCostPerTask")
        if isinstance(cost, dict):
            saved["intelligenceIndexCostPerTask"] = {
                "cost": {"total": _cost_total(rec)},
                "evaluations": [
                    {k: e[k] for k in ("slug", "weightedCostPerTask") if k in e}
                    for e in cost.get("evaluations", []) if isinstance(e, dict)],
            }
        out.append(saved)
    return out


def render_revisit_hold(held, current):
    """Freeze held fields; retain every other field from the current capture."""
    corpora = [held["generations"][key] for key in sorted(held["generations"])]
    by_slug = [{r["slug"]: r for r in corpus} for corpus in corpora]
    current_by_slug = {r["slug"]: r for r in current}
    out = []
    for slug in sorted(set().union(*by_slug)):
        carried = [corpus[slug] for corpus in by_slug if slug in corpus]
        plain = {k: v for k, v in current_by_slug.get(slug, {}).items()
                 if k not in HELD_FIELDS}
        plain.update(carried[0])
        for rec in carried[1:]:
            for key, value in rec.items():
                if (key not in HELD_SPEED_FIELDS
                        and normalize_for_comparison(plain.get(key)) is None
                        and normalize_for_comparison(value) is not None):
                    plain[key] = value
            fill_gdpval_elo(plain, rec)
        plain["genVariants"] = [variant_fields(corpus[slug]) if slug in corpus else {}
                                for corpus in by_slug]
        out.append(plain)
    return out, corpora


def revisit_merge(models, prev_records, run_corpora, state):
    """Re-bootstrap a stale no-hold last from the previous capture before
    applying the revisit rules; append that key only if it is absent.
    In-run disagreements leave the remembered state unchanged.
    """
    held = state["held"]
    action = "ordinary"
    render_held = False
    if len(run_corpora) != 1:
        render_held = bool(held) and all(
            revisit_key(c) in held["generations"] for c in run_corpora)
    else:
        if not held and prev_records:
            previous_key = revisit_key(prev_records)
            if state["last"] != previous_key:
                remember_generation(state, previous_key)
        key = revisit_key(models)
        if held and key in held["generations"]:
            render_held = True
        elif key not in state["remembered"]:
            action = "hold ended" if held else "new"
            remember_generation(state, key)
            state["held"] = held = None
        elif held:
            held["generations"][key] = held_records(models)
            action, render_held = "joined", True
        elif key != state["last"]:
            held = {"since": _today().isoformat(), "generations": {
                state["last"]: held_records(prev_records),
                key: held_records(models),
            }}
            state["held"] = held
            action, render_held = "hold entered", True
    if held and (_today() - dt.date.fromisoformat(held["since"])).days > 7:
        print(f"WARNING: cross-run generation hold older than 7 days "
              f"(held since {held['since']})")
    if render_held:
        models, run_corpora = render_revisit_hold(held, models)
        if action == "ordinary":
            action = "held"
    return models, run_corpora, render_held, action


class CrossRun(typing.NamedTuple):
    """The cross-run presence layer's summary for one capture (issue #211):
    the slugs each presence direction caught, sorted. `dropped` -- the
    previous capture's firm set carries them, this run's fetch does not;
    merged back and marked. `readded` -- this run serves them, the firm set
    lacks them; kept, disputed by the empty previous-generation slot."""

    dropped: list
    readded: list


def cross_run_presence_merge(models, prev_records, run_corpora):
    """Issue #211's cross-run half (Overseer ruling, 2026-10-06, on the
    reopened issue): a model present in the previous committed capture and
    absent from this run's own fetch -- or the reverse -- is MERGED and
    marked disputed, never quietly dropped or re-added, so the published
    set does not flip hour to hour. Presence-only: the previous corpus
    participates only through the diff slugs, so a shared model raises no
    cross-run value dispute and takes no previous-generation slot.

    A record the previous capture held only by CROSS_RUN_KEY is dispute
    state, not serving evidence: it neither merges nor disputes again, and
    the model settles out the first hour AA still does not serve it --
    the settling bound one-capture-back demands.

    The previous capture's records are read canonically: genVariants and
    the marker stripped, the plain fields being that generation's view.
    `run_corpora` are the run's own per-generation corpora in the order
    the in-run merge ranked them; the previous generation's slot is
    positioned among them by ascending generation_key over the joint
    field universe.
    """
    canonical: dict[str, dict] = {}
    firm: set[str] = set()
    for rec in prev_records:
        if not isinstance(rec, dict):
            continue
        slug = rec.get("slug")
        if not isinstance(slug, str) or not slug:
            continue
        canonical[slug] = {k: v for k, v in rec.items()
                           if k not in SYNTHETIC_FIELDS}
        if not rec.get(CROSS_RUN_KEY):
            firm.add(slug)

    current_slugs = {m.get("slug") for m in models}
    dropped = sorted(firm - current_slugs)
    readded = sorted(current_slugs - firm)
    # An unusable previous capture holds no presence evidence: an empty
    # file, or one whose records all lack a usable slug or all carry the
    # marker, would read every slug as a readd against it -- the wrong
    # reading of a file the layer cannot key, not a dispute to hold.
    if not prev_records or not firm or not (dropped or readded):
        return models, CrossRun([], [])

    prev_corpus = [canonical[slug] for slug in dropped]
    universe = leaderboard_universe(run_corpora + [prev_corpus])
    run_keys = [generation_key(c, universe) for c in run_corpora]
    prev_key = generation_key(prev_corpus, universe)
    # The previous generation's rank among the run's own: how many run
    # corpora rank before it. A key tie with a run corpus is an identical
    # generation, and either position renders identically.
    prev_position = sum(1 for k in run_keys if k < prev_key)

    readded_set = set(readded)
    out = []
    for m in models:
        if m.get("slug") not in readded_set:
            out.append(m)
            continue
        m = dict(m)
        run_slots = list(m.get("genVariants") or []) or [variant_fields(m)]
        m["genVariants"] = (list(run_slots[:prev_position]) + [{}]
                            + list(run_slots[prev_position:]))
        out.append(m)
    for slug in dropped:
        base = dict(canonical[slug])
        base[CROSS_RUN_KEY] = True
        base["genVariants"] = ([{}] * prev_position
                               + [variant_fields(canonical[slug])]
                               + [{}] * (len(run_corpora) - prev_position))
        out.append(base)
    return out, CrossRun(dropped, readded)


def carry_detail_fills(models, prev_records, universe):
    """Fill withheld detail keys after every generation/presence decision.

    Current values win through merge_captures, including its SUM_TOLERANCE
    guard on a carried breakdown under the current total (issue #303).
    Leaderboard-key absences remain serving movement, never old fills.
    """
    previous = {r["slug"]: r for r in prev_records
                if isinstance(r, dict) and isinstance(r.get("slug"), str)}
    out = []
    for record in models:
        slug = record.get("slug")
        if not isinstance(slug, str) or slug not in previous:
            out.append(record)
            continue
        extra = {k: v for k, v in previous[slug].items()
                 if k not in SYNTHETIC_FIELDS and (k not in universe or (
                     k == "intelligenceIndexCostPerTask" and k in record))}
        # The cost key may already carry a total; its missing nested parts
        # are fills too, subject to merge_captures' breakdown-vs-total guard.
        extra["slug"] = slug
        merged = merge_captures([record], [extra])[0]
        carried = sorted(k for k in extra
                         if k not in record or (isinstance(merged[k], dict)
                                                and merged[k] != record[k]))
        if carried:
            merged[CARRIED_DETAIL_KEY] = carried
        out.append(merged)
    return out


def write_atomic(path: pathlib.Path, text: str) -> None:
    """Stage `text` in a temp file beside `path`, then os.replace it in.

    A crash mid-write (ENOSPC, a killed runner) used to leave a truncated
    file where the previous good capture -- the one the page builds from
    and that is committed -- used to be (issue #66). The staging file lives
    in the destination's own directory so the rename never crosses a
    filesystem, and carries the pid so two concurrent fetches cannot stage
    onto the same file. On any failure the staging file is removed and the
    previous capture is left byte-intact.
    """
    staged = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    try:
        staged.write_text(text, encoding="utf-8")
        os.replace(staged, path)
    except BaseException:
        staged.unlink(missing_ok=True)
        raise


class Capture(typing.NamedTuple):
    """One capture's merged model corpus, and the reads it was stitched from.

    `host` and `version` are what the capture log names: which model detail
    page filled the gaps, and which Intelligence Index the costs belong to.
    `version` is None when the methodology page named no index version at
    all (issue #220), and the log says so rather than interpolating a
    version where none was found.
    `generations` counts distinct generation fingerprints observed in-run
    across the leaderboard and detail reads, plus a disputed run's
    evaluation read that matches neither look. `disputed` says the written
    corpus carries genVariants, including cross-run presence and revisit
    holds; it can be true even when this run's two looks agree.
    `detail_withheld` and `evaluation_withheld` say a disputed run's detail
    or evaluation read matched neither look, so no generation took its
    fills or costs; main() records them, with `generations`, as the route
    evidence the build's hold reads (issue #441). `composition` is the
    methodology page's index suite and `cited` the version each of
    CITING_PAGES names, None for none: what confirm_composition judges.
    """

    models: list
    host: str
    version: str | None
    generations: int
    disputed: bool
    # The cross-run presence layer's summary (issue #211); empty when the
    # look-back was not engaged or found no presence diff.
    cross_run: CrossRun = CrossRun([], [])
    revisit_action: str | None = None
    detail_withheld: bool = False
    evaluation_withheld: bool = False
    fetched: tuple = ()  # this run's reads, before any cross-run layer
    composition: tuple = ()
    cited: tuple = (None,) * len(CITING_PAGES)


def capture(cached_base: str | None, cached_detail: str | None,
            cached_methodology: str | None,
            prev_records: list | None = None,
            revisit_state: dict | None = None, *,
            gdpval_loader: typing.Callable[[], fetch_gdpval.Evaluation | None] | None = None) -> Capture:
    """Fetch the routes fresh, parse each from its own bytes, and merge.

    The methodology page is read FIRST, so an unreadable composition fails
    before the GDPval route or leaderboard reads (issue #220).

    detail_host_slug is computed from THIS leaderboard's own rows: the detail
    page is chosen for what its page excludes, so the corpus must never be
    paired with a host picked from a different read. The merge is
    merge_captures', and its rule is the whole contract: the leaderboard's
    value wins wherever both routes carry a field, and the detail route fills
    only what the leaderboard omits on shared models (issue #200).

    Issue #208 adds the second, spaced leaderboard look. The DISPUTE DECISION
    compares THE LOOKS on their shared slugs over the leaderboard universe:
    a run whose looks agree is one generation and merges exactly as before,
    byte for byte. A run whose looks disagree holds both -- each generation's
    corpus is that generation's own look, widened by the detail page only
    when the detail corpus IS that generation, and stitched by
    cross_generation_merge. The detail route is ONE generation's snapshot:
    it never raises a dispute by itself (a stale detail corpus is the known,
    precedence-handled state of issue #200) and it fills the generation it
    belongs to.

    Issue #266 adds detail-only records after the in-run comparison, before
    either cross-run layer. Their single-source values can lag a generation;
    they have no in-run variants and cannot change the leaderboard dispute.
    creator.name fills an absent modelCreatorName only on these records.

    Issue #211 adds the cross-run look-back: when `prev_records` is passed,
    a model present in the previous committed capture's firm set and absent
    from this run's fetch -- or the reverse -- is merged and marked
    disputed on top of whatever the in-run layer held; see
    cross_run_presence_merge.

    Optional `revisit_state` enables cross-run revisit tracking and is
    mutated on clean-run transitions. Held generations render their stored
    HELD_FIELDS, including canonical speed fields; other fields follow this
    run's capture. The presence layer applies
    on top. In-run disagreements leave the state unchanged. With no state
    argument, capture uses only the in-run and presence layers above.

    With prev_records, a final carry_detail_fills pass restores withheld
    detail enrichment without changing any layer's decisions or corpora.

    Issue #441 records which reads joined no generation. A disputed run's
    detail or evaluation read matching neither look is withheld
    (Capture.detail_withheld, Capture.evaluation_withheld) and counts one
    more in-run generation; a quiet run joins both reads unconditionally and
    withholds neither, whatever generation they are. main() writes the
    flags and the count as the route evidence build.py's hold reads; the
    carry pass above can still refill parameters, never a GDPval-AA cost.
    """
    index = read_index(cached_methodology)
    evaluation = gdpval_loader() if gdpval_loader is not None else None
    cited: list = []
    look1 = read_models(cited, cached_base)
    host = detail_host_slug(look1)
    detail = read_models(cited, cached_detail, MODEL_DETAIL_URL.format(slug=host))

    _sleep(DISPUTE_LOOK_SPACING_SECONDS)
    look2 = read_models(cited, cached_base)

    universe = leaderboard_universe([look1, look2])
    slugs = [
        {m.get("slug") for m in look if isinstance(m.get("slug"), str)}
        for look in (look1, look2)]

    def keyed(records, keep, fields=universe, key="slug"):
        """generation_key over the records whose `key` is in `keep` -- the
        restriction that makes two reads comparable: the detail
        page omits exactly one model (its own host). A model AA added or
        retired between the looks is an inconsistency between the
        generations (issue #211), kept in the union and disputed by presence."""
        return generation_key(
            [r for r in records if isinstance(r.get(key), str) and r.get(key) in keep],
            fields, key)

    looks_agree = keyed(look1, slugs[0] & slugs[1]) == keyed(look2, slugs[0] & slugs[1])

    detail_slugs = {m.get("slug") for m in detail
                    if isinstance(m.get("slug"), str)}

    def same_generation(look, look_keys, source, source_keys, fields, key="slug") -> bool:
        """Whether the `source` corpus (detail or evaluation) IS this look's
        generation, on the `key`s both reads carry (no shared id: no match) and `fields`."""
        shared = look_keys & source_keys
        return (key == "slug" or bool(shared)) and keyed(look, shared, fields, key) == keyed(source, shared, fields, key)

    # The evaluation route matches on record ids (a slug holds several effort
    # variants, #512) and the dispute-capable fields both routes carry
    # (revisit_key's narrowing: its other fields differ in shape from the
    # leaderboard's); matching both looks gives both its cost, neither gives
    # none and counts one more generation. No leaderboard carries
    # gdpvalCostPerTask (fetch_gdpval's own name) today, so subtracting it
    # is a fail-safe.
    if evaluation is not None:
        eval_fields = (universe & set(DISPUTE_CAPABLE)
                       & leaderboard_universe([evaluation.records])) - {fetch_gdpval.COST_FIELD}
        if not eval_fields:
            sys.exit(f"{evaluation.path}: no dispute-capable comparison fields -- schema changed")
        eval_ids = {r["id"] for r in evaluation.records if isinstance(r.get("id"), str)}

    run_corpora: list[list[dict]]
    if looks_agree and slugs[0] == slugs[1]:
        # One leaderboard generation: today's merge, byte for byte, with
        # the detail route filling what the leaderboard omits whatever
        # generation the detail corpus itself is (issue #200).
        models = merge_captures(look1, detail)
        disputed = False
        generations = 1 + (0 if same_generation(look1, slugs[0], detail, detail_slugs, universe) else 1)
        run_corpora = [models]
        eval_matches = [True]
        # A quiet run joins the detail corpus here and the evaluation's
        # costs below unconditionally, so neither read is withheld, even when
        # the detail corpus counted a second generation.
        withheld = (False, False)
    else:
        # The looks disagree on a published value, or on WHICH SLUGS the
        # generation carries (issue #211): a model present in one look and
        # absent from the other is an inconsistency between the two
        # generations, not a corpus union to take quietly.
        #
        # Both matches can hold at once when the looks' disagreement sits
        # entirely on slugs the detail route omits (its own host), so "D
        # matches both" is reachable, and both corpora then take the fill
        # -- gap-only either way, merge_captures precedence keeping each
        # look's own values.
        matches1 = same_generation(look1, slugs[0], detail, detail_slugs, universe)
        matches2 = same_generation(look2, slugs[1], detail, detail_slugs, universe)
        corpora = [
            merge_captures(look1, detail) if matches1 else look1,
            merge_captures(look2, detail) if matches2 else look2,
        ]
        rank_universe = leaderboard_universe(corpora)
        eval_matches = ([same_generation(look, {m["id"] for m in look if isinstance(m.get("id"), str)},
                                         evaluation.records, eval_ids, eval_fields, "id")
                         for look in (look1, look2)]
                        if evaluation is not None else [False, False])
        if evaluation is not None:
            corpora = [fetch_gdpval.join(corpus, evaluation.costs) if matched else corpus
                       for corpus, matched in zip(corpora, eval_matches)]
        models = cross_generation_merge(corpora, rank_universe)
        disputed = any("genVariants" in m for m in models)
        # A read matching neither look joined no generation: it is
        # withheld, and counts one more generation observed in-run.
        withheld = (
            not (matches1 or matches2),
            evaluation is not None and not any(eval_matches),
        )
        generations = 2 + sum(withheld)
        run_corpora = corpora

    # Issue #266: membership is the union of both routes. Append detail-only
    # records AFTER comparing the leaderboard looks, so their presence cannot
    # change the in-run dispute or its canonical order. They are serving
    # evidence for the cross-run layers, which must see the union too.
    detail_only = sorted(
        (dict(rec) for rec in detail if isinstance(rec.get("slug"), str)
         and not any(rec["slug"] in look for look in slugs)), key=lambda rec: rec["slug"])
    for rec in detail_only:
        creator = rec.get("creator")
        if ("modelCreatorName" not in rec and isinstance(creator, dict)
                and isinstance(creator.get("name"), str)):
            rec["modelCreatorName"] = creator["name"]
    if evaluation is not None:
        enriched_detail = fetch_gdpval.join(detail_only, evaluation.costs)
        models = models + (enriched_detail if any(eval_matches) else detail_only)
        run_corpora = [corpus + (enriched_detail if matched else detail_only)
                       for corpus, matched in zip(run_corpora, eval_matches)]
        if len(run_corpora) == 1:
            models = fetch_gdpval.join(models, evaluation.costs)
            run_corpora = [fetch_gdpval.join(run_corpora[0], evaluation.costs)]
        universe.add(fetch_gdpval.COST_FIELD)
    else:
        models = models + detail_only
        run_corpora = [corpus + detail_only for corpus in run_corpora]
    fetched = tuple(models)

    cross_run = CrossRun([], [])
    if prev_records:
        models, cross_run = cross_run_presence_merge(models, prev_records,
                                                     run_corpora)
        disputed = disputed or bool(cross_run.dropped or cross_run.readded)
    revisit_action = None
    rendering_hold = False
    if revisit_state is not None:
        models, held_corpora, rendering_hold, revisit_action = revisit_merge(
            models, prev_records, run_corpora, revisit_state)
        if rendering_hold:
            models, cross_run = cross_run_presence_merge(
                models, prev_records or [], held_corpora)
            disputed = True
    if prev_records is not None:
        # A hold freezes rendered speeds, including canonical absence.
        models = carry_detail_fills(
            models, prev_records,
            universe | HELD_SPEED_FIELDS if rendering_hold else universe)
    return Capture(models, host, index.version, generations, disputed, cross_run,
                   revisit_action,
                   detail_withheld=withheld[0],
                   evaluation_withheld=withheld[1],
                   fetched=fetched, composition=tuple(index.composition), cited=tuple(cited))


def record_route_evidence(captured: Capture) -> None:
    """Write this run's route evidence beside the capture, every hour.

    The text (build.render_route_evidence) records the in-run generation
    count and Capture's two withheld flags, from which alone build.py decides
    hold-or-refuse (issue #441), and the confirmed index composition. main()
    writes it after the captures, so a run that refuses earlier leaves the
    previous hour's evidence beside the previous hour's capture. A quiet run
    records neither flag, its joins being unconditional. Main tracks the file,
    so an unchanged hour's `git checkout -- data/` restores it and a republish
    stages no evidence change.
    """
    text = render_route_evidence(captured.generations, captured.detail_withheld, captured.evaluation_withheld,
                                 captured.version, captured.composition)
    write_atomic(OUT.with_name(ROUTE_EVIDENCE_NAME), text)


def load_previous_capture() -> list | None:
    """The previous committed capture, read before the fetch overwrites it.

    --cross-run-lookback's source. The refresh checks main out, so the
    working copy IS the last committed capture at fetch time -- read here,
    never from a second network source. A missing file is no look-back
    (the first capture ever); a malformed one refuses: it is our own
    committed artifact, and a parse failure is repo damage, not an AA
    event the hour should paper over.
    """
    if not OUT.exists():
        return None
    try:
        records = json.loads(OUT.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError) as exc:
        sys.exit(f"{OUT}: the previous capture does not read back as JSON "
                 f"({exc}) -- the cross-run look-back refuses to guess; "
                 "repair or drop the file, then re-run")
    if not isinstance(records, list):
        sys.exit(f"{OUT}: the previous capture is not a JSON array -- "
                 "schema changed")
    return records


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--html", help="use a cached copy of the leaderboard HTML")
    ap.add_argument("--detail-html", help="use a cached copy of a model detail page")
    ap.add_argument("--methodology-html",
                    help="use a cached copy of the methodology page HTML")
    ap.add_argument("--agents-html", help="use a cached copy of the coding-agents HTML")
    ap.add_argument("--gdpval-html", help="use a cached copy of the GDPval-AA HTML")
    ap.add_argument("--gdpval-data", help="use a cached copy of the GDPval-AA data file")
    ap.add_argument("--cross-run-lookback", action="store_true",
                    help="hold a slug-set diff against the previous "
                         "committed capture as a cross-run presence "
                         "dispute (issue #211); pass it where the working "
                         "copy of data/aa-raw-models.json IS that capture "
                         "-- the hourly refresh")
    args = ap.parse_args()

    prev_records = (load_previous_capture()
                    if args.cross_run_lookback else None)
    bootstrap = args.cross_run_lookback and not OUT.with_name(GENERATION_STATE_FILE).exists()
    revisit_state = (load_generation_state(prev_records)
                     if args.cross_run_lookback else None)
    captured = capture(args.html, args.detail_html, args.methodology_html, prev_records, revisit_state,
                       gdpval_loader=lambda: fetch_gdpval.fetch(args.gdpval_html, args.gdpval_data, fetch_html, flight_payload,
                                                                UA, FETCH_TIMEOUT_SECONDS, _sleep, PAGE_WINDOW_SECONDS))
    models = captured.models
    priced, dropped = check_cost_breakdown(models)
    confirm_composition(captured, read_index_composition(OUT.parent))
    agents_text = fetch_html(args.agents_html, AGENTS_URL)
    agents = coding_agent_rows(flight_payload(agents_text))

    OUT.parent.mkdir(parents=True, exist_ok=True)
    write_atomic(OUT, json.dumps(models, indent=1))
    write_atomic(AGENTS_OUT, json.dumps(agents, indent=1))
    record_route_evidence(captured)
    if revisit_state is not None:
        write_atomic(OUT.with_name(GENERATION_STATE_FILE),
                     json.dumps(revisit_state, sort_keys=True, indent=1) + "\n")
    STAMP.write_text(dt.date.today().isoformat() + "\n", encoding="utf-8")

    if captured.revisit_action is not None:
        prefix = "bootstrap; " if bootstrap else ""
        print(f"cross-run revisit: {prefix}{captured.revisit_action}")

    scored = sum(1 for m in models if isinstance(m.get("intelligenceIndex"), (int, float)))
    version_phrase = (f"a v{captured.version} cost breakdown" if captured.version is not None else
                      "a cost breakdown whose index version the methodology page did not name")
    print(f"wrote {OUT.relative_to(ROOT)}: {len(models)} models, {scored} with an "
          f"intelligence index, {priced} with {version_phrase} "
          f"(gaps filled from /models/{captured.host}; the leaderboard's own "
          "value wins wherever both routes carry the field)")
    # The run's one-line generation summary: how many distinct
    # generations this run's leaderboard, detail and evaluation reads
    # observed (Capture.generations, the count the route evidence written
    # above records), and how many records the dispute layer holds. The
    # quiet hour prints the 1 / 0 shape the capture-log test pins.
    disputed = sum(1 for m in models if "genVariants" in m)
    print(f"{captured.generations} generation(s) observed in-run; "
          f"{disputed} models carry disputed values")
    cross_run = captured.cross_run
    if cross_run.dropped or cross_run.readded:
        def names(slugs):
            return ", ".join(slugs[:10]) + (", ..." if len(slugs) > 10
                                            else "")
        print(f"cross-run presence: {len(cross_run.dropped)} model(s) "
              f"merged from the previous capture "
              f"({names(cross_run.dropped)}); "
              f"{len(cross_run.readded)} re-added since it "
              f"({names(cross_run.readded)})")
    if dropped:
        # Named, not counted: a count alone does not say which models the
        # two routes still disagree on.
        print(f"{len(dropped)} model(s) carry the leaderboard's measured cost "
              "but no cost breakdown to decompose it (the detail route's "
              "breakdown is another generation's) until the routes converge: "
              + ", ".join(dropped[:10])
              + (", ..." if len(dropped) > 10 else ""))
    print(f"wrote {AGENTS_OUT.relative_to(ROOT)}: {len(agents)} agent+model rows "
          f"with a paired index score and cost per task")


if __name__ == "__main__":
    main()
