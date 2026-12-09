import contextlib
import datetime
import io
import json
import pathlib
import re
import subprocess
import sys
import tempfile
import time
import unittest
from html.parser import HTMLParser
from _methodology import WEIGHTS
import build
import page_format


PIPELINE_FIXTURES = pathlib.Path(__file__).resolve().parent / "fixtures" / "pipeline"


def _build_in_temp_dir() -> str:
    """Run build.main() with OUT redirected into a temp dir and return the
    page text, leaving the real out/frontier-models.html untouched.

    The temp dir lives under build.ROOT because build.main() prints
    OUT.relative_to(ROOT) and would raise on a page outside it -- the same
    convention the stamp and escaping tests use for their capture paths.
    """
    with tempfile.TemporaryDirectory(
            prefix=".issue-114-build-", dir=build.ROOT) as tmp:
        page = pathlib.Path(tmp) / "frontier-models.html"
        saved = build.OUT
        build.OUT = page
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                build.main()
        finally:
            build.OUT = saved
        return page.read_text(encoding="utf-8")


class ArtifactParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.svg_ids = []
        self.headers = []
        self.scroll_tables = []
        self._scroll_divs = []
        self._in_th = False
        self._hidden_depth = 0
        self._text = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "svg":
            self.svg_ids.append(attrs.get("id"))
        elif tag == "div":
            self._scroll_divs.append("scroll" in (attrs.get("class") or "").split())
        elif tag == "table" and any(self._scroll_divs):
            self.scroll_tables.append(attrs.get("id"))
        elif tag == "th":
            self._in_th = True
            self._text = []
        elif self._in_th and attrs.get("aria-hidden") == "true":
            self._hidden_depth += 1

    def handle_data(self, data):
        if self._in_th and not self._hidden_depth:
            self._text.append(data)

    def handle_endtag(self, tag):
        if tag == "div" and self._scroll_divs:
            self._scroll_divs.pop()
        if self._in_th and self._hidden_depth and tag == "span":
            self._hidden_depth -= 1
        if tag == "th" and self._in_th:
            self.headers.append(" ".join("".join(self._text).split()))
            self._in_th = False


def with_gdpval(records, elo=None, cost=1.0):
    """Records given the GDPval-AA cost the evaluation route joins since the
    axis returned, and `elo` as the leaderboard Elo where none is published."""
    out = []
    for source in records:
        record: dict = {**source, "gdpvalCostPerTask": cost}
        if elo is not None and build.capability_score(record, "agentic") is None:
            record["scores"] = {**(record.get("scores") or {}), "gdpval-aa-normalized": elo}
        out.append(record)
    return out


def v5_evaluations(total):
    """A cost breakdown in the exact index slug set, each part its weight
    applied to `total`, so the parts sum to it."""
    return [{"slug": slug, "weightedCostPerTask": total * weight}
            for slug, weight in WEIGHTS.items()]


def model_fixture(
    *,
    intelligence: float | None = 51,
    parameters: float | None = 27,
    slug: str = "fixture-model",
    open_weights: bool = False,
    gdpval: float | None = 1047.0,
    gdpval_cost: float | None = 8.0,
):
    return {
        "name": "Fixture Model (high)",
        "slug": slug,
        "modelCreatorName": "Fixture Lab",
        "isOpenWeights": open_weights,
        "intelligenceIndex": intelligence,
        "parameters": parameters,
        "scores": {"gdpval-aa-normalized": gdpval},
        "gdpvalCostPerTask": gdpval_cost,
        "intelligenceIndexCostPerTask": {
            "cost": {"total": 0.75}, "evaluations": v5_evaluations(0.75)},
    }


def agent_fixture(
    *,
    label: str = "Fixture Agent - Fixture Model (high)",
    score: float | None = 0.64,
    cost: float | None = 2.5,
    host_slug: str | None = "fixturelab_fixture-model",
    wall_time: float | None = 900.0,
):
    return {
        "id": label,
        "displayLabel": label,
        "agentName": label.split(" - ")[0],
        "hostModelSlug": host_slug,
        "display": {"creator": {"agent": "Fixture Agents", "model": "Fixture Lab"}},
        "indexScore": score,
        "mean": {"costUsd": cost, "agentWallTimeSec": wall_time},
    }


def route_pair() -> tuple[dict, dict]:
    """(leaderboard, detail) records for one model, shaped as AA's two routes
    split one record: the leaderboard kept shortName, context and a FLATTENED
    cost total, while the detail page carries name, licence, the parameter
    count and the full cost object with its per-evaluation breakdown. Shared
    values agree exactly; contextWindowTokens is "$undefined" on the
    leaderboard route -- AA's encoding of an absent field -- where the detail
    route has measured it. intelligenceIndexEvaluations is a shared LIST: the
    real corpus ships the key on 678/679 records, 502 empty arrays and 176
    populated in this branch's base capture (177 populated at main HEAD), so
    the merge's fill-only-absent walk meets a list on every live capture --
    the fixture still carries elements rather than empty arrays because
    elements pin that deterministically, where an empty list proves
    nothing."""
    return (
        {
            "slug": "fixture-model", "id": "fixture-id",
            "shortName": "Fixture Model (high)",
            "isOpenWeights": False,
            "intelligenceIndex": 51,
            "intelligenceIndexCostPerTask": 0.75,
            "contextWindowTokens": "$undefined",
            "intelligenceIndexEvaluations": ["aa-briefcase", "hle-diamond"],
        },
        {
            "slug": "fixture-model", "id": "fixture-id",
            "name": "Fixture Model (high)",
            "isOpenWeights": False,
            "intelligenceIndex": 51,
            "intelligenceIndexCostPerTask": {
                "cost": {"total": 0.75}, "evaluations": v5_evaluations(0.75)},
            "contextWindowTokens": 400000,
            "intelligenceIndexEvaluations": ["aa-briefcase", "hle-diamond"],
        },
    )


def measured_cost(model, metric) -> float:
    """`capability_cost_per_task` returns None when a component is unmeasured.

    Asserting that first turns "the model dropped off this chart" into a clear
    failure instead of a comparison against None, and narrows the type so the
    assertion below type-checks.
    """
    cost = build.capability_cost_per_task(model, metric)
    assert cost is not None, f"no measured {metric} cost for the fixture"
    return cost


class CapabilityCostTests(unittest.TestCase):
    def test_the_intelligence_cost_is_the_published_total(self):
        self.assertAlmostEqual(measured_cost(model_fixture(), "intelligence"), 0.75)

    def test_a_bare_numeric_cost_is_the_total(self):
        # The leaderboard's flattened shape, which a record the detail route
        # does not fill keeps.
        model = model_fixture()
        model["intelligenceIndexCostPerTask"] = 0.75

        self.assertAlmostEqual(measured_cost(model, "intelligence"), 0.75)

    def test_model_rows_carry_no_coding_pair(self):
        # Coding is the Coding Agent Index; AA publishes no cost for the
        # leaderboard's codingIndex, so a model row must not claim one.
        self.assertIsNone(build.capability_cost_per_task(model_fixture(), "coding"))
        self.assertIsNone(build.capability_score(model_fixture(), "coding"))

    def test_an_unknown_metric_is_a_programming_error_not_a_silent_none(self):
        with self.assertRaises(ValueError):
            build.capability_cost_per_task(model_fixture(), "nonsense")

    def test_parameter_count_is_carried_for_parameter_efficiency_plot(self):
        rows = build.build_rows([model_fixture(parameters=1.25)])

        self.assertEqual(rows[0]["params"], 1.25)

    def test_nonpositive_parameter_count_is_treated_as_missing(self):
        rows = build.build_rows([model_fixture(parameters=0)])

        self.assertIsNone(rows[0]["params"])


class AgentRowTests(unittest.TestCase):
    def test_score_and_cost_are_taken_from_one_record_without_reweighting(self):
        rows = build.build_agent_rows([agent_fixture()], [model_fixture()])

        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["metrics"]["coding"], {"score": 64.0, "cost": 2.5})
        self.assertEqual(rows[0]["kind"], "agent")
        self.assertEqual(rows[0]["agent"], "Fixture Agent")

    def test_agent_rows_carry_no_model_only_axis(self):
        rows = build.build_agent_rows([agent_fixture()], [model_fixture()])

        self.assertIsNone(rows[0]["metrics"]["intelligence"])
        self.assertIsNone(rows[0]["params"])

    def test_the_lab_is_the_model_maker_not_the_harness_vendor(self):
        # A Claude Code run on GLM-5.2 files under Z.ai; the lab filter groups
        # by who made the model being measured.
        rows = build.build_agent_rows([agent_fixture()], [model_fixture()])

        self.assertEqual(rows[0]["creator"], "Fixture Lab")

    def test_weights_status_is_inherited_from_the_model_by_slug(self):
        models = [model_fixture(slug="fixture-model", open_weights=True)]

        rows = build.build_agent_rows([agent_fixture()], models)

        self.assertIs(rows[0]["open"], True)

    def test_a_two_segment_provider_prefix_still_resolves(self):
        models = [model_fixture(slug="qwen3-7-plus", open_weights=True)]
        agent = agent_fixture(host_slug="alibaba_cloud_qwen3-7-plus")

        self.assertIs(build.build_agent_rows([agent], models)[0]["open"], True)

    def test_a_model_absent_from_the_leaderboard_is_unknown_not_proprietary(self):
        # Unreleased codenames ("spiffy-blimp350") have no leaderboard row.
        # Defaulting them to proprietary would assert something AA never said.
        agent = agent_fixture(host_slug="meta_spiffy-blimp350")

        self.assertIsNone(build.build_agent_rows([agent], [model_fixture()])[0]["open"])

    def test_a_run_without_a_cost_is_dropped_rather_than_plotted_at_zero(self):
        self.assertEqual(
            build.build_agent_rows([agent_fixture(cost=None)], [model_fixture()]), [])
        self.assertEqual(
            build.build_agent_rows([agent_fixture(cost=0)], [model_fixture()]), [])

    def test_effort_is_split_off_the_label_as_for_models(self):
        rows = build.build_agent_rows([agent_fixture()], [model_fixture()])

        self.assertEqual(rows[0]["base"], "Fixture Agent - Fixture Model")
        self.assertEqual(rows[0]["eff"], "high")


