"""Retain AA's detail-only models through every capture path."""

import json
import pathlib
import sys
from contextlib import nullcontext

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "scripts"))

import fetch_aa  # noqa: E402  # pylint: disable=wrong-import-position
import build  # noqa: E402  # pylint: disable=wrong-import-position
from _methodology import CITED, RECORDED, methodology_html  # noqa: E402  # pylint: disable=wrong-import-position,wrong-import-order
from test_build import route_evidence, v5_evaluations  # noqa: E402  # pylint: disable=wrong-import-position,wrong-import-order


@pytest.mark.parametrize("rich_key", ["initialModels", "models"])
def test_initial_models_competes_with_models_by_richness_not_length(rich_key):
    rich = detail_record()
    index = [{"slug": f"m{i}", "name": f"M{i}", "releaseSlug": f"m{i}"} for i in range(5)]
    payload = json.dumps([{rich_key: [rich]}, {"models": index}], separators=(",", ":"))
    assert fetch_aa.richest_models_array(payload) == [rich]


def variant(effort, ii):
    """One effort variant as the leaderboard lists it: its own id and name, the release's shared slug."""
    return dict(leaderboard(ii)[1], id=f"opus-{effort}", name=f"Opus ({effort})", slug="opus")


def test_effort_variants_under_one_release_slug_are_all_kept():
    variants = [dict(variant(effort, ii), release={"slug": "opus"}) for effort, ii in (("medium", 58.9), ("max", 65.2))]
    for record in variants:
        del record["slug"]
    payload = json.dumps({"initialModels": variants + variants[:1]}, separators=(",", ":"))
    kept = fetch_aa.richest_models_array(payload)
    assert [(record["id"], record["slug"]) for record in kept] == [("opus-medium", "opus"), ("opus-max", "opus")]


def test_effort_variants_stay_apart_in_every_dispute_layer(tmp_path, monkeypatch):
    def hour(max_iis, previous, efforts=("low", "medium")):
        first, second = ([leaderboard()[0], *(variant(effort, 40) for effort in efforts), variant("max", ii)] for ii in max_iis)
        captured = capture_pages(tmp_path, monkeypatch, first, second, [detail_record()], previous, state)
        return captured, {r["name"]: [v.get("ii") for v in r.get("genVariants", [])] for r in captured.models if r["slug"] == "opus"}

    state = {"remembered": [], "last": None, "held": None}
    both = {"Opus (low)": [40, 40], "Opus (medium)": [40, 40], "Opus (max)": [65, 66]}
    first, shown = hour((65, 65), None)
    assert shown == {"Opus (low)": [], "Opus (medium)": [], "Opus (max)": []}
    _, shown = hour((65, 66), None)
    assert {name: sorted(iis) for name, iis in shown.items()} == both
    moved, _ = hour((66, 66), first.models)
    held, shown = hour((65, 65), moved.models)
    assert held.revisit_action == "hold entered"
    assert {name: sorted(iis) for name, iis in shown.items()} == both
    state = {"remembered": [], "last": None, "held": None}
    gone, shown = hour((65, 65), first.models, efforts=("medium",))
    assert (gone.cross_run.dropped, gone.cross_run.readded) == (["Opus (low)"], [])
    assert {name: bool(iis) for name, iis in shown.items()} == {"Opus (low)": True, "Opus (medium)": False, "Opus (max)": False}


def test_no_scored_array_names_the_observed_arrays_and_fields():
    index = {"slug": "a", "name": "A", "releaseSlug": "a"}
    payload = json.dumps({"models": [index], "initialModels": []}, separators=(",", ":"))
    with pytest.raises(SystemExit) as caught:
        fetch_aa.richest_models_array(payload)
    message = str(caught.value)
    assert "arrays: initialModels, models" in message
    assert "3 fields (name, releaseSlug, slug)" in message
    for expected in ("expected", "intelligenceIndex", "intelligenceIndexCostPerTask",
                     "contextWindowTokens"):
        assert expected in message
    assert "schema changed" not in message


