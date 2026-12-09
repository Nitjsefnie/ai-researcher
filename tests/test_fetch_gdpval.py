"""GDPval cost extraction and schema controls."""
import copy
import importlib
import math
import pathlib
import sys

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "scripts"))

DATA_PATH = "/data/example.txt"


def model(**changes):
    row = {"id": "model-id", "slug": "test-model", "gdpval": -401.79,
           "canonicalEvalTokenCounts": {"gdpval": {"input": 1_000_000, "cacheableInput": 800_000, "answer": 200_000, "reasoning": 100_000}},
           "cacheHitRate": 0.75, "price1mInputTokens": 2, "price1mOutputTokens": 10, "cacheHitPrice": 0.5, "cacheWritePrice": 3}
    row.update(changes)
    return row


def payload(row=None, fallback=None):
    return {"models": [model() if row is None else row], "priceFallbackByModelId": {} if fallback is None else fallback}


def inline_record(**changes):
    """One evaluation-page `initialModels` record in its served shape, ids replaced."""
    row = {"id": "model-id", "slug": "claude-fable-5-2", "name": "Claude Fable 5.2 (Max, Default Fallback)", "shortName": "Claude Fable 5.2 (max)",
           "suffix": "Max, Default Fallback", "release": {"slug": "claude-fable-5-2", "name": "Claude Fable 5.2"}, "releaseDate": "2026-11-09",
           "deprecated": False, "chartDefaultSelected": True, "isReasoning": True, "effort": {"slug": "max", "label": "max", "level": 60},
           "isOpenWeights": False, "sizeClass": "large", "parameters": None, "inputModalityImage": True, "inputModalitySpeech": False,
           "inputModalityVideo": False, "creator": {"id": "creator-id", "slug": "anthropic", "name": "Anthropic", "color": "#cc785c", "logo": "/img/logos/anthropic.svg"}, "intelligenceIndex": 64.7656159586463, "score": 1829.88,
           "tokenCounts": {"inputTokens": 8042416381, "answerTokens": 21895775, "reasoningTokens": 44889371, "outputTokens": 66785146},
           "evalCost": {"total": 5813.843389991311, "input": 3142.4375499913112, "nonCacheInput": 0, "cacheRead": 1577.178086938953, "cacheWrite": 1565.2594630523586, "output": 2671.40584, "reasoning": 1795.5748399999998, "answer": 875.831},
           "evalCacheTokens": {"nonCacheInput": 0, "cacheRead": 7885890434.694764, "cacheWrite": 156525946.30523586}, "evalComputeProxy": None,
           "evalTimePerTask": 2750.911493948694, "lower95ci": 1803.75, "upper95ci": 1856.01, "averageTurnsPerTask": 121.883720930233}
    row.update(changes)
    return row


def get_costs(data):
    return importlib.import_module("fetch_gdpval").costs(data, DATA_PATH)


def test_cacheable_input_prices_the_remainder_at_the_write_price():
    assert get_costs(payload()) == {"model-id": 4.5 / 220}


def test_null_cacheable_input_does_not_need_a_hit_rate():
    row = model(cacheHitRate=None)
    row["canonicalEvalTokenCounts"]["gdpval"]["cacheableInput"] = None
    assert get_costs(payload(row)) == {"model-id": 5 / 220}


@pytest.mark.parametrize("changes,expected", [
    ({"cacheHitPrice": None}, 5.4 / 220), ({"cacheWritePrice": None}, 4.1 / 220), ({"cacheHitPrice": None, "cacheWritePrice": None}, 5 / 220),
])
def test_null_cache_prices_fall_back_to_input_price(changes, expected):
    assert get_costs(payload(model(**changes)))["model-id"] == pytest.approx(expected)


@pytest.mark.parametrize("fraction", ["input", "output", "reasoning"])
def test_any_nonzero_gdpval_fallback_fraction_omits_the_cost(fraction):
    rates: dict[str, float] = {"input": 0, "output": 0, "reasoning": 0}
    rates[fraction] = 0.01
    fallback = {"model-id": {"rateByEval": {"gdpval-aa": rates}}}
    assert get_costs(payload(fallback=fallback)) == {}


def test_all_zero_fallback_keeps_the_cost():
    fallback = {"model-id": {"rateByEval": {"gdpval-aa": {"input": 0, "output": 0, "reasoning": 0}}}}
    assert get_costs(payload(fallback=fallback)) == {"model-id": 4.5 / 220}


def test_absent_gdpval_fallback_ignores_intelligence_index_rate():
    fallback = {"model-id": {"rateByEval": {}, "intelligenceIndexRate": {"input": 1, "output": 1, "reasoning": 1}}}
    assert get_costs(payload(fallback=fallback)) == {"model-id": 4.5 / 220}