class GeneratedArtifactTests(unittest.TestCase):
    def test_dispute_capable_charts_explain_the_mark_in_their_own_legends(self):
        html = _build_in_temp_dir()

        for metric in ("intelligence", "agentic"):
            section = re.search(rf'<section id="{metric}">(.*?)</section>', html, re.S)
            assert section is not None, metric
            legend = re.search(
                r'<div class="legend">(.*?)</div>', section.group(1), re.S)
            assert legend is not None, metric
            self.assertRegex(
                legend.group(1),
                r'<span class="item">\s*<span class="dswatch" '
                r'aria-hidden="true"></span>\s*Disputed value</span>',
            )

    def test_charts_without_dispute_marks_keep_their_existing_legends(self):
        html = _build_in_temp_dir()

        for metric, frontier in (
                ("coding", "Efficient frontier"),
                ("parameters", "Parameter-efficiency frontier")):
            with self.subTest(metric=metric):
                section = re.search(
                    rf'<section id="{metric}">(.*?)</section>', html, re.S)
                assert section is not None
                legend = re.search(
                    r'<div class="legend">(.*?)</div>', section.group(1), re.S)
                assert legend is not None
                self.assertIn(frontier, legend.group(1))
                self.assertIn("Proprietary", legend.group(1))
                self.assertNotIn("dswatch", legend.group(1))

    def test_contains_parameter_chart_in_requested_order_and_accessible_columns(self):
        html = _build_in_temp_dir()
        parser = ArtifactParser()
        parser.feed(html)

        # The three cost-axis scatters group first and read against each other;
        # the parameter scatter swaps that axis for model size, so it sits last.
        self.assertEqual(
            parser.svg_ids, ["svg-coding", "svg-intelligence", "svg-agentic", "svg-parameters"])
        self.assertEqual(parser.scroll_tables, ["fTable", "tbl"])
        for header in (
            "Coding Agent Index",
            "Coding Agent $ / task",
            "Intelligence Index",
            "Intelligence $ / task",
            "Parameters", "GDPval-AA v2.1 (Elo)", "GDPval-AA v2.1 $ / task",
        ):
            self.assertIn(header, parser.headers)

        marker = "const DATA = "
        start = html.index(marker) + len(marker)
        end = html.index(";\n(function(){", start)
        payload = json.loads(html[start:end])
        self.assertEqual(set(payload["stats"]["metricCounts"]), {"coding", "intelligence", "agentic"})
        self.assertTrue(any(row["metrics"]["coding"] for row in payload["rows"]))
        self.assertTrue(any(row["metrics"]["agentic"] for row in payload["rows"]))
        self.assertTrue(any(row["params"] for row in payload["rows"]))

        # The two captures are different universes sharing one table: coding
        # comes only from agent rows, everything else only from model rows.
        kinds = {row["kind"] for row in payload["rows"]}
        self.assertEqual(kinds, {"model", "agent"})
        for row in payload["rows"]:
            if row["kind"] == "agent":
                self.assertIsNone(row["metrics"]["intelligence"])
                self.assertIsNone(row["metrics"]["agentic"])
            else:
                self.assertIsNone(row["metrics"]["coding"])
        self.assertEqual(
            payload["stats"]["parameterCount"],
            sum(
                row["params"] is not None and row["metrics"]["intelligence"] is not None
                for row in payload["rows"]
            ),
        )

    def test_remote_strings_are_inert_in_the_inline_json_script(self):
        # Template markers deliberately stay OUT of these strings: the captured
        # strings also render into the STATIC table bodies, where a marker would
        # be spliced by a later substitution -- so a build carrying one refuses
        # outright (test_a_template_marker_in_a_captured_string_refuses_the_build),
        # and a marker here would die before the payload assertions this test
        # exists for.
        lower = "</script><script>document.documentElement.dataset.auditLower=1</script>"
        mixed = "</ScRiPt><ScRiPt>document.documentElement.dataset.auditMixed=1</sCrIpT>"
        upper = "</SCRIPT><SCRIPT>document.documentElement.dataset.auditUpper=1</SCRIPT>"
        ordinary = "".join([
            "ordinary <tag> & 'quotes' \"slashes",
            "\\",
            "\" \n",
            "\u2028",
            "\u2029",
        ])
        exact = "2026-09-30"
        model = model_fixture()
        model.update({
            "name": lower,
            "modelCreatorName": mixed,
            "modelCreatorCountry": upper,
            "licenseName": ordinary,
            "releaseDate": exact,
        })

        with tempfile.TemporaryDirectory(prefix=".issue-6-build-", dir=build.ROOT) as tmp:
            root = pathlib.Path(tmp)
            raw = root / "models.json"
            agents_raw = root / "coding-agents.json"
            output = root / "frontier-models.html"
            # A second model with NO `name` exercises the shortName fallback,
            # which AA's payload trim made a live path rather than a spare one
            # -- and keeps that path under the same escaping check.
            fallback = dict(model)
            fallback.pop("name")
            fallback["shortName"] = upper
            fallback["slug"] = "fixture-model-2"
            raw.write_text(json.dumps([model, fallback]), encoding="utf-8")
            # Hermetic: without its own agent capture this would build against
            # the committed one, so the escaping check would silently stop
            # covering the half of the payload that comes from agent rows.
            agents_raw.write_text(json.dumps([{
                "id": "audit-agent", "displayLabel": lower, "agentName": mixed,
                "hostModelSlug": "vendor_fixture-model",
                "display": {"creator": {"agent": upper, "model": mixed}},
                "indexScore": 0.64,
                "mean": {"costUsd": 2.5, "agentWallTimeSec": 900.0},
            }]), encoding="utf-8")
            old_raw, old_agents, old_out = build.RAW, build.AGENTS_RAW, build.OUT
            try:
                build.RAW, build.AGENTS_RAW, build.OUT = raw, agents_raw, output
                with contextlib.redirect_stdout(io.StringIO()):
                    build.main()
                html = output.read_text(encoding="utf-8")
            finally:
                build.RAW, build.AGENTS_RAW, build.OUT = old_raw, old_agents, old_out

        marker = "const DATA = "
        start = html.index(marker) + len(marker)
        end = html.index(";\n(function(){", start)
        embedded = html[start:end]
        self.assertNotRegex(embedded, r"(?i)</script")

        try:
            payload = json.loads(embedded)
        except json.JSONDecodeError as exc:
            self.fail(f"embedded JSON is invalid: {exc}")
        # Keyed by kind as well as name: the agent fixture deliberately reuses
        # the same hostile label, and a name-only key lets one row shadow the
        # other and silently drop half the assertions.
        rows = {(r["kind"], r["name"]): r for r in payload["rows"]}
        row = rows[("model", lower)]
        self.assertEqual(row["creator"], mixed)
        self.assertEqual(row["lic"], ordinary)
        self.assertEqual(row["rel"], exact)
        # The fallback carries its hostile string through the same escaping.
        self.assertIn(("model", upper), rows)


class StaticTableRenderTests(unittest.TestCase):
    """build.py renders both table bodies into the page.

    The static rows must be the page's own default-state render -- the same
    cells the JS `fillTable`/`fillFrontiers` produce, from the same
    formatters -- so the browser drift test holds them equal cell-for-cell
    at load time. These unit tests pin the pieces exactly: escaping,
    em-dashes, tags, V8-exact rounding, the default sort and the marker
    guard that refuses to splice a captured string into the template.
    """

    def test_a_full_row_renders_the_exact_cells_the_page_renders(self):
        rows = build.build_rows([model_fixture()])
        frontier, main = build.render_static_tbodies(rows)

        self.assertEqual(frontier, (
            '<tr><td>Intelligence Index</td><td class="name">'
            'Fixture Model (high)</td><td>Fixture Lab</td>'
            '<td class="n">51.0</td><td class="n">$0.750</td>'
            '<td class="n">$0.0147</td>'
            '<td><span class="tag">proprietary</span></td></tr>'
            '<tr><td>GDPval-AA v2.1 (Elo)</td><td class="name">Fixture Model (high)</td>'
            '<td>Fixture Lab</td><td class="n">1047.0</td><td class="n">$8.00</td>'
            '<td class="n">—</td><td><span class="tag">proprietary</span></td></tr>'
        ))
        self.assertEqual(main, (
            '<tr><td class="name">Fixture Model (high) </td><td>Fixture Lab</td>'
            '<td class="n">—</td><td class="n">—</td>'
            '<td class="n">51.0 <span class="tag f">frontier</span></td>'
            '<td class="n">$0.750</td>'
            '<td class="n">27B <span class="tag f">parameter frontier</span></td>'
            '<td class="n">1047.0 <span class="tag f">frontier</span></td><td class="n">$8.00</td>'
            '<td class="n">—</td><td class="n">—</td><td class="n">—</td>'
            '<td class="n">—</td><td>—</td><td>proprietary</td></tr>'
        ))

    def test_an_agent_row_renders_em_dashes_for_the_model_only_columns(self):
        rows = build.build_agent_rows([agent_fixture()], [model_fixture()])
        frontier, main = build.render_static_tbodies(rows)

        self.assertEqual(frontier, (
            '<tr><td>Coding Agent Index</td><td class="name">'
            'Fixture Agent - Fixture Model (high)</td><td>Fixture Lab</td>'
            '<td class="n">64.0</td><td class="n">$2.50</td>'
            '<td class="n">$0.0391</td>'
            '<td><span class="tag">proprietary</span></td></tr>'
        ))
        self.assertEqual(main, (
            '<tr><td class="name">Fixture Agent - Fixture Model (high) </td>'
            '<td>Fixture Lab</td>'
            '<td class="n">64.0 <span class="tag f">frontier</span></td>'
            '<td class="n">$2.50</td>'
            '<td class="n">—</td><td class="n">—</td>'
            '<td class="n">—</td><td class="n">—</td><td class="n">—</td>'
            '<td class="n">—</td><td class="n">—</td><td class="n">—</td>'
            '<td class="n">—</td><td>—</td><td>proprietary</td></tr>'
        ))

    def test_missing_values_render_as_the_em_dash(self):
        # A model with no parameters, prices, speed, context or release date:
        # every absent column renders the page's em dash -- never blank.
        model = model_fixture(parameters=None)
        rows = build.build_rows([model])
        _, main = build.render_static_tbodies(rows)

        self.assertEqual(main, (
            '<tr><td class="name">Fixture Model (high) </td><td>Fixture Lab</td>'
            '<td class="n">—</td><td class="n">—</td>'
            '<td class="n">51.0 <span class="tag f">frontier</span></td>'
            '<td class="n">$0.750</td>'
            '<td class="n">—</td>'
            '<td class="n">1047.0 <span class="tag f">frontier</span></td><td class="n">$8.00</td>'
            '<td class="n">—</td><td class="n">—</td><td class="n">—</td>'
            '<td class="n">—</td><td>—</td><td>proprietary</td></tr>'
        ))

    def test_to_fixed_matches_v8_on_exact_ties(self):
        # toFixed rounds the number's exact binary value, and an exact tie
        # picks the LARGER candidate -- 2.25 and 0.25 are exact binary values
        # whose tie goes up, while 2.675 is really 2.67499999... and rounds
        # down. Decimal(float) reproduces the exact binary expansion.
        self.assertEqual(page_format.js_to_fixed(2.25, 1), "2.3")
        self.assertEqual(page_format.js_to_fixed(0.25, 1), "0.3")
        self.assertEqual(page_format.js_to_fixed(2.675, 2), "2.67")
        self.assertEqual(page_format.js_to_fixed(51, 1), "51.0")
        self.assertEqual(page_format.js_to_fixed(0.75, 3), "0.750")
        self.assertEqual(page_format.js_to_fixed(8.0, 2), "8.00")

    def test_the_number_and_context_formatters_cover_their_small_value_branches(self):
        # js_number's exponent branch, fmt_params' sub-billion branch and
        # fmt_ctx's sub-thousand branch: the shapes the committed corpus
        # happens not to carry, pinned so the branches stay V8-exact.
        self.assertEqual(page_format.js_number(1.5e-05), "0.000015")
        self.assertEqual(page_format.fmt_params(0.5), "500M")
        self.assertEqual(page_format.fmt_ctx(500), "500")
        self.assertEqual(page_format.fmt_ctx(1_500_000), "1.5M")

    def test_js_number_matches_v8_up_to_its_documented_boundaries(self):
        # String(number) parity is contractual only inside 1e-6 <= |v| < 1e21,
        # the range the page's prices, speeds and parameter counts can reach.
        # AT both edges the two spellings still agree; outside them they
        # diverge on purpose -- Python reaches for e-notation at 1e-4 where
        # V8 holds out until 1e-6, and V8 goes exponential at 1e21 while
        # js_number keeps spelling digits -- and js_number's docstring
        # carries the rationale. These pins turn any change to that contract
        # into a deliberate diff rather than a silent spelling drift.
        self.assertEqual(page_format.js_number(1e-06), "0.000001")
        self.assertEqual(page_format.js_number(1e-07), "0.0000001")  # V8: "1e-7"
        self.assertEqual(page_format.js_number(1e20), "100000000000000000000")
        self.assertEqual(
            page_format.js_number(1e21), "1000000000000000000000")  # V8: "1e+21"

    def test_a_vendor_retired_model_carries_its_tag_in_the_static_row(self):
        model = model_fixture()
        model["deprecated"] = True
        rows = build.build_rows([model])
        _, main = build.render_static_tbodies(rows)

        self.assertIn(
            '<td class="name">Fixture Model (high) '
            '<span class="tag">vendor-retired</span></td>', main)

    def test_a_hostile_name_reaches_the_static_row_escaped(self):
        model = model_fixture()
        hostile = 'P|ipe <script>x</script> & "q"'
        model["name"] = hostile
        rows = build.build_rows([model])
        _, main = build.render_static_tbodies(rows)

        self.assertIn("&lt;script&gt;", main)
        self.assertNotIn("<script>", main)
        self.assertIn("&amp;", main)
        self.assertNotIn(hostile, main)

    def test_the_default_sort_is_intelligence_descending_missing_last(self):
        top = model_fixture(intelligence=70, slug="top")
        top["name"] = "Top Model (high)"
        twin = model_fixture(intelligence=70, slug="twin")
        twin["name"] = "Twin Model (high)"
        mid = model_fixture(intelligence=50, slug="mid")
        mid["name"] = "Mid Model (high)"
        rows = build.build_rows([top, twin, mid])
        rows.reverse()  # tie order now CONTRADICTS the name order
        agents = build.build_agent_rows(
            [agent_fixture(), agent_fixture(label="Alpha Agent - Fixture Model (high)", score=0.5)], [])
        rows = agents + rows
        _, main = build.render_static_tbodies(rows)

        names = re.findall(r'<td class="name">(.*?)</td>', main)
        self.assertEqual(names, [
            "Twin Model (high) ", "Top Model (high) ",  # the preserved tie
            "Mid Model (high) ",                        # 50 below 70
            "Fixture Agent - Fixture Model (high) ",    # no ii: union order,
            "Alpha Agent - Fixture Model (high) ",      # ...not name order
        ])

    def test_a_template_marker_in_a_captured_string_refuses_the_build(self):
        # A captured string carrying a template marker would be spliced by
        # the payload substitution that runs after the tbody replacement --
        # the build must fail red rather than splice it into the page.
        model = model_fixture()
        model["name"] = "Marker __DATA__ Model (high)"
        with tempfile.TemporaryDirectory(prefix=".issue-97-build-",
                                         dir=build.ROOT) as tmp:
            root = pathlib.Path(tmp)
            raw, agents_raw = root / "models.json", root / "coding-agents.json"
            output = root / "frontier-models.html"
            raw.write_text(json.dumps([model]), encoding="utf-8")
            # the coding axis needs a row of its own, or the empty-axis
            # guard fires before the marker guard ever runs
            agents_raw.write_text(json.dumps([{
                "id": "marker-agent", "displayLabel": "Marker Agent (high)",
                "agentName": "Marker Agent",
                "hostModelSlug": "vendor_fixture-model",
                "display": {"creator": {"agent": "Marker Agents",
                                        "model": "Fixture Lab"}},
                "indexScore": 0.64,
                "mean": {"costUsd": 2.5, "agentWallTimeSec": 900.0},
            }]), encoding="utf-8")
            old_raw, old_agents, old_out = build.RAW, build.AGENTS_RAW, build.OUT
            try:
                build.RAW, build.AGENTS_RAW, build.OUT = raw, agents_raw, output
                with self.assertRaises(SystemExit) as raised:
                    with contextlib.redirect_stdout(io.StringIO()):
                        build.main()
                self.assertIn("__DATA__", str(raised.exception))
                self.assertFalse(output.exists())
            finally:
                build.RAW, build.AGENTS_RAW, build.OUT = old_raw, old_agents, old_out