@pytest.mark.parametrize("payload,names", [
    ('{"other":[]}', "none"), ('{"models":[],"initialModels":[]}', "initialModels, models"),
    ('{"models":[invalid],"initialModels":[{"slug":}]}', "initialModels, models"), ('{"models":[{"slug":"a"}', "models")])
def test_refusal_reports_empty_or_unreadable_candidates(payload, names):
    with pytest.raises(SystemExit) as caught:
        fetch_aa.richest_models_array(payload)
    message = str(caught.value)
    assert f"no full scored model records found in arrays: {names};" in message
    assert "richest record had 0 fields (none); expected scored records" in message
    assert "intelligenceIndexCostPerTask" in message
    assert "contextWindowTokens" in message
    assert "schema changed" not in message


def detail_record(slug="current", ii=51):
    """Small synthetic scored record with the detail route's published shape."""
    return {
        "id": f"{slug}-id", "slug": slug, "name": slug.title(), "shortName": slug.title(),
        "intelligenceIndex": ii,
        "contextWindowTokens": 100000, "parameters": 27,
        "price1mInputTokens": 1, "price1mOutputTokens": 3,
        "isOpenWeights": False, "deprecated": slug == "retired",
        "isReasoning": True, "intelligenceIndexIsEstimated": False,
        "licenseName": "Fixture licence", "releaseDate": "2026-01-01",
        "creator": {"id": "lab", "slug": "lab", "name": "Detail Lab",
                    "logo": None, "color": "gray", "country": "US"},
        "intelligenceIndexCostPerTask": {
            "cost": {"total": 0.75}, "evaluations": v5_evaluations(0.75)},
        "codingIndex": 40, "releaseSlug": slug,
        "medianTimeToFirstTokenSeconds": 0.1,
        "medianEndToEndResponseTimeSeconds": 1,
        "quartile25OutputTokensPerSecond": 90,
        "quartile75OutputTokensPerSecond": 110,
        # The leaderboard's own lab name, so the record agrees on identity too.
        **({"modelCreatorName": "Leaderboard Lab"} if slug == "current" else {}),
    }


def leaderboard(ii=51):
    record = {k: v for k, v in detail_record(ii=ii).items() if k not in ("parameters", "licenseName", "releaseDate", "creator")}
    record.update(intelligenceIndexCostPerTask=0.75, modelCreatorName="Leaderboard Lab", outputSpeed=100)
    return [{"slug": "host", "intelligenceIndexCostPerTask": None}, record]


def with_gdpval(records, elo=900.0, cost=2.0):
    """The records with the GDPval-AA pair a full capture carries for scored
    models: the evaluation route's cost (fetch_gdpval.COST_FIELD) and an Elo."""
    priced = [dict(r, **{fetch_aa.fetch_gdpval.COST_FIELD: cost}) if r.get("intelligenceIndex") is not None else r for r in records]
    return [dict(r, scores={"gdpval-aa-normalized": elo}) if fetch_aa.fetch_gdpval.COST_FIELD in r else r for r in priced]


def page(records, rich_name):
    index = [{"slug": r["slug"], "name": r.get("name", r["slug"]), "releaseSlug": r["slug"]} for r in records]
    payload = json.dumps([{rich_name: records}, {"models": index}], separators=(",", ":"))
    return f"<p>{CITED}</p><script>self.__next_f.push([1,{json.dumps(payload)}])</script>"


def capture_pages(tmp_path, monkeypatch, first, second, detail, prev=None, state=None, release_page=None):
    base = tmp_path / "base.html"
    detail_path = tmp_path / "detail.html"
    methodology = tmp_path / "methodology.html"
    base.write_text(page(first, "initialModels"), encoding="utf-8")
    detail_path.write_text(page(detail, "models"), encoding="utf-8")
    methodology.write_text(methodology_html(), encoding="utf-8")

    def next_look(_seconds):
        base.write_text(page(second, "initialModels"), encoding="utf-8")

    monkeypatch.setattr(fetch_aa, "_sleep", next_look)
    return fetch_aa.capture(str(base), str(detail_path), str(methodology), prev, state, release_page=release_page)


