"""The variants of a release share its release date and licence (issue #566)."""
import pathlib
import sys

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "scripts"))

import release_facts  # noqa: E402  # pylint: disable=wrong-import-position
from test_fetch_aa_membership import capture_pages, detail_record, leaderboard  # noqa: E402  # pylint: disable=wrong-import-position


def of_release(slug, effort, **fields):
    return dict(leaderboard()[1], id=f"{slug}-{effort}", slug=slug, name=f"{slug} ({effort})", release={"slug": slug}, **fields)


def facts(records):
    return {r["id"]: (r.get("releaseDate"), r.get("licenseName")) for r in records if "release" in r}


@pytest.mark.parametrize("dates,shared", [(("2026-01-01",), "2026-01-01"), (("2026-01-01", "2026-02-02"), None)], ids=["agree", "disagree"])
def test_a_variant_takes_only_the_facts_its_release_agrees_on(tmp_path, monkeypatch, dates, shared):
    detail = [dict(of_release("opus", f"e{n}", releaseDate=date, licenseName="MIT"), parameters=27) for n, date in enumerate(dates)]
    looks = leaderboard() + [of_release("opus", f"e{n}") for n in range(len(dates))] + [of_release("opus", "low"), of_release("other", "low")]
    models = capture_pages(tmp_path, monkeypatch, looks, looks, detail).models
    assert facts(models) == {**{f"opus-e{n}": (date, "MIT") for n, date in enumerate(dates)}, "opus-low": (shared, "MIT"), "other-low": (None, None)}
    assert ["parameters" in r for r in models if r.get("id") == "opus-low"] == [False]
    moved = [dict(r, releaseDate="2026-03-03") for r in detail]  # wins over the date the look-back carries
    assert facts(capture_pages(tmp_path, monkeypatch, looks, looks, moved, models).models)["opus-low"] == ("2026-03-03", "MIT")


def test_plotted_releases_lacking_a_fact_are_read_a_few_an_hour(tmp_path, monkeypatch, capsys):
    looks = leaderboard() + [of_release(f"r{n}", effort) for n in range(5) for effort in ("max", "low")] + [
        of_release("open", "max", isOpenWeights=True),
        dict(of_release("unpriced", "max"), intelligenceIndexCostPerTask=None)]
    detail = [detail_record(), of_release("open", "max", isOpenWeights=True, releaseDate="2026-01-01", licenseName="$undefined")]
    asked: list = []

    def read_page(slug):
        asked.append(slug)
        if slug == "r3":
            sys.exit("HTTP 404")
        return [of_release(slug, "max", releaseDate="2026-05-05", licenseName="MIT")]

    models = None
    for hour in range(6):
        monkeypatch.setattr(release_facts.time, "time", lambda hour=hour: hour * 3600.0)
        models = capture_pages(tmp_path, monkeypatch, looks, looks, detail, models, release_page=read_page).models
        assert hour or len(asked) == release_facts.PAGES_PER_RUN
    assert facts(models or []) == {
        **{f"r{n}-{effort}": (None, None) if n == 3 else ("2026-05-05", "MIT") for n in range(5) for effort in ("max", "low")},
        "open-max": ("2026-01-01", "MIT"), "unpriced-max": (None, None)}
    assert "::warning::the page of release r3 gave no release date or licence: HTTP 404" in capsys.readouterr().out