class CaptureStampTests(unittest.TestCase):
    """The capture stamp reaches the page unescaped.

    build.py reads data/captured-at.txt and splices the value into four
    template sinks -- the header, the method grid, and the copy-as-Markdown
    and copy-as-JSON clips -- besides the inline payload's stats, all
    downstream of the single read at the top of main(). One guard at that
    read accepts exactly what scripts/fetch_aa.py writes -- a single ISO
    date -- and refuses everything else: a stamp-less capture and
    undecodable bytes included, with the today-fallback applying only
    for a data directory that holds no capture at all.
    """

    def build_with_stamp(self, stamp_text: str | bytes | None) -> str:
        """Build a hermetic capture whose stamp file holds `stamp_text`.

        None leaves the stamp file absent -- a capture without its stamp.
        Bytes are written raw, so a non-UTF-8 stamp is
        expressible. Returns the rendered HTML; a stamp the guard refuses
        raises SystemExit out of build.main() for the refusal tests to
        assert on.
        """
        with tempfile.TemporaryDirectory(prefix=".issue-40-build-", dir=build.ROOT) as tmp:
            root = pathlib.Path(tmp)
            raw = root / "aa-raw-models.json"
            agents_raw = root / "aa-raw-coding-agents.json"
            output = root / "frontier-models.html"
            raw.write_text(json.dumps([model_fixture()]), encoding="utf-8")
            agents_raw.write_text(json.dumps([agent_fixture()]), encoding="utf-8")
            stamp = root / "captured-at.txt"
            if isinstance(stamp_text, bytes):
                stamp.write_bytes(stamp_text)
            elif stamp_text is not None:
                stamp.write_text(stamp_text, encoding="utf-8")
            old_raw, old_agents, old_out = build.RAW, build.AGENTS_RAW, build.OUT
            try:
                build.RAW, build.AGENTS_RAW, build.OUT = raw, agents_raw, output
                with contextlib.redirect_stdout(io.StringIO()):
                    build.main()
                return output.read_text(encoding="utf-8")
            finally:
                build.RAW, build.AGENTS_RAW, build.OUT = old_raw, old_agents, old_out

    def test_a_stamp_in_the_written_format_builds_and_reaches_the_page_unmodified(self):
        # scripts/fetch_aa.py writes exactly date.today().isoformat() + "\n";
        # the guard must accept that shape untouched, and the page must carry
        # the stamp through every sink it feeds. Whitespace padding around the
        # date is the reader's strip() tolerance, held open because the
        # accepted charset (digits and hyphens) cannot carry an attack.
        for stamp_text in ("2026-09-29\n", "  2026-09-29  "):
            with self.subTest(stamp_text=stamp_text):
                html = self.build_with_stamp(stamp_text)

                self.assertIn("captured 2026-09-29</div>", html)
                self.assertIn('<div class="v">2026-09-29</div>', html)
                self.assertIn('"captured":"2026-09-29"', html)
                # The copy clips carry the same value into their JS string and
                # Markdown contexts -- the two sinks the first pin missed.
                self.assertIn('source:"artificialanalysis.ai",captured:"2026-09-29"', html)
                self.assertIn("captured 2026-09-29.", html)

    def test_a_markup_stamp_is_refused_naming_file_format_and_content(self):
        # The stamp lands in HTML text nodes and JS string literals; markup in
        # it would execute when the page opens.
        with self.assertRaises(SystemExit) as raised:
            self.build_with_stamp("2026-09-29<script>alert(1)</script>\n")

        message = str(raised.exception)
        self.assertIn("captured-at.txt", message)
        self.assertIn("YYYY-MM-DD", message)
        self.assertIn("<script>alert(1)</script>", message)

    def test_a_payload_placeholder_stamp_is_refused_naming_file_format_and_content(self):
        # __DATA__ in the stamp would be replaced by the JSON payload itself,
        # splicing the payload (quotes included) out of its template slot.
        with self.assertRaises(SystemExit) as raised:
            self.build_with_stamp("__DATA__")

        message = str(raised.exception)
        self.assertIn("captured-at.txt", message)
        self.assertIn("YYYY-MM-DD", message)
        self.assertIn("__DATA__", message)

    def test_an_empty_stamp_file_is_refused(self):
        # fetch_aa.py never writes an empty stamp, and the missing-file
        # fallback must not swallow a present-but-empty one: refusing states
        # the capture is broken instead of relabelling the page with a guess.
        with self.assertRaises(SystemExit) as raised:
            self.build_with_stamp("")

        message = str(raised.exception)
        self.assertIn("captured-at.txt", message)
        self.assertIn("YYYY-MM-DD", message)
        self.assertIn("found ''", message)

    def test_near_miss_date_shapes_are_refused(self):
        # The writer emits a zero-padded ISO date only; every near-miss means
        # the file was not written by fetch_aa.py and must fall.
        for stamp_text, why in (
            ("2026-9-29", "unpadded month"),
            ("20260929", "compact ISO"),
            ("29/09/2026", "reordered with slashes"),
            ("2026-W39-4", "ISO week date"),
            ("2026-13-99", "date-shaped but not a calendar date"),
            ("2026-09-29\n2026-09-29", "two stamp lines"),
            ("  \n", "whitespace-only, strips to empty"),
        ):
            with self.subTest(stamp_text=stamp_text, why=why):
                with self.assertRaises(SystemExit) as raised:
                    self.build_with_stamp(stamp_text)

                self.assertIn("YYYY-MM-DD", str(raised.exception))

    def test_a_capture_without_its_stamp_is_refused_not_relabelled_with_today(self):
        # fetch_aa.py writes the stamp beside the capture on every capture, so
        # capture data without a stamp is a capture that lost it, not a pre-stamp
        # checkout -- falling back to today would relabel the page with the build
        # date, silently.
        with self.assertRaises(SystemExit) as raised:
            self.build_with_stamp(None)

        message = str(raised.exception)
        self.assertIn("captured-at.txt", message)
        self.assertIn("aa-raw-models.json", message)
        self.assertIn("fetch_aa.py", message)

    def test_a_data_directory_without_capture_data_still_falls_back_to_today(self):
        # The fallback arm, pinned: with no capture input beside the stamp there
        # is no capture to relabel, so a genuinely empty (pre-stamp) data directory
        # builds with today's date. Unreachable through main(), which reads the
        # capture inputs before the stamp.
        with tempfile.TemporaryDirectory(prefix=".issue-64-build-", dir=build.ROOT) as tmp:
            stamp = pathlib.Path(tmp) / "captured-at.txt"

            self.assertEqual(
                build.read_capture_stamp(stamp), datetime.date.today().isoformat()
            )

    def test_non_utf8_stamp_bytes_get_the_designed_refusal(self):
        # read_text(encoding="utf-8") would raise UnicodeDecodeError ahead of
        # the guard's message -- still fail-closed, but a traceback instead of
        # the designed refusal naming file, format, and offending content.
        with self.assertRaises(SystemExit) as raised:
            self.build_with_stamp(b"2026-09-29 \xff\xfe<\x00script\x00>")

        message = str(raised.exception)
        self.assertIn("captured-at.txt", message)
        self.assertIn("YYYY-MM-DD", message)
        self.assertIn("\\xff", message)


class GenerationHoldRenderTests(unittest.TestCase):
    """The stored hold date renders once, inside the dispute explanation."""

    def render(self, state):
        harness = EmptyAxisGuardTests()
        with harness.capture([disputed_model_fixture()], [agent_fixture()]) as output:
            if state is not None:
                (output.parent / "aa-generation-state.json").write_text(
                    json.dumps(state), encoding="utf-8")
            harness.run_build()
            return output.read_text(encoding="utf-8")

    def test_no_state_file_renders_no_held_since_text(self):
        self.assertNotIn("held since", self.render(None))

    def test_state_without_hold_renders_no_held_since_text(self):
        self.assertNotIn("held since", self.render(
            {"remembered": [], "last": None, "held": None}))

    def test_active_hold_renders_exact_stored_date_in_dispute_legend(self):
        page = self.render({"held": {"since": "2026-10-12", "generations": {}}})
        legend = re.search(r'<p id="dispute-legend">(.*?)</p>', page, re.S)
        self.assertIsNotNone(legend)
        assert legend is not None
        self.assertIn('<span id="generation-hold">held since 2026-10-12</span>',
                      legend.group(1))
        self.assertEqual(page.count("held since"), 1)

    def test_invalid_stored_date_cannot_inject_markup_or_template_markers(self):
        for since in ("<b>bad</b>", "__DATA__", "2026-02-30"):
            with self.subTest(since=since), self.assertRaises(ValueError):
                self.render({"held": {"since": since, "generations": {}}})

    def test_supplied_absent_state_does_not_read_disk(self):
        with tempfile.TemporaryDirectory() as tmp:
            data = pathlib.Path(tmp)
            (data / "aa-generation-state.json").write_text("not JSON", encoding="utf-8")
            self.assertEqual(build.generation_hold_note(data, None), "")

    def test_supplied_no_hold_state_still_validates_json(self):
        with self.assertRaises(ValueError):
            build.generation_hold_note(pathlib.Path("unused"), b'{"held": null,')


def route_evidence(generations, withheld=""):
    """The evidence file's exact text: `withheld` names the routes, by word."""
    return (f"in-run generations: {generations}\n"
            f"detail fills withheld: {'yes' if 'detail' in withheld else 'no'}\n"
            f"evaluation costs withheld: {'yes' if 'evaluation' in withheld else 'no'}\n")


class RouteEvidenceReaderTests(unittest.TestCase):
    """The build layer reads fetch_aa.py's route evidence by its content.

    fetch_aa.py writes data/cost-breakdown-window.txt every hour (issue
    #441). The one reader returns (in-run generations, withheld routes) for
    the exact text the writer renders, and None -- no recorded mismatch, so
    an emptied axis refuses -- for an absent file and for any other bytes,
    the older one-line all-dropped marker included.
    """

    def test_the_written_format_reads_back(self):
        # The literal pins the persisted format; the rendered rows pin the
        # writer and the reader to each other over every combination.
        with tempfile.TemporaryDirectory() as tmp:
            data_dir = pathlib.Path(tmp)
            self.assertIsNone(build.read_route_evidence(data_dir))
            path = data_dir / build.ROUTE_EVIDENCE_NAME
            path.write_text(route_evidence(4, "detail"), encoding="utf-8")
            self.assertEqual(build.read_route_evidence(data_dir), (4, {"detail"}))
            for generations, detail, evaluation in ((1, False, False), (2, True, False),
                                                    (3, False, True), (12, True, True)):
                path.write_text(build.render_route_evidence(generations, detail, evaluation),
                                encoding="utf-8")
                withheld = {"detail"} if detail else set()
                self.assertEqual(build.read_route_evidence(data_dir),
                                 (generations, withheld | ({"evaluation"} if evaluation else set())))

    def test_any_other_bytes_record_no_mismatch(self):
        good = route_evidence(3, "detail evaluation")
        with tempfile.TemporaryDirectory() as tmp:
            path = pathlib.Path(tmp) / build.ROUTE_EVIDENCE_NAME
            for bad in ("every cost breakdown dropped as another generation's: 185 model(s), "
                        "first apodex-1-1; 3 generation(s) observed in-run\n",
                        good + "extra\n", good.rstrip("\n"), good.replace("3", "0"),
                        good.replace("yes", "maybe", 1), good.replace("detail", "Detail"), ""):
                with self.subTest(bad=bad):
                    path.write_text(bad, encoding="utf-8")
                    self.assertIsNone(build.read_route_evidence(path.parent))
            path.write_bytes(b"\xff\xfe")
            self.assertIsNone(build.read_route_evidence(path.parent))
            # Unreadable is absent too: an OSError other than a missing file.
            path.unlink()
            path.mkdir()
            self.assertIsNone(build.read_route_evidence(path.parent))

    def test_a_crlf_checkout_reads_back(self):
        # A Windows autocrlf checkout of the committed evidence (no eol rule
        # covers it) hands the reader CRLF line ends; it is the same evidence.
        with tempfile.TemporaryDirectory() as tmp:
            path = pathlib.Path(tmp) / build.ROUTE_EVIDENCE_NAME
            path.write_bytes(route_evidence(2, "evaluation").replace("\n", "\r\n").encode("utf-8"))
            self.assertEqual(build.read_route_evidence(path.parent), (2, {"evaluation"}))