@pytest.mark.parametrize("first_ii,second_ii,detail_ii,generations,filled", [
    (51, 51, 51, 1, [51]), (51, 51, 53, 2, [51]),
    (51, 52, 51, 2, [51]), (51, 52, 52, 2, [52]), (51, 52, 53, 3, [])])
def test_detail_only_additions_preserve_existing_records_and_in_run_decision(
        tmp_path, monkeypatch, first_ii, second_ii, detail_ii, generations, filled):
    """Invariance to adding detail-only records, not an old-merge reference."""
    first, second = leaderboard(first_ii), leaderboard(second_ii)
    shared_detail = [detail_record(ii=detail_ii)]
    baseline = capture_pages(tmp_path, monkeypatch, first, second, shared_detail)
    retired = detail_record("retired")
    older = detail_record("older")
    captured = capture_pages(tmp_path, monkeypatch, first, second, shared_detail + [retired, older])
    assert {r["slug"] for r in captured.models} == {"host", "current", "retired", "older"}
    existing = [r for r in captured.models if r["slug"] in {"host", "current"}]
    assert json.dumps(existing) == json.dumps(baseline.models)
    assert captured.generations == generations
    current = next(r for r in existing if r["slug"] == "current")
    assert current.get("parameters") == (27 if filled else None)
    if first_ii == second_ii:
        assert "genVariants" not in current
        assert current["intelligenceIndexCostPerTask"]["cost"]["total"] == 0.75
    else:
        assert sorted(v["ii"] for v in current["genVariants"]) == [51, 52]
        # The breakdown widens only the generation the detail route matched.
        assert isinstance(current["intelligenceIndexCostPerTask"], dict) == (current["intelligenceIndex"] in filled)
    assert captured.disputed == baseline.disputed
    assert captured.generations == baseline.generations
    reversed_capture = capture_pages(tmp_path, monkeypatch, second, first, [older, retired] + shared_detail)
    assert json.dumps(captured.models) == json.dumps(reversed_capture.models)


@pytest.mark.parametrize("step", [1, -1], ids=["first-look-only", "second-look-only"])
def test_detail_only_presence_does_not_dispute_but_leaderboard_flip_does(tmp_path, monkeypatch, step):
    first = leaderboard() + [{"slug": "new", "id": "new-id", "intelligenceIndex": 30}]
    second = leaderboard()
    detail = [detail_record(), detail_record("retired"), detail_record("new", 30), dict(detail_record("renamed"), id="new-id")]
    first, second = [first, second][::step]
    captured = capture_pages(tmp_path, monkeypatch, first, second, detail)
    by_slug = {r["slug"]: r for r in captured.models}
    assert "retired" in by_slug
    assert "genVariants" not in by_slug["retired"]
    assert sum(bool(v) for v in by_slug["new"]["genVariants"]) == 1
    assert captured.disputed and "renamed" not in by_slug  # one look's id is enough (#524)


def with_b(look, ii=60):
    """`look` plus a second scored model, "b", shaped like its "current"."""
    return look + [dict(look[1], id="b-id", slug="b", name="B", shortName="B", releaseSlug="b", intelligenceIndex=ii)]


@pytest.mark.parametrize("detail,generations,parameters", [
    ([dict(detail_record(ii=64), id="current-max-id"), detail_record("b", ii=60)], 1, {"host": None, "current": None, "b": 27}),
    ([dict(detail_record("renamed", ii=53), id="current-id"), dict(detail_record("b", ii=60), modelCreatorName="Leaderboard Lab")], 2,
     {"host": None, "current": 27, "b": 27}),
], ids=["another-variant-under-the-slug-beside-the-own-id", "the-shared-id-disagrees-under-a-renamed-slug"])
def test_quiet_detail_match_keys_on_record_ids_and_dispute_capable_fields(tmp_path, monkeypatch, detail, generations, parameters):
    """Row one (#517): the "b" detail record omits the leaderboard-only modelCreatorName; the
    other variant under "current" neither fills it nor joins (#520). Row two: the shared slug
    "b" alone agrees, on every field; the renamed slug only fills by its id (#524)."""
    captured = capture_pages(tmp_path, monkeypatch, with_b(leaderboard()), with_b(leaderboard()), detail)
    assert (captured.generations, captured.detail_withheld) == (generations, False)
    assert {r["slug"]: r.get("parameters") for r in captured.models} == parameters


