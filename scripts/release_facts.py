"""Release facts AA's leaderboard omits, shared by effort variants."""
from __future__ import annotations

import pathlib
import sys
import time
import typing

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

from build import METRIC_ORDER, metric_record, nested_text  # noqa: E402  # pylint: disable=wrong-import-position

FACTS = ("releaseDate", "licenseName")
PAGES_PER_RUN = 2


def _slug(record: dict) -> str | None:
    return nested_text(record, "release", "slug")


def _fact(record: dict, fact: str) -> str | None:
    value = nested_text(record, fact)
    return None if value == "$undefined" else value


def share(models: list[dict], source: list[dict]) -> list[dict]:
    """Fill absent facts that the release's `source` records agree on."""
    named: dict = {}
    for record in source:
        for fact in FACTS:
            if (value := _fact(record, fact)) is not None:
                named.setdefault((_slug(record), fact), set()).add(value)
    out = []
    for model in models:
        slug = _slug(model)
        fills = {fact: min(values) for fact in FACTS if slug is not None and _fact(model, fact) is None
                 and len(values := named.get((slug, fact), ())) == 1}
        out.append({**model, **fills})
    return out


def _lacks(model: dict) -> bool:
    return (any(metric_record(model, axis) for axis in METRIC_ORDER)
            and (_fact(model, "releaseDate") is None
                 or bool(model.get("isOpenWeights")) and _fact(model, "licenseName") is None))


def complete(models: list[dict], read_page: typing.Callable[[str], list[dict]] | None) -> list[dict]:
    """Share, then read pages of releases still lacking a fact. The
    hour picks them, so one AA never dates starves no other."""
    models = share(models, models)
    lacking = sorted({slug for model in models if (slug := _slug(model)) is not None and _lacks(model)})
    if read_page is None or not lacking:
        return models
    start = int(time.time() // 3600) * PAGES_PER_RUN
    for slug in sorted({lacking[(start + n) % len(lacking)] for n in range(PAGES_PER_RUN)}):
        try:
            models = share(models, read_page(slug))
        except SystemExit as exc:
            print(f"::warning::the page of release {slug} gave no release date or licence: {exc}")
    return models