class EmptyAxisGuardTests(unittest.TestCase):
    """The guard refusing a capture that leaves a rendered axis with nothing
    on it.

    The page renders FOUR axes -- coding, intelligence and agentic against
    their cost per task, plus parameters against the Intelligence
    Index -- and an emptied scatter reads as "nothing qualifies" rather than
    "the pipeline broke" (the guard's own comment in build.py). One pin per
    axis: a capture whose rows carry no pair for that axis is refused naming
    it, and the refusal leaves no page behind to publish. The parameters pin
    uses the pre-rename capture shape (`totalParameters`, which AA renamed to
    `parameters`) as its empty input: a stale capture must fail red and force
    a re-capture, never be resuscitated by a reader fallback (the rename is
    fetch_aa.py's gap-fill job).
    """

    # The stamp fetch_aa.py writes, so a refusal below can only come from the
    # axis guard and not from the stamp guard that runs ahead of it.
    STAMP = "2026-09-29\n"

    @contextlib.contextmanager
    def capture(self, models, agents):
        """A hermetic capture of the given model/agent records.

        Yields the output path inside the live temp directory (so a refusal
        test can assert nothing was written to it) and restores the module
        paths in `finally`, the same redirection convention the stamp and
        escaping tests use.
        """
        with tempfile.TemporaryDirectory(prefix=".issue-54-build-", dir=build.ROOT) as tmp:
            root = pathlib.Path(tmp)
            raw = root / "aa-raw-models.json"
            agents_raw = root / "aa-raw-coding-agents.json"
            output = root / "frontier-models.html"
            raw.write_text(json.dumps(models), encoding="utf-8")
            agents_raw.write_text(json.dumps(agents), encoding="utf-8")
            (root / "captured-at.txt").write_text(self.STAMP, encoding="utf-8")
            old_raw, old_agents, old_out = build.RAW, build.AGENTS_RAW, build.OUT
            try:
                build.RAW, build.AGENTS_RAW, build.OUT = raw, agents_raw, output
                yield output
            finally:
                build.RAW, build.AGENTS_RAW, build.OUT = old_raw, old_agents, old_out

    @staticmethod
    def run_build():
        with contextlib.redirect_stdout(io.StringIO()):
            build.main()

    @staticmethod
    def payload_of(output: pathlib.Path) -> dict:
        html = output.read_text(encoding="utf-8")
        marker = "const DATA = "
        start = html.index(marker) + len(marker)
        end = html.index(";\n(function(){", start)
        return json.loads(html[start:end])

    def test_a_capture_with_no_coding_pair_is_refused_naming_coding(self):
        # The agent record lost its cost half: `indexScore` without
        # `mean.costUsd` is dropped by the extractor, so no row renders on the
        # coding chart. The metric axes are enumerated from the model side
        # too, but coding comes only from agent rows.
        with self.capture([model_fixture()], [agent_fixture(cost=None)]) as output:
            with self.assertRaises(SystemExit) as raised:
                self.run_build()

            self.assertIn("no rows carry a score/cost pair for: coding", str(raised.exception))
            self.assertFalse(output.exists(), "refusal still wrote the page")

    def test_a_capture_with_no_intelligence_pair_is_refused_naming_intelligence(self):
        # A model record with no intelligenceIndex. The refusal also names
        # parameters -- the parameters chart plots the Intelligence Index, so
        # an intelligence-less capture empties that axis too -- but the pin
        # holds the guard only to naming THIS axis.
        with self.capture([model_fixture(intelligence=None)], [agent_fixture()]) as output:
            with self.assertRaises(SystemExit) as raised:
                self.run_build()

            message = str(raised.exception)
            self.assertIn("no rows carry a score/cost pair for: intelligence", message)
            self.assertFalse(output.exists(), "refusal still wrote the page")

    def test_a_capture_with_no_parameters_is_refused_naming_parameters(self):
        # A stale capture in AA's pre-rename shape, where the parameter count
        # rode `totalParameters`.
        # The row is otherwise fully measured, so the metric axes stay
        # alive and parameters is the only axis named -- the refusal must come
        # from the guard, not from a reader quietly falling back to the old
        # field, which would publish a chart that looks fine and is empty.
        stale = model_fixture()
        del stale["parameters"]
        stale["totalParameters"] = 27
        with self.capture([stale], [agent_fixture()]) as output:
            with self.assertRaises(SystemExit) as raised:
                self.run_build()

            self.assertIn("no rows carry a score/cost pair for: parameters", str(raised.exception))
            # The window branch must not swallow this one: the shape-change
            # wording stays the no-window capture's refusal, so pin it
            # positively, not by the absence of an edit.
            self.assertIn("changed shape", str(raised.exception))
            self.assertFalse(output.exists(), "refusal still wrote the page")

    def test_a_window_hour_with_every_axis_plotted_publishes(self):
        # The window shape seen in production: the merge dropped every
        # breakdown, leaving the leaderboard's bare scalar (exactly what
        # check_cost_breakdown counts as dropped). Every axis still plots on
        # that total, so evidence of withheld routes beside it changes
        # nothing: the hour publishes like any other.
        window_model = model_fixture()
        window_model["intelligenceIndexCostPerTask"] = 0.75
        with self.capture([window_model], [agent_fixture()]) as output:
            (output.parent / build.ROUTE_EVIDENCE_NAME).write_text(
                route_evidence(4, "detail evaluation"), encoding="utf-8")
            self.run_build()

            stats = self.payload_of(output)["stats"]
            self.assertEqual(stats["metricCounts"], {"coding": 1, "intelligence": 1, "agentic": 1})
            self.assertEqual(stats["parameterCount"], 1)

    def test_main_reads_the_evidence_beside_the_capture(self):
        # The guard's evidence through main(): an unexplained axis in a
        # multi-generation hour refuses naming the count, never a shape
        # change; the same capture beside the older all-dropped marker line
        # has no evidence that parses, so it is the shape change.
        corner = model_fixture(intelligence=None)
        for text, wording in ((route_evidence(3, "detail evaluation"), "3 generation(s) observed in-run"),
                              ("every cost breakdown dropped as another generation's: 1 model(s), "
                               "first fixture-model; 3 generation(s) observed in-run\n", "changed shape")):
            with self.subTest(wording=wording), self.capture([corner], [agent_fixture()]) as output:
                (output.parent / build.ROUTE_EVIDENCE_NAME).write_text(text, encoding="utf-8")
                with self.assertRaises(SystemExit) as raised:
                    self.run_build()
                message = str(raised.exception)
                self.assertIn("no rows carry a score/cost pair for: intelligence, parameters -- ", message)
                self.assertIn(wording, message)
                self.assertEqual("changed shape" in message, wording == "changed shape")
                self.assertFalse(output.exists(), "refusal still wrote the page")

    def test_a_fully_measured_capture_builds_and_names_all_four_axes_nonzero(self):
        # The healthy control: the guard enumerates the same stats the page
        # renders, so a fully measured capture must build -- and its payload
        # must show every rendered axis nonzero, the exact numbers the guard
        # reads. (One model row carrying intelligence + parameters, one agent
        # row carrying the coding pair.)
        with self.capture([model_fixture()], [agent_fixture()]) as output:
            self.run_build()

            stats = self.payload_of(output)["stats"]
            self.assertEqual(stats["metricCounts"], {"coding": 1, "intelligence": 1, "agentic": 1})
            self.assertEqual(stats["parameterCount"], 1)


class WindowHoldTests(unittest.TestCase):
    """An AA update window holds the page instead of failing red (issue #441).

    The hold predicate and its evidence: the route evidence records >= 2
    generations observed in-run AND, for every emptied axis, the route that
    axis needs as withheld (parameters: the detail route's fills; agentic:
    the GDPval-AA evaluation's costs; intelligence and coding: none). The
    guard table holds one row per branch and per conjunct limb; main() and
    the real command line prove the typed exception holds the page and
    never escapes the wrapper as a traceback.
    """

    # The stamp fetch_aa.py writes, so a refusal below can only come from the
    # axis guard and not from the stamp guard that runs ahead of it.
    STAMP = "2026-09-29\n"

    @contextlib.contextmanager
    def capture(self, models, agents):
        """A hermetic capture of the given model/agent records.

        Yields the output path inside the live temp directory (so a refusal
        test can assert nothing was written to it) and restores the module
        paths in `finally`, the same redirection convention the stamp and
        escaping tests use.
        """
        with tempfile.TemporaryDirectory(prefix=".issue-54-build-", dir=build.ROOT) as tmp:
            root = pathlib.Path(tmp)
            raw = root / "aa-raw-models.json"
            agents_raw = root / "aa-raw-coding-agents.json"
            output = root / "frontier-models.html"
            raw.write_text(json.dumps(models), encoding="utf-8")
            agents_raw.write_text(json.dumps(agents), encoding="utf-8")
            (root / "captured-at.txt").write_text(self.STAMP, encoding="utf-8")
            old_raw, old_agents, old_out = build.RAW, build.AGENTS_RAW, build.OUT
            try:
                build.RAW, build.AGENTS_RAW, build.OUT = raw, agents_raw, output
                yield output
            finally:
                build.RAW, build.AGENTS_RAW, build.OUT = old_raw, old_agents, old_out

    @staticmethod
    def run_build():
        with contextlib.redirect_stdout(io.StringIO()):
            build.main()

    @staticmethod
    def payload_of(output: pathlib.Path) -> dict:
        html = output.read_text(encoding="utf-8")
        marker = "const DATA = "
        start = html.index(marker) + len(marker)
        end = html.index(";\n(function(){", start)
        return json.loads(html[start:end])

    # (emptied axes, recorded evidence, outcome); evidence is (in-run
    # generations, withheld routes), outcome None builds the page.
    GUARD_TABLE = (
        # Nothing empty builds, whatever the evidence (all() over [] is true).
        ([], (3, {"detail", "evaluation"}), None),
        # The detail limb at and below the 2-generation boundary, and with no evidence.
        (["parameters"], (3, {"detail"}), "hold"),
        (["parameters"], (2, {"detail"}), "hold"),
        (["parameters"], (1, {"detail"}), "shape"),
        (["parameters"], None, "shape"),
        # A withheld route explains only its own axis.
        (["parameters"], (3, {"evaluation"}), "window"),
        (["agentic"], (3, {"evaluation"}), "hold"),
        (["agentic"], (3, {"detail"}), "window"),
        # The evaluation joined yet left agentic empty: a refusal either way.
        (["agentic"], (2, set()), "window"),
        (["agentic"], (1, set()), "shape"),
        # Every empty axis must trace (all, not any); intelligence and coding never do.
        (["agentic", "parameters"], (4, {"detail", "evaluation"}), "hold"),
        (["agentic", "parameters"], (3, {"evaluation"}), "window"),
        (["intelligence", "parameters"], (3, {"detail", "evaluation"}), "window"),
        (["coding"], (4, {"detail", "evaluation"}), "window"),
        (["intelligence"], (4, {"detail", "evaluation"}), "window"),
    )

    def test_the_guard_holds_only_when_every_empty_axis_traces_to_a_withheld_route(self):
        for empty, evidence, outcome in self.GUARD_TABLE:
            with self.subTest(empty=empty, evidence=evidence):
                if outcome is None:
                    self.assertIsNone(build.guard_empty_axes(empty, evidence))
                    continue
                with self.assertRaises(build.WindowHold if outcome == "hold" else SystemExit) as raised:
                    build.guard_empty_axes(empty, evidence)
                message = str(raised.exception)
                self.assertIn("no rows carry a score/cost pair for: " + ", ".join(empty) + " -- ", message)
                held = "holding the page: the last good page stays live, AA's capture neither commits nor publishes this hour"
                self.assertEqual(("unchanged / window" in message, held in message), (outcome == "hold",) * 2)
                # Only a windowless capture claims a shape change; only a hold denies one.
                self.assertEqual("changed shape" in message, outcome == "shape")
                self.assertEqual("not a shape change" in message, outcome == "hold")
                if evidence is not None and outcome != "shape":
                    self.assertIn(f"{evidence[0]} generation(s) observed in-run", message)
                # Every refusal carries the agentic note exactly when agentic is empty.
                self.assertEqual("; agentic:" in message, "agentic" in empty and outcome != "hold")

    def test_a_held_hour_writes_no_page(self):
        # main() raises the typed hold and writes nothing: the capture gate
        # catches it on the fresh side and reports the hour unchanged,
        # instead of the refusal's nonzero exit, which would go red although
        # nothing is broken. One row per withheld route and the issue's
        # four-generation hour with both; each row's capture empties exactly
        # the axes its routes feed, read through main() from the data dir.
        no_agentic = model_fixture(gdpval_cost=None)
        no_parameters = model_fixture()
        del no_parameters["parameters"]
        both = dict(no_agentic)
        del both["parameters"]
        for model, generations, withheld, axes in (
                (no_parameters, 3, "detail", "parameters"),
                (no_agentic, 3, "evaluation", "agentic"),
                (both, 4, "detail evaluation", "agentic, parameters")):
            with self.subTest(axes=axes), self.capture([model], [agent_fixture()]) as output:
                (output.parent / build.ROUTE_EVIDENCE_NAME).write_text(
                    route_evidence(generations, withheld), encoding="utf-8")
                with self.assertRaises(build.WindowHold) as raised:
                    self.run_build()

                self.assertIn(f"for: {axes} -- the capture records {generations} generation(s) "
                              "observed in-run", str(raised.exception))
                self.assertFalse(output.exists(), "hold still wrote the page")

    def test_the_hold_evidence_never_reaches_the_page(self):
        # fetch_aa.py rewrites the evidence every hour and the capture gate
        # compares rendered pages, so evidence that reached the page would
        # make every hour whose count moved look like news and commit it.
        # The same healthy capture builds byte-identical pages beside no
        # evidence, a quiet hour's and a four-generation window's.
        pages = []
        for text in (None, route_evidence(1), route_evidence(4, "detail evaluation")):
            with self.capture([model_fixture()], [agent_fixture()]) as output:
                if text is not None:
                    (output.parent / build.ROUTE_EVIDENCE_NAME).write_text(text, encoding="utf-8")
                self.run_build()
                pages.append(output.read_text(encoding="utf-8"))
        self.assertEqual(pages[1], pages[0])
        self.assertEqual(pages[2], pages[0])

    def run_cli_with_corner(self, evidence=route_evidence(3, "detail")) -> tuple[
            subprocess.CompletedProcess, pathlib.Path]:
        """The real command line over a corner capture, driven the way
        CorruptCaptureTests drives a truncated one: build.py copied into a
        throwaway tree beside a data/ directory holding the corner-shaped
        capture, its 3-generation evidence and the stamp -- exactly the layout
        the hourly refresh runs. Nothing outside the temp tree is touched;
        the copy resolves its own ROOT there."""
        with tempfile.TemporaryDirectory(
                prefix=".issue-232-build-", dir=build.ROOT) as tmp:
            root = pathlib.Path(tmp)
            (root / "data").mkdir()
            # The builder is build.py plus the module it imports, so the
            # temp tree carries both, the way the checkout lays them out.
            for module in ("build.py", "page_format.py", "page_style.py"):
                (root / module).write_text(
                    (build.ROOT / module).read_text(encoding="utf-8"),
                    encoding="utf-8")
            # The corner shape the gate's corner_capture produces: every
            # decomposable cost replaced by the bare scalar the merge leaves
            # and every parameter count gone -- parameters empty,
            # intelligence alive on the scalar total.
            models = json.loads(
                (PIPELINE_FIXTURES / "aa-raw-models.json").read_text(
                    encoding="utf-8"))
            for record in models:
                if isinstance(record.get("intelligenceIndexCostPerTask"), dict):
                    record["intelligenceIndexCostPerTask"] = 0.75
                record.pop("parameters", None)
            (root / "data" / "aa-raw-models.json").write_text(
                json.dumps(models), encoding="utf-8")
            (root / "data" / "aa-raw-coding-agents.json").write_bytes(
                (PIPELINE_FIXTURES / "aa-raw-coding-agents.json").read_bytes())
            (root / "data" / "captured-at.txt").write_text(
                self.STAMP, encoding="utf-8")
            (root / "data" / build.ROUTE_EVIDENCE_NAME).write_text(
                evidence, encoding="utf-8")
            proc = subprocess.run(
                [sys.executable, str(root / "build.py")],
                capture_output=True, text=True, timeout=120, check=False)
            return proc, root

    def test_the_cli_wrapper_prints_the_hold_report_and_exits_zero(self):
        # The WindowHold docstring's CLI-wrapper claim, pinned against the
        # real command line: a manual python3 build.py during a corner
        # prints the hold report on stdout and exits 0 -- no traceback, and
        # out/frontier-models.html never appears.
        proc, root = self.run_cli_with_corner()

        self.assertEqual(proc.returncode, 0)
        self.assertIn("unchanged / window", proc.stdout)
        self.assertIn("3 generation(s) observed in-run", proc.stdout)
        self.assertNotIn("Traceback", proc.stderr)
        self.assertFalse(
            (root / "out" / "frontier-models.html").exists(),
            "the held hour still wrote a page")

    def test_the_cli_refuses_an_unexplained_window_hour_red(self):
        # The same corner beside evidence that withheld no route: the real
        # command line exits nonzero with the refusal on stderr, naming the
        # count it saw and never a shape change, and writes no page.
        proc, root = self.run_cli_with_corner(route_evidence(2))

        self.assertEqual(proc.returncode, 1)
        self.assertIn("for: parameters -- the capture records 2 generation(s) observed in-run",
                      proc.stderr)
        self.assertNotIn("changed shape", proc.stderr)
        self.assertNotIn("unchanged / window", proc.stdout)
        self.assertFalse((root / "out" / "frontier-models.html").exists(),
                         "the refused hour still wrote a page")

    def test_an_agentic_refusal_names_what_the_evaluation_read_did(self):
        # The agentic note follows the evidence: a withheld evaluation matched
        # no look; a joined one paired with no Elo, and in a quiet hour either
        # route's field can be why; only absent evidence says "matched none".
        reread = " -- re-read the GDPval-AA evaluation page"
        for empty, evidence, said in (
                (["agentic", "intelligence"], (3, {"evaluation"}),
                 "; agentic: the GDPval-AA evaluation read matched none of the run's "
                 "leaderboard looks" + reread),
                (["agentic"], (2, {"detail"}),
                 "; agentic: the GDPval-AA evaluation read joined, yet no row pairs its "
                 "cost with a GDPval-AA Elo" + reread),
                (["agentic"], None, "matched none of the run's leaderboard generations, "
                 "or its fields changed shape)" + reread),
                (["agentic"], (1, set()), "; agentic: the GDPval-AA evaluation read joined, as a quiet run's always "
                 "does, yet no row pairs a GDPval-AA Elo with its cost: a field on the leaderboard or the evaluation "
                 "read changed shape or went empty -- re-read the leaderboard and the GDPval-AA evaluation page")):
            with self.subTest(evidence=evidence), self.assertRaises(SystemExit) as raised:
                build.guard_empty_axes(empty, evidence)
            self.assertIn(said, str(raised.exception))