@pytest.mark.parametrize("first,second,detail,expected", [
    (with_b(leaderboard(51)), with_b(leaderboard(52), 61), [dict(detail_record(ii=52), id="current-max-id"), detail_record("b", ii=60)], [27, None]),
    (leaderboard(), with_b(leaderboard()), [detail_record(), detail_record("b", ii=61)], [None, None]),
], ids=["shared-slug-carries-another-variant", "each-look-judged-on-its-own-ids"])
def test_disputed_detail_read_joins_the_look_whose_record_ids_it_matches(tmp_path, monkeypatch, first, second, detail, expected):
    corpora = []

    def remember(models, _previous, inputs, _state):
        corpora.extend(inputs)
        return models, inputs, False, None

    monkeypatch.setattr(fetch_aa, "revisit_merge", remember)
    captured = capture_pages(tmp_path, monkeypatch, first, second, detail, state={})
    assert (captured.generations, captured.detail_withheld) == (2, False)
    assert [next((r for r in corpus if r["slug"] == "b"), {}).get("parameters") for corpus in corpora] == expected


@pytest.mark.parametrize("second_ii,expected", [(51, (2, False)), (52, (3, True))], ids=["quiet", "disputed"])
@pytest.mark.parametrize("look_id,detail_id", [("", ""), ("$undefined", "$undefined"), ("", "$undefined")])
def test_detail_read_sharing_no_record_id_matches_no_look(tmp_path, monkeypatch, second_ii, expected, look_id, detail_id):
    """AA's "" and "$undefined" markers are no id, on either side."""
    looks = [[dict(r, id=look_id) if "id" in r else r for r in leaderboard(ii)] for ii in (51, second_ii)]
    captured = capture_pages(tmp_path, monkeypatch, looks[0], looks[1], [dict(detail_record(), id=detail_id)])
    assert (captured.generations, captured.detail_withheld) == expected


def test_detail_route_sharing_no_dispute_capable_field_refuses(tmp_path, monkeypatch):
    renamed = {f"renamed{k}" if k in fetch_aa.DISPUTE_CAPABLE else k: v for k, v in detail_record().items()}
    with pytest.raises(SystemExit, match="/models/host: no dispute-capable comparison fields"):
        capture_pages(tmp_path, monkeypatch, leaderboard(), leaderboard(), [renamed])


def test_cross_run_presence_sees_union_as_served_evidence(tmp_path, monkeypatch):
    retired = detail_record("retired")
    previous = build.merge_captures(leaderboard(), [detail_record()]) + [retired]
    previous.append({"slug": "gone", "intelligenceIndex": 30})
    detail = [detail_record(), retired, detail_record("new", 30)]
    captured = capture_pages(tmp_path, monkeypatch, leaderboard(), leaderboard(), detail, previous)
    assert captured.cross_run.dropped == ["gone"]
    assert captured.cross_run.readded == ["New"]
    retired_now = next(r for r in captured.models if r["slug"] == "retired")
    assert "crossRunMerged" not in retired_now
    assert "genVariants" not in retired_now
    current_now = next(r for r in captured.models if r["slug"] == "current")
    assert json.dumps(current_now) == json.dumps(previous[1])