@pytest.mark.parametrize("missing", ["input", "output", "reasoning"])
def test_a_fallback_missing_any_fraction_is_a_schema_change(missing):
    rates = {"input": 0, "output": 0, "reasoning": 0}
    rates.pop(missing)
    fallback = {"model-id": {"rateByEval": {"gdpval-aa": rates}}}
    with pytest.raises(SystemExit, match=DATA_PATH):
        get_costs(payload(fallback=fallback))


@pytest.mark.parametrize("changes", [
    {"gdpval": None}, {"canonicalEvalTokenCounts": None}, {"cacheHitRate": None}, {"price1mInputTokens": None},
    {"price1mOutputTokens": None}, {"price1mInputTokens": 0, "price1mOutputTokens": 0, "cacheHitPrice": 0, "cacheWritePrice": 0}, {"id": None}, {"id": ""}, {"id": "$undefined"},
])
def test_missing_inputs_or_nonpositive_cost_are_not_emitted(changes):
    assert get_costs(payload(model(**changes))) == {}


@pytest.mark.parametrize("data", [
    {"models": [], "priceFallbackByModelId": {}, "extra": 1}, {"models": {}, "priceFallbackByModelId": {}},
    {"models": [None], "priceFallbackByModelId": {}}, {"models": [{}], "priceFallbackByModelId": {}},
    payload(model(id=[])), {"models": [model(), model(slug="other")], "priceFallbackByModelId": {}}, {"models": [], "priceFallbackByModelId": []}, payload(model(canonicalEvalTokenCounts={"gdpval": {"input": 1}})),
    payload(model(canonicalEvalTokenCounts={"gdpval": {"input": 1, "cacheableInput": None, "answer": 1, "reasoning": 1, "extra": 2}})),
    payload(model(canonicalEvalTokenCounts={"gdpval": {"input": 1, "cacheableInput": None, "answer": 1, "reasoning": True}})),
    payload(model(canonicalEvalTokenCounts={"gdpval": {"input": 1, "cacheableInput": 2, "answer": 1, "reasoning": 1}})),
    payload(fallback={"model-id": {"rateByEval": {"gdpval-aa": {"input": 0, "output": 0}}}}),
    payload(fallback={"model-id": {"rateByEval": {"gdpval-aa": None}}}),
])
def test_schema_change_refuses_with_the_data_path(data):
    before = copy.deepcopy(data)
    with pytest.raises(SystemExit, match=DATA_PATH):
        get_costs(data)
    assert data == before


@pytest.mark.parametrize("record,expected", [
    (inline_record(), {"model-id": 5813.843389991311 / 220}), (inline_record(score=-401.79), {"model-id": 5813.843389991311 / 220}),
    (inline_record(evalCost="$undefined"), {}), (inline_record(evalCost=None), {}),
    ({k: v for k, v in inline_record().items() if k != "evalCost"}, {}), (inline_record(evalCost={"total": None}), {}),
    (inline_record(evalCost={"total": 0}), {}), (inline_record(evalCost={"total": -1}), {}), (inline_record(score=None), {}),
])
def test_inline_cost_is_the_published_total_per_task_when_scored_and_positive(record, expected):
    assert importlib.import_module("fetch_gdpval").inline_costs([record], DATA_PATH) == expected


@pytest.mark.parametrize("records", [
    [None], [inline_record(slug="")], [{k: v for k, v in inline_record().items() if k != "slug"}], [inline_record(), inline_record(slug="other")],
    [{k: v for k, v in inline_record().items() if k != "id"}], *([inline_record(id=ident)] for ident in (None, "", "$undefined", 7)),
    *([inline_record(evalCost={"total": total})] for total in (True, "5813.8", math.inf, math.nan)),
    *([inline_record(score=score)] for score in (True, "1829.88", math.inf, math.nan)),
    *([inline_record(evalCost=cost)] for cost in (5813.8, [], "unavailable", {"input": 3142.4375499913112})),
])
def test_inline_schema_change_refuses_with_the_path(records):
    with pytest.raises(SystemExit, match=DATA_PATH):
        importlib.import_module("fetch_gdpval").inline_costs(records, DATA_PATH)


def test_a_cost_joins_the_record_of_its_own_id_whatever_the_slugs():
    gdpval = importlib.import_module("fetch_gdpval")
    # Two evaluated effort variants share a slug and its third (Medium) gets neither cost: the id decides, never the slug,
    # and AA's "$undefined" marker is no id, so a record served without one takes no cost keyed by the marker.
    records = [inline_record(), inline_record(id="max-id", evalCost={"total": 2200}), inline_record(id="current-id", slug="other", evalCost={"total": 440})]
    models = [{"slug": "claude-fable-5-2", "id": "medium-id"}, {"slug": "renamed", "id": "current-id"}, {"slug": "other", "id": "other-id"}, {"slug": "unserved", "id": "$undefined"}]
    joined = gdpval.join(models, {**gdpval.inline_costs(records, DATA_PATH), "$undefined": 9.0})
    assert [model.get(gdpval.COST_FIELD) for model in joined] == [None, 2.0, None, None]