class MergeCapturesTests(unittest.TestCase):
    """Shared models publish the leaderboard's generation.

    AA's two routes are independently cached pages and its data lands on them
    at different times, so one capture can straddle an update -- which would
    flip the published page between two generations, hour by hour. The
    leaderboard route is the authority; the detail route is a gap-fill that
    supplies only what the leaderboard does not ship (parameters, licence,
    release date, the per-evaluation cost breakdown) and never overrides a
    value it does. There is no disagreement state to resolve: a conflicting
    detail value simply loses, silently and always.
    """

    def test_the_leaderboard_bare_number_wins_over_the_detail_routes_object(self):
        # Same key, different SHAPE: the leaderboard flattened
        # intelligenceIndexCostPerTask to its bare total while the detail route
        # kept the object. The object is a fill, so it is taken whole -- but
        # hung under the LEADERBOARD's number, which is the generation being
        # published and the value the cost axis plots. The detail route's own
        # total is discarded rather than compared.
        leaderboard, detail_route = route_pair()
        detail_route["intelligenceIndexCostPerTask"]["cost"]["total"] = 0.99

        merged = build.merge_captures([leaderboard], [detail_route])[0]

        pair = merged["intelligenceIndexCostPerTask"]
        self.assertIsInstance(pair, dict)
        self.assertEqual(pair["cost"]["total"], 0.75)
        # ...and the breakdown rides along, since it still decomposes that
        # number -- the shape this key really ships.
        self.assertEqual([e["slug"] for e in pair["evaluations"]], list(WEIGHTS))

    def test_a_breakdown_that_does_not_sum_drops_whole_and_leaves_the_scalar(self):
        # The detail route is the STALE one, so its breakdown can belong to the
        # previous generation's total: it decomposes a number that is not the
        # one being published. A breakdown that does not sum to the
        # leaderboard's is not that total's breakdown, so it is dropped whole
        # rather than hung under it.
        leaderboard, detail_route = route_pair()
        detail_route["intelligenceIndexCostPerTask"]["evaluations"] = v5_evaluations(1.2)

        merged = build.merge_captures([leaderboard], [detail_route])[0]

        # The plain scalar survives, and it is the LEADERBOARD's number.
        self.assertEqual(merged["intelligenceIndexCostPerTask"], 0.75)
        # The intelligence axis, which reads the scalar, is untouched: the
        # LEADERBOARD's number, carried through untouched rather than
        # recomputed, so equality is the exact claim here.
        self.assertEqual(
            build.capability_cost_per_task(merged, "intelligence"), 0.75)

    def test_a_detail_value_never_overrides_a_leaderboard_value(self):
        # The whole rule in one pair of records: two shared fields disagree,
        # the leaderboard's copies are what the capture carries, and the
        # detail-only fields still fill -- so a conflicting detail value costs
        # a value the page would otherwise render and nothing else.
        leaderboard, detail_route = route_pair()
        leaderboard["intelligenceIndex"] = 51
        leaderboard["licenseName"] = "Leaderboard Licence"
        detail_route["intelligenceIndex"] = 52
        detail_route["licenseName"] = "Detail Licence"
        detail_route["parameters"] = 27

        merged = build.merge_captures([leaderboard], [detail_route])[0]

        self.assertEqual(merged["intelligenceIndex"], 51)
        self.assertEqual(merged["licenseName"], "Leaderboard Licence")
        # The gap-fill half of the rule is untouched by the conflict.
        self.assertEqual(merged["parameters"], 27)
        self.assertEqual(merged["name"], "Fixture Model (high)")


class SplitEffortTests(unittest.TestCase):
    """What `split_effort` may strip.

    AA encodes the effort knob in the model name and there is no field for it
    (AGENTS.md "Effort levels"), so the strip is load-bearing: only the effort
    component may go -- `(Adaptive Reasoning, Max Effort)` keeps its config
    list -- while `(Reasoning)`, `(Non-reasoning)` and date snapshots like
    `(Jan '25)` identify genuinely different models and must survive. Every
    expected pair below is what the split must return, whatever its
    implementation.
    """

    def test_only_the_effort_component_is_stripped_from_a_config_list(self):
        # The AGENTS.md example verbatim: the effort clause goes, the rest of
        # the parenthetical stays.
        self.assertEqual(
            build.split_effort("Model (Adaptive Reasoning, Max Effort)"),
            ("Model (Adaptive Reasoning)", "max"))

    def test_reasoning_marks_survive(self):
        # A reasoning marker names a different model, not a setting of one.
        for suffix, why in ((" (Reasoning)", "reasoning"),
                            (" (Non-reasoning)", "non-reasoning")):
            with self.subTest(why=why):
                self.assertEqual(
                    build.split_effort("Model" + suffix), ("Model" + suffix, None))

    def test_a_date_snapshot_survives(self):
        self.assertEqual(
            build.split_effort("Model (Jan '25)"), ("Model (Jan '25)", None))

    def test_every_bare_effort_level_is_stripped_as_the_label(self):
        for level in ("minimal", "low", "medium", "high", "xhigh", "max"):
            for written in (level, level + " effort", level.upper(),
                            level.capitalize() + " EFFORT"):
                with self.subTest(level=level, written=written):
                    self.assertEqual(
                        build.split_effort(f"Model ({written})"),
                        ("Model", level))

    def test_an_all_effort_group_disappears_whole(self):
        # Every part of the parenthetical is an effort word, so nothing is
        # kept and the group goes with them; the label is the first effort
        # found, which is what the page's effort filter reads.
        self.assertEqual(build.split_effort("Model (high, low)"), ("Model", "high"))

    def test_effort_is_pulled_out_of_a_mixed_group_from_either_end(self):
        self.assertEqual(
            build.split_effort("Model (Reasoning, high)"), ("Model (Reasoning)", "high"))
        self.assertEqual(
            build.split_effort("Model (high, Reasoning)"), ("Model (Reasoning)", "high"))

    def test_the_first_effort_across_groups_names_the_label(self):
        self.assertEqual(
            build.split_effort("Model (low) (Reasoning)"), ("Model (Reasoning)", "low"))
        self.assertEqual(
            build.split_effort("Model (medium) (Jan '25)"), ("Model (Jan '25)", "medium"))
        self.assertEqual(
            build.split_effort("M (a, low, b, xhigh)"), ("M (a, b)", "low"))

    def test_a_dict_repr_effort_group_is_effort(self):
        # AA's own displayLabel carries a dict-repr effort group on some agent
        # runs -- "Codex - GPT-6 Luna (max) ({'reasoning_effort':
        # 'max'})". The dict is the same effort knob in AA's encoding, so it
        # strips like the bare-word group before it instead of riding into
        # the base name and eating 28 of the chart label's 34 characters.
        self.assertEqual(
            build.split_effort(
                "Codex - GPT-6 Luna (max) ({'reasoning_effort': 'max'})"),
            ("Codex - GPT-6 Luna", "max"))

    def test_a_dict_group_that_is_not_an_effort_dict_is_kept(self):
        # A typo'd key or a non-effort value is not the knob: the group stays
        # verbatim and no effort label is read off it.
        self.assertEqual(
            build.split_effort(
                "Opencode - GLM-5.3 ({'reasoning_gpt_effort': 'max'})"),
            ("Opencode - GLM-5.3 ({'reasoning_gpt_effort': 'max'})", None))
        self.assertEqual(
            build.split_effort(
                "Model ({'reasoning_effort': 'widescreen'})"),
            ("Model ({'reasoning_effort': 'widescreen'})", None))

    def test_an_empty_group_is_kept_untouched(self):
        # Nothing is stripped from "()" -- it carries no effort word, and the
        # regex-shaped reader it replaces also kept it.
        self.assertEqual(build.split_effort("Model ()"), ("Model ()", None))

    def test_unclosed_parens_are_kept_verbatim(self):
        # The input class behind issue #47's slow case: a "(" with no ")"
        # after it can never form a group, so the name must come back exactly
        # as it went in.
        self.assertEqual(build.split_effort("a ( b ( c"), ("a ( b ( c", None))

    def test_surrounding_whitespace_normalizes_to_one_space(self):
        # Whatever the reader between the name and a kept group, one space is
        # what lands in the base name -- and a stripped all-effort group takes
        # its preceding whitespace with it.
        self.assertEqual(
            build.split_effort("Model   (high)  (Reasoning)"),
            ("Model (Reasoning)", "high"))
        self.assertEqual(build.split_effort("Model\t(minimal)"), ("Model", "minimal"))