@pytest.mark.parametrize("left,verdict", [(22, pytest.raises(SystemExit, match="holds 22 models, the previous one 30")), (23, nullcontext())])
def test_a_second_short_read_that_loses_over_a_quarter_of_the_models_refuses(tmp_path, monkeypatch, left, verdict):
    """The first short read holds the lost models as disputed, so the second is the one that would drop them."""
    full = leaderboard() + [dict(leaderboard()[1], id=f"id-{n}", slug=f"m{n}", name=f"M{n}") for n in range(28)]
    held = capture_pages(tmp_path, monkeypatch, short := full[:left], short, [detail_record()], full).models
    assert len(held) == len(full)
    with verdict:
        assert len(capture_pages(tmp_path, monkeypatch, short, short, [detail_record()], held).models) == left


def test_cross_run_generation_revisit_keeps_union_through_hold_and_exit(tmp_path, monkeypatch):
    state = {"remembered": [], "last": None, "held": None}
    previous = None
    captures = []
    for ii in (51, 52, 51, 52, 53):
        captured = capture_pages(
            tmp_path, monkeypatch, leaderboard(ii), leaderboard(ii),
            [detail_record(ii=ii), detail_record("retired")], previous, state)
        assert {r["slug"] for r in captured.models} == {"host", "current", "retired"}
        captures.append(captured)
        previous = captured.models
    assert captures[2].revisit_action == "hold entered"
    assert captures[3].revisit_action == "held"
    assert build.build_rows(captures[2].models) == build.build_rows(captures[3].models)
    retired = next(r for r in captures[2].models if r["slug"] == "retired")
    assert all(v["ii"] == 51 for v in retired["genVariants"])
    assert captures[4].revisit_action == "hold ended"
    assert all("genVariants" not in r for r in captures[4].models)


def test_in_run_dispute_of_held_members_retains_detail_only_models(tmp_path, monkeypatch):
    state = {"remembered": [], "last": None, "held": None}
    previous = None
    for ii in (51, 52, 51):
        previous = capture_pages(
            tmp_path, monkeypatch, leaderboard(ii), leaderboard(ii),
            [detail_record(ii=ii), detail_record("retired")], previous, state).models
    before = json.dumps(state)
    captured = capture_pages(tmp_path, monkeypatch, leaderboard(51), leaderboard(52), [detail_record(), detail_record("retired")], previous, state)
    assert captured.revisit_action == "held"
    assert json.dumps(state) == before
    assert build.build_rows(captured.models) == build.build_rows(previous)
    assert "retired" in {r["slug"] for r in captured.models}


@pytest.mark.parametrize("creator,expected", [
    ({"name": "Detail Lab"}, "Detail Lab"),
    (..., None), (None, None), ("Lab", None), ([{"name": "Lab"}], None),
    ({"name": 42}, None), ({}, None), ({"name": None}, None)])
def test_detail_only_lab_uses_only_a_string_creator_name(tmp_path, monkeypatch, creator, expected):
    retired = detail_record("retired")
    if creator is ...:
        retired.pop("creator")
    else:
        retired["creator"] = creator
    captured = capture_pages(tmp_path, monkeypatch, leaderboard(), leaderboard(), [detail_record(), retired])
    model = next(r for r in captured.models if r["slug"] == "retired")
    assert model.get("modelCreatorName") == expected
    assert ("modelCreatorName" in model) == (expected is not None)
    assert "outputSpeed" not in model


def test_detail_only_explicit_lab_wins_over_creator_name(tmp_path, monkeypatch):
    retired = detail_record("retired")
    retired["modelCreatorName"] = "Explicit Lab"
    captured = capture_pages(tmp_path, monkeypatch, leaderboard(), leaderboard(), [detail_record(), retired])
    model = next(r for r in captured.models if r["slug"] == "retired")
    assert model["modelCreatorName"] == "Explicit Lab"
    assert model["creator"]["name"] == "Detail Lab"