class DisplayLabelTests(unittest.TestCase):
    """The compact chart label `display_label` builds.

    Chart labels truncate at 34 characters, and the effort knob -- the one
    word that distinguishes variants of one model -- can sit at the END of
    long names: four Claude Opus 5.5 effort variants share a 33-char prefix,
    so a plain truncation would render all four identically. `display_label`
    re-attaches the first effort word immediately after the model name,
    before any kept groups, so the distinguishing word survives the cap;
    everything that is not effort keeps its place.
    """

    def test_the_effort_word_moves_before_the_kept_groups(self):
        # The live capture's long shape: the effort word lands well inside
        # the 34-char cap and the config list keeps its place after it.
        self.assertEqual(
            build.display_label(
                "Claude Opus 5.5 (Adaptive Reasoning, Max Effort, "
                "Default Fallback)"),
            "Claude Opus 5.5 (max) (Adaptive Reasoning, Default Fallback)")

    def test_a_dict_repr_effort_group_compacts_to_the_bare_word(self):
        self.assertEqual(
            build.display_label(
                "Codex - GPT-6 Luna (max) ({'reasoning_effort': 'max'})"),
            "Codex - GPT-6 Luna (max)")

    def test_the_effort_word_moves_in_front_of_a_kept_group(self):
        self.assertEqual(
            build.display_label("Model (Reasoning, high)"),
            "Model (high) (Reasoning)")

    def test_names_without_a_moving_effort_knob_are_unchanged(self):
        # A date snapshot, a reasoning marker, a bare name and an already
        # bare-effort name all round-trip exactly.
        for name in ("Model (Jan '25)", "Model (Reasoning)", "Model",
                     "Model (max)"):
            with self.subTest(name=name):
                self.assertEqual(build.display_label(name), name)

    def test_the_first_effort_across_groups_names_the_compact_label(self):
        self.assertEqual(
            build.display_label("M (a, low, b, xhigh)"), "M (low) (a, b)")

    def test_both_row_builders_carry_the_compact_label(self):
        # The page's chart labels render from r.label (assignLabels), so the field
        # must reach the payload from BOTH row universes and equal display_label of
        # the row's own name.
        model = model_fixture()
        model["name"] = (
            "Fixture Model (Adaptive Reasoning, Max Effort, Default Fallback)")
        agent = agent_fixture(
            label="Fixture Agent - Model (max) "
                  "({'reasoning_effort': 'max'})")
        rows = build.build_rows([model])
        rows += build.build_agent_rows([agent], [model])
        self.assertEqual(len(rows), 2)
        for row in rows:
            self.assertEqual(row["label"], build.display_label(row["name"]))


class DisplayNameTests(unittest.TestCase):
    """The reader-facing FULL name, with AA's dict form decoded.

    Per group, per comma-part, `display_name` keeps a plain effort part verbatim,
    DROPS a dict-form effort part whose effort word already appears as a plain
    effort part anywhere in the name, REWRITES such a part to the bare effort
    word otherwise, and keeps everything else verbatim. The drop reads only the
    raw name's plain parts, so it is order-independent by design.
    """

    def test_a_dict_echo_after_the_plain_effort_drops(self):
        self.assertEqual(
            build.display_name("X (max) ({'reasoning_effort': 'max'})"),
            "X (max)")

    def test_a_dict_without_a_plain_twin_rewrites_to_the_bare_word(self):
        self.assertEqual(
            build.display_name("X ({'reasoning_effort': 'max'})"), "X (max)")

    def test_a_dict_whose_effort_differs_from_the_plain_one_rewrites(self):
        # A different effort word is not an echo of the plain part: it
        # decodes in place and the plain part stays verbatim.
        self.assertEqual(
            build.display_name("X (high) ({'reasoning_effort': 'low'})"),
            "X (high) (low)")

    def test_a_dict_part_inside_a_mixed_group_rewrites_in_place(self):
        # No plain effort part anywhere, so the dict decodes where it sits
        # and the kept group re-renders around it.
        self.assertEqual(
            build.display_name(
                "X (Adaptive Reasoning, {'reasoning_effort': 'max'})"),
            "X (Adaptive Reasoning, max)")

    def test_the_drop_decision_is_order_independent(self):
        # The dict group cleans the same on either side of its plain twin.
        self.assertEqual(
            build.display_name("X ({'reasoning_effort': 'max'}) (max)"),
            "X (max)")
        self.assertEqual(
            build.display_name("X (max) ({'reasoning_effort': 'max'})"),
            "X (max)")

    def test_the_drop_and_the_key_are_case_insensitive(self):
        # EFFORT/EFFORT_DICT match case-insensitively: an XHIGH dict value
        # drops against a plain (xhigh), and an uppercased key is still the
        # knob. The rewritten word itself stays as captured -- the verbatim
        # rule every kept part follows.
        self.assertEqual(
            build.display_name("X (xhigh) ({'reasoning_effort': 'XHIGH'})"),
            "X (xhigh)")
        self.assertEqual(
            build.display_name("X ({'REASONING_EFFORT': 'max'})"), "X (max)")
        self.assertEqual(
            build.display_name("X ({'reasoning_effort': 'XHIGH'})"),
            "X (XHIGH)")

    def test_a_dict_that_is_not_an_effort_dict_survives_verbatim(self):
        self.assertEqual(
            build.display_name("X ({'temperature': 'high'})"),
            "X ({'temperature': 'high'})")

    def test_kept_groups_and_parens_free_names_are_unchanged(self):
        for name in ("X (Adaptive Reasoning)", "X (Reasoning)", "X (Jan '25)",
                     "X", "X (high)"):
            with self.subTest(name=name):
                self.assertEqual(build.display_name(name), name)

    def test_multiple_dict_groups_decode_independently(self):
        # Two dicts, no plain effort anywhere: each decodes to its own word.
        self.assertEqual(
            build.display_name(
                "X ({'reasoning_effort': 'low'}) (Reasoning) "
                "({'reasoning_effort': 'high'})"),
            "X (low) (Reasoning) (high)")

    def test_an_effort_phrase_counts_as_the_word_for_the_drop(self):
        # split_effort reads "(Max Effort)" and "(max)" as the same knob, so
        # the dict echo of either drops against the other; the kept phrase
        # stays verbatim.
        self.assertEqual(
            build.display_name("X (Max Effort) ({'reasoning_effort': 'max'})"),
            "X (Max Effort)")

    def test_whitespace_renders_like_the_effort_scan(self):
        # A kept group renders with a one-space lead; an emptied group takes
        # its whitespace with it -- the same rules _effort_scan renders by.
        self.assertEqual(
            build.display_name("X   (max)   ({'reasoning_effort': 'max'})"),
            "X (max)")
        self.assertEqual(
            build.display_name(
                "X (max)   ({'reasoning_effort': 'max'})   (Reasoning)"),
            "X (max) (Reasoning)")

    def test_unclosed_parens_are_kept_verbatim(self):
        # The #47 input class: a "(" with no ")" after it opens no group, so
        # the scan stops there and dict text inside it is not decoded.
        raw = "X (max) ({'reasoning_effort': 'max'"
        self.assertEqual(build.display_name(raw), raw)


class DisplayNameRowTests(unittest.TestCase):
    """At the row builders, `"name"` is the cleaned display name.

    Every reader-facing sink -- the JS tooltip, popup, table cells,
    aria-labels, search, the copy-as-Markdown / copy-as-JSON exports -- reads
    the payload's `name`, so cleaning it at the two builders cleans them all.
    Nothing else about a row may move: `base`, `eff` and `label` keep their
    exact current semantics, computed from the RAW label, because the
    Dump-effort collapse keys on `base`.
    """

    # The live capture's dict rows, with the plain form each cleans to. The
    # first rewrites (no plain effort part to echo); the other two drop the dict
    # echo of the plain part in front of them.
    REAL_DICT_LABELS = (
        ("Opencode - GLM-5.3 ({'reasoning_effort': 'max'})",
         "Opencode - GLM-5.3 (max)"),
        ("Codex - GPT-6 Luna (max) ({'reasoning_effort': 'max'})",
         "Codex - GPT-6 Luna (max)"),
        ("Codex - GPT-5.6 Sol (max) ({'reasoning_effort': 'max'})",
         "Codex - GPT-5.6 Sol (max)"),
    )

    @staticmethod
    def without_name(row):
        return {k: v for k, v in row.items() if k != "name"}

    def test_model_rows_carry_the_cleaned_name_and_nothing_else_moves(self):
        dict_model = model_fixture()
        dict_model["name"] = "Fixture Model (high) ({'reasoning_effort': 'high'})"
        clean_model = model_fixture()
        clean_model["name"] = "Fixture Model (high)"

        dict_rows = build.build_rows([dict_model])
        clean_rows = build.build_rows([clean_model])

        self.assertEqual(dict_rows[0]["name"], "Fixture Model (high)")
        self.assertEqual(
            self.without_name(dict_rows[0]), self.without_name(clean_rows[0]))

    def test_agent_rows_carry_the_cleaned_name_and_nothing_else_moves(self):
        dict_agent = agent_fixture(
            label="Fixture Agent - Fixture Model (high) "
                  "({'reasoning_effort': 'high'})")
        clean_agent = agent_fixture(
            label="Fixture Agent - Fixture Model (high)")

        dict_rows = build.build_agent_rows([dict_agent], [model_fixture()])
        clean_rows = build.build_agent_rows([clean_agent], [model_fixture()])

        self.assertEqual(
            dict_rows[0]["name"], "Fixture Agent - Fixture Model (high)")
        self.assertEqual(
            self.without_name(dict_rows[0]), self.without_name(clean_rows[0]))

    def test_no_emitted_row_name_carries_the_dict_text(self):
        models = [model_fixture(slug="m1"), model_fixture(slug="m2")]
        models[0]["name"] = "Fixture Model ({'reasoning_effort': 'low'})"
        agents = [
            agent_fixture(
                label="Agent One - Model ({'reasoning_effort': 'xhigh'})"),
            agent_fixture(
                label="Agent Two - Model (high) "
                      "({'reasoning_effort': 'high'})"),
        ]

        rows = build.build_rows(models) + build.build_agent_rows(agents, models)

        self.assertTrue(rows)
        for row in rows:
            self.assertNotIn("reasoning_effort", row["name"])

    def test_sort_order_is_unchanged_by_the_cleaning(self):
        # The name is the rows' final sort tiebreaker, so rows built from
        # dict-form names must order exactly as rows built from hand-cleaned
        # names do -- here two rows tie on (II, cost) and separate on the
        # name alone.
        def pair(names):
            models = []
            for i, name in enumerate(names):
                m = model_fixture(slug=f"m{i}", intelligence=51)
                m["name"] = name
                models.append(m)
            return [r["name"] for r in build.build_rows(models)]

        self.assertEqual(
            pair(("Zeta ({'reasoning_effort': 'high'})", "Alpha (high)")),
            pair(("Zeta (high)", "Alpha (high)")))

    def test_the_real_capture_rows_clean_to_their_plain_form(self):
        for raw, cleaned in self.REAL_DICT_LABELS:
            with self.subTest(raw=raw):
                rows = build.build_agent_rows(
                    [agent_fixture(label=raw)], [model_fixture()])

                self.assertEqual(len(rows), 1)
                self.assertEqual(rows[0]["name"], cleaned)

    def test_the_built_page_carries_no_dict_effort_text_anywhere(self):
        # The issue's own pin, page-wide: the embedded payload feeds the
        # tooltip, popup, table, aria-labels, search and both copy exports,
        # so one occurrence anywhere means a reader can see the dict.
        html = _build_in_temp_dir()

        self.assertNotIn("reasoning_effort", html)


class SplitEffortScalingTests(unittest.TestCase):
    """A pathological name must degrade to fast processing.

    Driving the EFFORT regex over the whole name is the hazard: a "(" with
    no ")" to its right makes `[^)]*\\)` scan to the end of the string and
    backtrack -- O(parens x remaining length), measured ~62x CPU for 8x the
    groups at the sizes below (18 s for one 20,000-group name). A crafted
    capture carrying such a name passes every schema check and lands in
    `split_effort` through `build_rows`, so the hourly refresh runs it ~680
    times and can time out.

    The pin is a growth ratio, not a wall-clock number: CPU time (immune to
    other processes on the box) for a pathological name at N and 8N, with a
    40x ceiling. A linear scan ratios ~8-12x here; a quadratic scan ratios
    ~47-70x across repeated runs. The absolute ceiling on the large block
    is a belt-and-suspenders gross-regression trip, not the mechanism.

    The measurement is CALIBRATED against the host's clock: each size is
    timed as k repeats inside one block, with k doubled until the smaller
    size's total clears CLOCK_FLOOR -- well above the coarsest tick in the
    CI fleet (Windows process_time ~15.6 ms), whose hosts read a bare
    microsecond-scale sample as 0.0 and would turn the ratio into a
    ZeroDivisionError. Both sizes run the SAME k, so the totals' ratio is
    the per-operation ratio and the ceiling comparison is unchanged. A
    clock that cannot resolve even the calibrated smaller block fails
    loudly naming the clock -- never a division by zero -- and that path
    is pinned with an injected zero-returning clock.
    """

    SIZES = (2500, 20000)
    RATIO_CEILING = 40
    # Well above the coarsest host clock tick in the CI fleet (Windows
    # process_time ~15.6 ms): every accepted measurement clears this.
    CLOCK_FLOOR = 0.05
    LARGE_TOTAL_CPU_CEILING = 5.0

    @staticmethod
    def pathological(groups: int) -> str:
        # Unclosed parens: the shape that drove the quadratic backtracking.
        return "Model (" * groups

    @classmethod
    def block_total(cls, groups: int, k: int, clock) -> float:
        """CPU seconds to split the pathological name k times."""
        name = cls.pathological(groups)
        start = clock()
        for _ in range(k):
            build.split_effort(name)
        return clock() - start

    @classmethod
    def calibrated_totals(cls, clock=time.process_time,
                          k_limit: int = 2 ** 22) -> tuple[float, float, int]:
        """-> (small, large, k): CPU totals for the two sizes at the SAME
        repeat count k, calibrated on the smaller size until its total
        clears CLOCK_FLOOR.

        Raises AssertionError naming the clock when it cannot resolve even
        the calibrated smaller block: a ratio over such a reading would be
        a ZeroDivisionError, not a measurement.
        """
        clock_name = getattr(clock, "__qualname__", None) or repr(clock)
        k = 1
        small = cls.block_total(cls.SIZES[0], k, clock)
        while small <= cls.CLOCK_FLOOR:
            if k >= k_limit:
                raise AssertionError(
                    f"the clock ({clock_name}) cannot resolve the smaller "
                    f"scaling sample ({cls.SIZES[0]}-group name at k={k} "
                    f"repeats reads {small:.4f}s) -- its tick is too coarse "
                    "for the work and the growth ratio would divide by zero")
            k *= 2
            small = cls.block_total(cls.SIZES[0], k, clock)
        large = cls.block_total(cls.SIZES[1], k, clock)
        return small, large, k

    def test_pathological_names_scale_sub_quadratically(self):
        small, large, k = self.calibrated_totals()

        ratio = large / small
        self.assertLess(
            ratio, self.RATIO_CEILING,
            f"split_effort grew {ratio:.1f}x for 8x the groups "
            f"(same k={k} repeats per size, small block {small:.3f}s cpu, "
            f"large block {large:.3f}s cpu) -- super-linear; a crafted "
            "capture can stall the hourly refresh (issue #47)")
        self.assertLess(
            large, self.LARGE_TOTAL_CPU_CEILING,
            f"the large-size block took {large:.3f}s cpu for k={k} repeats "
            "-- split_effort is too slow on a pathological input")

    def test_a_clock_that_cannot_resolve_the_work_fails_loudly(self):
        # Coarse-clock hosts can read a zero interval, a ZeroDivisionError in
        # the ratio; pinned shut: a clock that never advances must trip the
        # loud refusal naming the clock -- never reach the division.
        class ZeroClock:
            """Every measurement reads 0.0: the coarse-tick failure at its
            limit."""

            def __call__(self):
                return 0.0

        with self.assertRaises(AssertionError) as caught:
            self.calibrated_totals(clock=ZeroClock(), k_limit=8)

        message = str(caught.exception)
        self.assertIn("ZeroClock", message)
        self.assertIn("too coarse", message)
        self.assertNotIsInstance(caught.exception, ZeroDivisionError)


class BuildArgvTests(unittest.TestCase):
    """`python3 build.py --help` must print usage, not rebuild
    out/frontier-models.html.

    The parser lives in the __main__ guard (main() keeps its no-argument
    signature, which the direct callers in this suite depend on), so these
    pins drive the real command line as a subprocess and judge it by process
    observables: exit status, stdout, and the output page's mtime -- the side
    effect that must not happen.
    """

    PAGE = build.ROOT / "out" / "frontier-models.html"

    def page_mtime(self):
        return self.PAGE.stat().st_mtime_ns if self.PAGE.exists() else None

    def run_build(self, *argv: str) -> subprocess.CompletedProcess:
        return subprocess.run(
            [sys.executable, str(build.ROOT / "build.py"), *argv],
            cwd=build.ROOT, capture_output=True, text=True, timeout=120,
            check=False)

    def test_help_prints_usage_and_performs_no_build(self):
        before = self.page_mtime()

        proc = self.run_build("--help")

        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("usage:", proc.stdout.lower())
        self.assertIn("frontier-models.html", proc.stdout)
        self.assertEqual(
            self.page_mtime(), before,
            "--help rebuilt out/frontier-models.html")

    def test_an_unknown_flag_is_refused_without_building(self):
        # The negative control for the parser being attached at all: today an
        # unrecognized argument silently built the page, which is how --help
        # got to ship a rebuild. argparse's own refusal (exit 2, usage on
        # stderr) must replace that, still with no page written.
        before = self.page_mtime()

        proc = self.run_build("--definitely-not-a-flag")

        self.assertEqual(proc.returncode, 2)
        self.assertIn("unrecognized arguments", proc.stderr)
        self.assertEqual(
            self.page_mtime(), before,
            "a refused argument still rebuilt out/frontier-models.html")