def test_build_renders_detail_only_retirement_lab_speed_and_mismatch(tmp_path, monkeypatch, capsys):
    retired = detail_record("retired", ii=60)
    captured = capture_pages(tmp_path, monkeypatch, leaderboard(), leaderboard(), [detail_record(), retired])
    raw, agents, output = (tmp_path / name for name in ("models.json", "agents.json", "page.html"))
    raw.write_text(json.dumps(with_gdpval(captured.models)), encoding="utf-8")
    agents.write_text(json.dumps([{
        "id": "agent", "displayLabel": "Agent", "agentName": "Agent",
        "indexScore": 0.5,
        "mean": {"costUsd": 1, "agentWallTimeSec": 10}}]), encoding="utf-8")
    (tmp_path / "captured-at.txt").write_text("2026-10-17\n", encoding="utf-8")
    for name, path in (("ROOT", tmp_path), ("RAW", raw),
                       ("AGENTS_RAW", agents), ("OUT", output)):
        monkeypatch.setattr(build, name, path)
    build.main(generation_state=None)
    stdout = capsys.readouterr().out
    assert "MISMATCH -- still undominated: Retired" in stdout
    html = output.read_text(encoding="utf-8")
    rows = build.build_rows(with_gdpval(captured.models))
    row = next(r for r in rows if r["name"] == "Retired")
    assert row["creator"] == "Detail Lab"
    assert row["tps"] is None
    assert row["dep"] is True
    _, table = build.render_static_tbodies([row])
    assert '<span class="tag">vendor-retired</span>' in table
    assert '<td>Detail Lab</td>' in table
    assert '<td class="n">$3</td><td class="n">—</td><td class="n">100K</td>' in table
    assert table in html

    # Detail-only membership does not relax the existing empty-axis refusal.
    for record in captured.models:
        record.pop("parameters", None)
    raw.write_text(json.dumps(with_gdpval(captured.models)), encoding="utf-8")
    with pytest.raises(SystemExit, match="no rows carry a score/cost pair for: parameters"):
        build.main(generation_state=None)


# Each route against each axis it feeds (issue #441): look scores, detail and evaluation
# scores, evaluation cost, the detail parameter key, extras, outcome, recorded evidence.
ROUTE_ROWS = [
    # Disputed looks: a withheld evaluation empties agentic and holds; a withheld detail
    # read empties parameters, which refuses, since no route's withholding explains them.
    ((51, 52), 53, 51, 2.0, "parameters", "no-extra", "window", (3, "yes", "no")),
    ((51, 52), 53, 51, 2.0, "parameters", "neither", "window", (3, "yes", "no")),
    ((51, 52), 53, 51, 2.0, "parameters", "parameters", "publish", (3, "yes", "no")),
    ((51, 52), 53, 50, 2.0, "parameters", "no-extra", "window", (4, "yes", "yes")),
    ((51, 52), 53, 50, 2.0, "parameters", "parameters", "hold", (4, "yes", "yes")),
    ((51, 52), 51, 50, 2.0, "parameters", "no-extra", "hold", (3, "no", "yes")),
    ((51, 52), 51, 51, 2.0, "parameters", "no-extra", "publish", (2, "no", "no")),
    # A route that joined yet left its axis empty refuses; quiet looks join both.
    ((51, 52), 51, 51, None, "parameters", "no-extra", "window", (2, "no", "no")),
    ((51, 52), 51, 51, 2.0, "totalParameters", "no-extra", "window", (2, "no", "no")),
    ((51, 51), 53, 51, 2.0, "totalParameters", "no-extra", "window", (2, "no", "no")),
    ((51, 51), 51, 51, 2.0, "totalParameters", "no-extra", "shape", (1, "no", "no")),
    ((51, 51), 51, 51, None, "parameters", "no-extra", "shape", (1, "no", "no")),
    ((51, 51), 51, 51, None, "totalParameters", "no-extra", "shape", (1, "no", "no")),
]