class CorruptCaptureTests(unittest.TestCase):
    """A truncated capture must fail red naming the reason.

    A capture written by a crashed runner can end mid-file. These pins drive
    the REAL command line -- build.py copied into a throwaway tree beside a
    data/ directory holding the truncated capture, exactly the layout the
    hourly refresh runs -- and judge the process observables: nonzero exit,
    stderr naming the capture and the designed re-capture instruction, and no
    Python traceback. Nothing outside the temp tree is touched; the copy
    resolves its own ROOT there and fails before any output could be written.
    """

    CAPTURES = ("aa-raw-models.json", "aa-raw-coding-agents.json")

    def run_build_with_capture(self, truncate: str) -> tuple[subprocess.CompletedProcess, pathlib.Path]:
        """Run build.py from a temp copy of the tree, with every capture
        present and the named one cut mid-file. -> (process, tree root)."""
        with tempfile.TemporaryDirectory(prefix=".issue-66-build-", dir=build.ROOT) as tmp:
            root = pathlib.Path(tmp)
            (root / "data").mkdir()
            # The builder is build.py plus the module it imports, so the
            # temp tree carries both, the way the checkout lays them out.
            for module in ("build.py", "page_format.py", "page_style.py"):
                (root / module).write_text(
                    (build.ROOT / module).read_text(encoding="utf-8"),
                    encoding="utf-8")
            for name in self.CAPTURES:
                raw = (PIPELINE_FIXTURES / name).read_bytes()
                if name == truncate:
                    raw = raw[: len(raw) // 2]  # valid capture JSON, cut mid-file
                (root / "data" / name).write_bytes(raw)
            proc = subprocess.run(
                [sys.executable, str(root / "build.py")],
                capture_output=True, text=True, timeout=120, check=False)
            return proc, root

    def test_a_truncated_model_capture_fails_naming_the_file_not_a_traceback(self):
        proc, root = self.run_build_with_capture("aa-raw-models.json")

        self.assertNotEqual(proc.returncode, 0)
        self.assertNotIn("Traceback", proc.stderr,
                         "the corrupt capture surfaced as a raw traceback")
        self.assertIn("aa-raw-models.json", proc.stderr)
        self.assertIn("corrupt capture", proc.stderr)
        self.assertIn("fetch_aa.py", proc.stderr,
                      "the refusal does not say what to do about it")
        self.assertFalse(
            (root / "out" / "frontier-models.html").exists(),
            "a corrupt capture still produced a page")

    def test_a_truncated_agents_capture_is_named_by_its_own_file(self):
        # The agents capture is read second; its guard must name IT, not the
        # model capture that parsed fine.
        proc, _ = self.run_build_with_capture("aa-raw-coding-agents.json")

        self.assertNotEqual(proc.returncode, 0)
        self.assertNotIn("Traceback", proc.stderr)
        self.assertIn("aa-raw-coding-agents.json", proc.stderr)
        self.assertNotIn("aa-raw-models.json", proc.stderr.splitlines()[-1])


if __name__ == "__main__":
    unittest.main()


class RetiredMismatchSummaryTests(unittest.TestCase):
    """The retired-model summary names each undominated retired model and the
    frontier (axis) it sits on. AGENTS.md defines MISMATCH as a finding to
    report, not a bug to fix -- a vendor can retire a model that still sits on
    an efficient frontier -- so the summary names the model and the axis,
    which a bare count cannot, and a real finding can be told apart from a
    stale alarm. The finding stays a print and never changes the build's exit
    status. WHICH builds report a mismatch is decided by retired_front, the
    set a count subtraction implies.
    """

    @staticmethod
    def _row(name, *, ii, icost, params=None, dep=False):
        """A minimal model row carrying exactly what metric_of() and
        undominated() read: the intelligence pair, the parameter pair's
        inputs, and the retired flag. No coding pair -- model rows get
        none."""
        return {
            "name": name, "dep": dep, "params": params,
            "ii": ii, "cost": icost,
            "metrics": {
                "coding": None,
                "intelligence": {"score": ii, "cost": icost},
            },
        }

    def _front_of(self, rows):
        intelligence_rows = [
            r for r in rows if r["metrics"]["intelligence"] is not None]
        return [r for r in build.undominated(intelligence_rows) if r["dep"]]

    def test_the_mismatch_names_the_model_and_every_frontier_it_sits_on(self):
        rows = [
            self._row("Retired Champ", ii=51, icost=0.75, params=10, dep=True),
            self._row("Pricey Also-ran", ii=40, icost=5.0, params=100),
        ]
        # Retired Champ is undominated on the intelligence and parameter
        # frontiers and carries no coding pair, so both axes are named, in
        # page order.
        self.assertEqual(
            build.retired_summary(rows, self._front_of(rows)),
            "MISMATCH -- still undominated: Retired Champ "
            "[frontiers: intelligence, parameters]")

    def test_exact_ties_between_retired_models_name_each_one(self):
        # Exact ties survive together on the frontier: neither strictly
        # beats the other, so both are named.
        rows = [
            self._row("Twin A", ii=51, icost=0.75, params=10, dep=True),
            self._row("Twin B", ii=51, icost=0.75, params=10, dep=True),
        ]
        self.assertEqual(
            build.retired_summary(rows, self._front_of(rows)),
            "MISMATCH -- still undominated: Twin A "
            "[frontiers: intelligence, parameters]; "
            "Twin B [frontiers: intelligence, parameters]")

    def test_when_the_numbers_beat_every_retired_model_the_text_says_so(self):
        rows = [
            self._row("Retired Also-ran", ii=40, icost=5.0, dep=True),
            self._row("Cheaper Champ", ii=51, icost=0.75),
        ]
        self.assertEqual(
            build.retired_summary(rows, self._front_of(rows)),
            "metric filter subsumes the vendor flag")

    def test_a_same_named_agent_row_lends_no_frontier_to_the_retired_model(self):
        # The identity guard: an agent row sharing the retired model's
        # display name sits on the coding frontier itself, and the retired
        # MODEL row must not borrow it -- under name matching the summary
        # would claim a coding frontier the model never earned. The second
        # assertion is the live-oracle half: the agent row IS the coding
        # frontier point, so the fixture can carry the collision.
        model = self._row("Retired Champ", ii=51, icost=0.75, params=10, dep=True)
        agent = {
            "name": "Retired Champ", "dep": False, "params": None,
            "ii": None, "cost": None,
            "metrics": {
                "coding": {"score": 40.0, "cost": 0.5},
                "intelligence": None,
            },
        }
        rows = [model, agent]
        self.assertEqual(
            build.retired_summary(rows, self._front_of([model])),
            "MISMATCH -- still undominated: Retired Champ "
            "[frontiers: intelligence, parameters]")
        self.assertEqual(
            build.retired_frontier_axes(rows, agent), ["coding"])

    def test_the_printed_line_names_the_undominated_retired_model(self):
        # Through main() on a mutated fixture: retiring an undominated
        # frontier model must put its name and frontiers on the printed
        # line. The target is chosen from the fixture's frontier;
        # the mutation cannot move the frontier (the retired
        # flag is not a frontier input), so the mismatch is deterministic.
        models = build.read_capture(PIPELINE_FIXTURES / "aa-raw-models.json")
        agents = build.read_capture(PIPELINE_FIXTURES / "aa-raw-coding-agents.json")
        rows = build.build_rows(models) + build.build_agent_rows(agents, models)
        intelligence_rows = [r for r in rows if r["metrics"]["intelligence"]]
        target = next(
            r for r in build.undominated(intelligence_rows)
            if not r["dep"] and "(" not in r["name"])
        match = next(
            m for m in models
            if build.display_name(m.get("name") or m.get("shortName") or "")
            == target["name"])
        match["deprecated"] = True
        name = target["name"]

        with tempfile.TemporaryDirectory(
                prefix=".issue-203-build-", dir=build.ROOT) as tmp:
            raw = pathlib.Path(tmp) / "models.json"
            agents_raw = pathlib.Path(tmp) / "coding-agents.json"
            page_path = pathlib.Path(tmp) / "frontier-models.html"
            raw.write_bytes(json.dumps(models, indent=1).encode("utf-8"))
            agents_raw.write_bytes(
                (PIPELINE_FIXTURES / "aa-raw-coding-agents.json").read_bytes())
            saved = (build.RAW, build.AGENTS_RAW, build.OUT)
            build.RAW, build.AGENTS_RAW, build.OUT = raw, agents_raw, page_path
            buf = io.StringIO()
            try:
                with contextlib.redirect_stdout(buf):
                    build.main(generation_state=None)
            finally:
                build.RAW, build.AGENTS_RAW, build.OUT = saved
        line = next(
            cur for cur in buf.getvalue().splitlines()
            if "vendor-retired models" in cur)
        self.assertIn(
            f"MISMATCH -- still undominated: {name} [frontiers: ", line)


DISPUTE_LEGEND_MARK = "two inconsistent generations"
PROVENANCE_DISPUTE_NOTE = "dispute-bearing"


def disputed_model_fixture():
    """A disputed record per Task 1's pinned interface: the plain fields are
    the canonical-FIRST variant's values, and `genVariants` carries every
    generation's own published values in canonical order, flat maps with
    absent keys absent.

    Variant 2 drops `pin` entirely -- an absent key is a missing marker, and
    a missing-vs-value flip is a fill, never a dispute -- so the pin cell
    must render the single canonical value even in a disputed row. The
    record's `medianOutputTokensPerSecond` is the never-red speed family:
    no variant carries it, and no cell of it may go red.
    """
    m = model_fixture()  # ii 51, cost 0.75
    m.update({
        "contextWindowTokens": 400000,
        "price1mInputTokens": 0.5,
        "price1mOutputTokens": 1.5,
        "medianOutputTokensPerSecond": 120.0,
    })
    m["genVariants"] = [
        {"ii": 51, "cost": 0.75, "gdpvalCost": 8.0, "pin": 0.5, "pout": 1.5, "ctx": 400000},
        {"ii": 50.5, "cost": 0.82, "gdpvalCost": 8.4, "pout": 1.6, "ctx": 300000},
    ]
    return m


def presence_disputed_model_fixture(carrier_first=True):
    """A presence-disputed record: one variant is the EMPTY map -- that
    generation does not carry the model at all -- and the other variant is the
    carried generation's full map, which is never `{}` by construction.
    `carrier_first` orders the padding so both render directions are reachable
    from one fixture."""
    m = model_fixture()  # ii 51, cost 0.75
    m.update({
        "contextWindowTokens": 400000,
        "price1mInputTokens": 0.5,
        "price1mOutputTokens": 1.5,
    })
    carrier = {"ii": 51, "cost": 0.75, "gdpvalCost": 8.0, "pin": 0.5, "pout": 1.5, "ctx": 400000}
    m["genVariants"] = [carrier, {}] if carrier_first else [{}, carrier]
    return m


class DisputeRenderTests(unittest.TestCase):
    """When the capture carries `genVariants`, the page holds both
    generations -- red "a / b" cells on every table the page renders, `gv` in
    the payload, and the legend + provenance wording that says so. Agreeing
    cells inside a disputed row render exactly today's single value; an
    undisputed capture renders byte-what it does today."""

    def setUp(self):
        self._saved = (build.RAW, build.AGENTS_RAW)
        self._dir = tempfile.TemporaryDirectory(  # pylint: disable=consider-using-with
            prefix=".issue-208-build-", dir=build.ROOT)
        data = pathlib.Path(self._dir.name) / "data"
        data.mkdir()
        (data / "aa-raw-models.json").write_text(
            json.dumps([disputed_model_fixture()]), encoding="utf-8")
        (data / "aa-raw-coding-agents.json").write_text(
            json.dumps([agent_fixture()]), encoding="utf-8")
        (data / "captured-at.txt").write_text("2026-10-06\n", encoding="utf-8")
        build.RAW = data / "aa-raw-models.json"
        build.AGENTS_RAW = data / "aa-raw-coding-agents.json"

    def tearDown(self):
        build.RAW, build.AGENTS_RAW = self._saved
        self._dir.cleanup()

    def test_a_disputed_record_carries_gv_on_its_row(self):
        rows = build.build_rows([disputed_model_fixture()])

        self.assertEqual(rows[0]["gv"], disputed_model_fixture()["genVariants"])

    def test_an_undisputed_record_carries_no_gv(self):
        # The single-generation contract: no genVariants in, no gv out --
        # the payload stays byte-what it is today for every quiet capture.
        rows = build.build_rows([model_fixture()])

        self.assertNotIn("gv", rows[0])

    def test_disputed_static_cells_match_the_js_cell_shape(self):
        # The pinned cell shape the page's JS produces for a disputed cell:
        # className "n dispute", textContent "a / b". The static tbody must
        # be the string equality twin of it -- the browser drift test holds
        # the two renders equal cell-for-cell on the same fixture.
        rows = build.build_rows([disputed_model_fixture()])
        frontier, main = build.render_static_tbodies(rows)

        self.assertEqual(frontier, (
            '<tr><td>Intelligence Index</td><td class="name">'
            'Fixture Model (high)</td><td>Fixture Lab</td>'
            '<td class="n dispute">51.0 / 50.5</td>'
            '<td class="n dispute">$0.750 / $0.820</td>'
            '<td class="n">$0.0147</td>'
            '<td><span class="tag">proprietary</span></td></tr>'
            '<tr><td>GDPval-AA v2.1 (Elo)</td><td class="name">Fixture Model (high)</td>'
            '<td>Fixture Lab</td><td class="n">1047.0</td><td class="n dispute">$8.00 / $8.40</td>'
            '<td class="n">—</td><td><span class="tag">proprietary</span></td></tr>'
        ))
        self.assertEqual(main, (
            '<tr><td class="name">Fixture Model (high) </td><td>Fixture Lab</td>'
            '<td class="n">—</td><td class="n">—</td>'
            '<td class="n dispute">51.0 / 50.5 '
            '<span class="tag f">frontier</span></td>'
            '<td class="n dispute">$0.750 / $0.820</td>'
            '<td class="n">27B <span class="tag f">parameter frontier</span></td>'
            '<td class="n">1047.0 <span class="tag f">frontier</span></td><td class="n dispute">$8.00 / $8.40</td>'
            '<td class="n">$0.5</td>'
            '<td class="n dispute">$1.5 / $1.6</td>'
            '<td class="n">120</td>'
            '<td class="n dispute">400K / 300K</td>'
            '<td>—</td><td>proprietary</td></tr>'
        ))

    def test_an_agreeing_field_in_a_disputed_row_renders_single(self):
        # pin agrees across the variants (absent in variant 2 is a fill, not
        # a conflict), so the pin cell renders the single canonical value --
        # never "$0.5 / $0.5", never red. Asserted against the exact cell,
        # so a pair-with-dashes regression cannot sneak past a count-only
        # oracle.
        rows = build.build_rows([disputed_model_fixture()])
        _, main = build.render_static_tbodies(rows)

        self.assertIn('<td class="n">$0.5</td>', main)
        self.assertNotIn("$0.5 /", main)

    def test_a_presence_row_renders_value_over_em_dash(self):
        # Variant 2 is `{}` -- that generation does not carry the model.
        # Every carried field disputes: each absent side renders the em dash,
        # red, canonical-first.
        rows = build.build_rows([presence_disputed_model_fixture()])
        frontier, main = build.render_static_tbodies(rows)

        self.assertIn('<td class="n dispute">51.0 / —</td>', frontier)
        self.assertIn('<td class="n dispute">$0.750 / —</td>', frontier)
        self.assertIn('<td class="n dispute">$8.00 / —</td>', frontier)
        self.assertIn('51.0 / —', main)
        self.assertIn('$0.750 / —', main)
        self.assertIn('$0.5 / —', main)
        self.assertIn('$1.5 / —', main)
        self.assertIn('400K / —', main)

    def test_a_presence_row_renders_em_dash_over_value(self):
        # Mirror padding: `{}` first, the carrier second. The pair order is
        # the genVariants order, byte-stable either way.
        rows = build.build_rows(
            [presence_disputed_model_fixture(carrier_first=False)])
        frontier, _main = build.render_static_tbodies(rows)

        self.assertIn('<td class="n dispute">— / 51.0</td>', frontier)
        self.assertIn('<td class="n dispute">— / $0.750</td>', frontier)

    def test_a_field_absent_from_every_presence_variant_renders_single(self):
        # The carrier does not publish pin either: the field is absent from
        # every variant AND from the plain record, so the cell renders
        # today's single em dash, never a pair of dashes.
        m = presence_disputed_model_fixture()
        del m["price1mInputTokens"]
        m["genVariants"][0] = {k: v for k, v in m["genVariants"][0].items()
                               if k != "pin"}
        rows = build.build_rows([m])
        _, main = build.render_static_tbodies(rows)

        self.assertIn('<td class="n">—</td>', main)
        self.assertNotIn("$0.5 /", main)
        self.assertNotIn("/ $0.5", main)

    def test_disputed_field_values_on_both_variant_shapes(self):
        # The gate, unit-pinned on real built rows: a missing key in one
        # GENUINE (non-empty) variant is a fill -- None, single value; on a
        # presence row every carried field disputes, each absent side None.
        rows = build.build_rows([disputed_model_fixture()])
        self.assertIsNone(build.disputed_field_values(rows[0], "pin"))
        self.assertEqual(build.disputed_field_values(rows[0], "ii"),
                         [51, 50.5])

        rows = build.build_rows([presence_disputed_model_fixture()])
        self.assertEqual(build.disputed_field_values(rows[0], "ii"),
                         [51, None])
        self.assertEqual(build.disputed_field_values(rows[0], "pin"),
                         [0.5, None])

        rows = build.build_rows(
            [presence_disputed_model_fixture(carrier_first=False)])
        self.assertEqual(build.disputed_field_values(rows[0], "ii"),
                         [None, 51])

    def test_the_speed_field_never_renders_as_a_dispute(self):
        # medianOutputTokensPerSecond sits in fetch_aa.py's NEVER_RED_FIELDS:
        # it is not a variant field, so the tok/s cell renders the single
        # canonical number even in a disputed row, with no dispute class.
        rows = build.build_rows([disputed_model_fixture()])
        _, main = build.render_static_tbodies(rows)

        self.assertIn('<td class="n">120</td>', main)

    def test_pair_order_is_canonical_first(self):
        # The pair's first value is generation one's published value -- the
        # value the plain record carries, the value the sort reads. Variant
        # order in the pair text is the genVariants order, byte-stable.
        rows = build.build_rows([disputed_model_fixture()])
        self.assertEqual(rows[0]["ii"], 51)
        self.assertEqual(rows[0]["cost"], 0.75)
        _, main = build.render_static_tbodies(rows)
        self.assertIn('<td class="n dispute">51.0 / 50.5', main)

    def test_the_parameters_axis_never_disputes(self):
        # Parameters are a detail-fill with one in-run source: the params
        # cell renders fmt_params exactly as today even in a disputed row.
        rows = build.build_rows([disputed_model_fixture()])
        _, main = build.render_static_tbodies(rows)

        self.assertIn(
            '<td class="n">27B <span class="tag f">parameter frontier</span></td>',
            main)

    def test_a_disputed_capture_builds_through_main_with_gv_in_the_payload(self):
        # copy-as-JSON serializes the payload's row objects verbatim, so the
        # gv arrays reaching the payload IS the copy-JSON arrays contract.
        page = _build_in_temp_dir()
        match = re.search(r"const DATA = (.*?);\n", page, re.S)
        assert match is not None
        payload = json.loads(match.group(1))

        self.assertTrue(payload["rows"][0]["gv"])
        self.assertEqual(payload["rows"][0]["gv"][0]["ii"], 51)

    def test_an_undisputed_capture_builds_a_page_without_gv(self):
        # Agreement renders as today: the whole point of the dispute layer
        # is that a quiet capture is byte-what the page has always shipped.
        models = build.read_capture(build.RAW)
        del models[0]["genVariants"]
        (pathlib.Path(self._dir.name) / "data" / "aa-raw-models.json").write_text(
            json.dumps(models), encoding="utf-8")

        page = _build_in_temp_dir()
        match = re.search(r"const DATA = (.*?);\n", page, re.S)
        assert match is not None
        payload = json.loads(match.group(1))

        self.assertNotIn("gv", payload["rows"][0])

    def test_the_empty_axis_guard_still_fires_on_a_disputed_capture(self):
        # The dispute layer must not have softened the guard: a disputed
        # capture whose rows carry no parameters still fails red naming the
        # emptied axis, not a silent empty parameters chart.
        models = build.read_capture(build.RAW)
        del models[0]["parameters"]
        (pathlib.Path(self._dir.name) / "data" / "aa-raw-models.json").write_text(
            json.dumps(models), encoding="utf-8")

        with self.assertRaises(SystemExit) as raised:
            _build_in_temp_dir()

        self.assertIn("parameters", str(raised.exception))

    def test_the_dispute_legend_renders_under_the_methodology_text(self):
        # The canonical-first + canonical-pair-order rule is written down on
        # the page, not silent. The legend names red as two inconsistent AA
        # generations and pins the first value as the canonical one.
        page = _build_in_temp_dir()

        self.assertIn(DISPUTE_LEGEND_MARK, page)
        self.assertIn("first is the carrying generation", page)
        self.assertIn("pair order is canonical", page)

    def test_the_provenance_inputs_note_names_the_merged_dispute_bearing_capture(
            self):
        # The digest's inputs note says what the hashed bytes ARE -- the
        # merged, dispute-bearing models capture.
        page = _build_in_temp_dir()

        self.assertIn(PROVENANCE_DISPUTE_NOTE, page)
        self.assertIn("merged", page)

    def test_agent_rows_never_carry_gv(self):
        # The agents capture has a single in-run source for every rendered
        # field; no agent row may grow a gv key.
        rows = build.build_agent_rows([agent_fixture()], [model_fixture()])

        self.assertNotIn("gv", rows[0])