@pytest.mark.parametrize("row", ROUTE_ROWS, ids=[f"{i}-{r[6]}-evidence-{r[7][0]}{r[7][1]}{r[7][2]}" for i, r in enumerate(ROUTE_ROWS)])
def test_each_route_window_holds_or_refuses_by_its_recorded_evidence(tmp_path, monkeypatch, capsys, row):
    """Real capture CLI through build: the evidence fetch_aa records decides.

    An agentic axis emptied by a withheld evaluation holds; every other empty
    axis refuses, a joined route (a quiet run joins both) among them."""
    scores, detail_ii, eval_ii, eval_cost, params, rescued, outcome, evidence = row
    data = tmp_path / "data"
    data.mkdir()
    base, detail, methodology, agents = (tmp_path / name for name in ("base.html", "detail.html", "method.html", "agents.html"))
    retired = detail_record("retired")
    if rescued != "parameters":
        retired.pop("parameters")
        retired.pop("intelligenceIndex")
    detail_rows = [detail_record(ii=detail_ii)]
    detail_rows[0][params] = detail_rows[0].pop("parameters")
    if rescued != "no-extra":
        detail_rows.append(retired)
    looks = [leaderboard(ii) for ii in scores]
    for record in [look[1] for look in looks] + detail_rows[:1]:
        record["scores"] = {"gdpval-aa-normalized": 900.0}
    base.write_text(page(looks[0], "initialModels"), encoding="utf-8")
    detail.write_text(page(detail_rows, "models"), encoding="utf-8")
    methodology.write_text(methodology_html(), encoding="utf-8")
    agents_payload = json.dumps({"rows": [
        {"id": str(i), "displayLabel": f"Agent {i}",
         "indexScore": 0.5, "mean": {"costUsd": 1}} for i in range(5)]})
    agents.write_text(f"<script>self.__next_f.push([1,{json.dumps(agents_payload)}])</script>", encoding="utf-8")
    output = tmp_path / "page.html"
    raw, raw_agents = data / "aa-raw-models.json", data / "aa-raw-coding-agents.json"
    for module, paths in ((fetch_aa, {"ROOT": tmp_path, "OUT": raw,
                                      "AGENTS_OUT": raw_agents, "STAMP": data / "captured-at.txt"}),
                          (build, {"ROOT": tmp_path, "RAW": raw,
                                   "AGENTS_RAW": raw_agents, "OUT": output})):
        for key, value in paths.items():
            monkeypatch.setattr(module, key, value)
    monkeypatch.setattr(sys, "argv", ["fetch_aa.py", "--html", str(base),
                                      "--detail-html", str(detail), "--agents-html", str(agents),
                                      "--methodology-html", str(methodology)])
    monkeypatch.setattr(fetch_aa, "_sleep", lambda _seconds: base.write_text(page(looks[1], "initialModels"), encoding="utf-8"))
    monkeypatch.setattr(fetch_aa.fetch_gdpval, "fetch", lambda *_args: fetch_aa.fetch_gdpval.Evaluation(
        [{"id": "current-id", "intelligenceIndex": eval_ii}], {} if eval_cost is None else {"current-id": eval_cost},
        "/data/gdpval.txt"))
    # The previous hour's evidence: a window hour's unchanged composition is confirmed by it.
    (data / build.ROUTE_EVIDENCE_NAME).write_text(route_evidence(7) + RECORDED, encoding="utf-8")
    fetch_aa.main()
    assert f"{evidence[0]} generation(s) observed in-run" in capsys.readouterr().out
    assert (data / build.ROUTE_EVIDENCE_NAME).read_text(encoding="utf-8") == (
        f"in-run generations: {evidence[0]}\ndetail fills withheld: {evidence[1]}\n"
        f"evaluation costs withheld: {evidence[2]}\n{RECORDED}")
    if outcome == "publish":
        build.main(generation_state=None)
        assert output.exists()
        return
    with pytest.raises(build.WindowHold if outcome == "hold" else SystemExit) as raised:
        build.main(generation_state=None)
    assert not output.exists()
    message = str(raised.value)
    assert ("changed shape" in message) == (outcome == "shape")
    assert ("holding the page" in message) == (outcome == "hold")
    assert (f"{evidence[0]} generation(s) observed in-run" in message) == (outcome != "shape")
