"""Read GDPval-AA's cost per task from its evaluation page: the encrypted data file its flight
`manifest` names, or else the records the page carries inline."""
from __future__ import annotations

import gzip
import hashlib
import html as html_lib
import importlib
import json
import math
import pathlib
import re
import sys
from typing import Callable, NamedTuple, NoReturn
import zlib

import aa_aes_gcm
import fetch_aa_parse
import fetch_http

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
record_id: Callable[[dict], str | None] = importlib.import_module("build").record_id

GDPVAL_URL = "https://artificialanalysis.ai/evaluations/gdpval-aa"
GDPVAL_VERSION = "2.1"
# AA's GDPval-AA taskCount from its evaluation-config chunk.
GDPVAL_TASK_COUNT = 220
COST_FIELD = "gdpvalCostPerTask"
# Other evaluations' records share this shape, bar the Elo's 95% interval.
INLINE_KEYS = frozenset({"slug", "score", "evalCost", "lower95ci", "upper95ci"})
# A live page read (with the data file a manifest names) that fails to read or authenticate is re-read,
# page and data together, AUTH_ATTEMPTS times IN TOTAL with AUTH_REREAD_SECONDS between attempts
# (issues #406, #463); a cached input is read once.
# Worst case, each fetch bounded at fetch_aa's 65 s window + 25 s = 90 s: 2 * (90 + 90) + 180 = 540 s,
# which fetch_aa's RetryBoundArithmeticTests add to the capture's other worst-case terms.
AUTH_ATTEMPTS = 2
AUTH_REREAD_SECONDS = 180


class Evaluation(NamedTuple):
    """The evaluation records, their eligible costs by id, and the data path or inline page URL."""

    records: list[dict]
    costs: dict[str, float]
    path: str


def _fail(path: str, detail: str) -> NoReturn:
    sys.exit(f"{path}: {detail} -- schema changed")


def _number(value) -> bool:
    return (isinstance(value, (int, float)) and not isinstance(value, bool)
            and math.isfinite(value))


def _fallback_rates(fallbacks: dict, path: str) -> dict:
    rates = {}
    for ident, entry in fallbacks.items():
        if not isinstance(entry, dict) or not isinstance(entry.get("rateByEval", {}), dict):
            _fail(path, "invalid fallback rates")
        by_eval = entry.get("rateByEval", {})
        if "gdpval-aa" not in by_eval:
            continue
        rate = by_eval["gdpval-aa"]
        if (not isinstance(rate, dict) or any(
                not _number(rate.get(key)) or not 0 <= rate[key] <= 1
                for key in ("input", "output", "reasoning"))):
            _fail(path, "invalid GDPval fallback rate")
        rates[ident] = any(rate[key] != 0 for key in ("input", "output", "reasoning"))
    return rates


def _counts(row: dict, path: str) -> dict | None:
    canonical = row.get("canonicalEvalTokenCounts")
    if canonical is None:
        return None
    if not isinstance(canonical, dict):
        _fail(path, "invalid canonical token counts")
    counts = canonical.get("gdpval")
    if counts is None:
        return None
    keys = {"input", "answer", "reasoning", "cacheableInput"}
    if not isinstance(counts, dict) or set(counts) != keys:
        _fail(path, "invalid GDPval token counts")
    for key, value in counts.items():
        if key == "cacheableInput" and value is None:
            continue
        if not isinstance(value, int) or isinstance(value, bool) or value < 0:
            _fail(path, "invalid GDPval token count")
    if counts["cacheableInput"] is not None and counts["cacheableInput"] > counts["input"]:
        _fail(path, "cacheable input exceeds input")
    return counts


def _cost(row: dict, counts: dict) -> float | None:
    input_price = row.get("price1mInputTokens")
    output_price = row.get("price1mOutputTokens")
    hit_rate = row.get("cacheHitRate")
    cacheable = counts["cacheableInput"]
    if input_price is None or output_price is None or (cacheable is not None and hit_rate is None):
        return None
    hit_price = row.get("cacheHitPrice")
    write_price = row.get("cacheWritePrice")
    if cacheable is None:
        noncache, read, write = counts["input"], 0, 0
    else:
        read = cacheable * hit_rate
        noncache, write = 0, counts["input"] - read
    input_cost = (noncache / 1e6 * input_price
                  + read / 1e6 * (input_price if hit_price is None else hit_price)
                  + write / 1e6 * (input_price if write_price is None else write_price))
    output_cost = (counts["reasoning"] / 1e6 * output_price
                   + counts["answer"] / 1e6 * output_price)
    total = (input_cost + output_cost) / GDPVAL_TASK_COUNT
    return total if total > 0 else None


def _unique_id(row, seen: set, path: str, required: bool) -> str | None:
    if not isinstance(row, dict) or not isinstance(row.get("slug"), str) or not row["slug"]:
        _fail(path, "invalid model slug")
    ident = record_id(row)
    if ident is None:
        if required or not isinstance(row.get("id"), (str, type(None))):
            _fail(path, "invalid model id")
        return None
    if ident in seen:
        _fail(path, "duplicate model id")
    seen.add(ident)
    return ident


def costs(data, path: str) -> dict[str, float]:
    """Validate the decrypted shape and return positive own-priced costs by id."""
    if (not isinstance(data, dict) or set(data) != {"models", "priceFallbackByModelId"}
            or not isinstance(data["models"], list)
            or not isinstance(data["priceFallbackByModelId"], dict)):
        _fail(path, "invalid GDPval data")
    rates = _fallback_rates(data["priceFallbackByModelId"], path)
    out = {}
    seen = set()
    for row in data["models"]:
        ident = _unique_id(row, seen, path, required=False)
        counts = _counts(row, path)
        for key in ("gdpval", "cacheHitRate", "price1mInputTokens", "price1mOutputTokens",
                    "cacheHitPrice", "cacheWritePrice"):
            if row.get(key) is not None and not _number(row[key]):
                _fail(path, f"invalid {key}")
        if ident is None or row.get("gdpval") is None or counts is None or rates.get(ident, False):
            continue
        value = _cost(row, counts)
        if value is not None:
            out[ident] = value
    return out


def inline_costs(records: list, path: str) -> dict[str, float]:
    """Validate the inline records and return each positive published cost by id.

    The inline shape carries no fallback map, so no fallback-priced cost is excluded here."""
    out = {}
    seen: set = set()
    for row in records:
        ident = _unique_id(row, seen, path, required=True)
        if row.get("score") is not None and not _number(row["score"]):
            _fail(path, "invalid score")
        cost = row.get("evalCost")
        if cost is None or cost == "$undefined":  # absent, null or AA's RSC undefined marker
            total = None
        elif isinstance(cost, dict) and "total" in cost and (cost["total"] is None or _number(cost["total"])):
            total = cost["total"]
        else:
            _fail(path, "invalid evalCost")
        if _number(row.get("score")) and total is not None and total > 0:
            out[ident] = total / GDPVAL_TASK_COUNT
    return out


def join(records: list[dict], values: dict[str, float]) -> list[dict]:
    """Add each cost to the record of its id: one slug holds AA's effort variants (#512)."""
    result = []
    for source in records:
        record = dict(source)
        record.pop(COST_FIELD, None)
        ident = record_id(record)
        value = None if ident is None else values.get(ident)
        if value is not None:
            record[COST_FIELD] = value
        result.append(record)
    return result


def _location(page: str, flight_payload) -> dict | list:
    """The page's one flight `manifest`, else its distinct INLINE_KEYS objects."""
    title = re.search(r"<title\b[^>]*>(.*?)</title\s*>", page, re.IGNORECASE | re.DOTALL)
    version = rf"GDPval-AA v{re.escape(GDPVAL_VERSION)}(?![.\d])"
    if not title or not re.search(version, html_lib.unescape(title.group(1))):
        sys.exit(f"{GDPVAL_URL}: page title does not name GDPval-AA v{GDPVAL_VERSION}")
    neither = (f"{GDPVAL_URL}: neither a flight manifest nor records carrying {', '.join(sorted(INLINE_KEYS))}"
               " found in the flight payload")
    try:
        payload = flight_payload(page)
    except (SystemExit, ValueError, TypeError) as exc:
        sys.exit(f"{neither} ({exc})")
    manifests = list(re.finditer(r'"manifest"\s*:\s*', payload))
    if manifests:
        try:
            if len(manifests) != 1:
                raise ValueError("expected one manifest")
            manifest, _ = json.JSONDecoder().raw_decode(payload[manifests[0].end():])
            if not isinstance(manifest, dict):
                raise ValueError("invalid manifest")
            path, key = manifest.get("path"), manifest.get("key")
            if (not isinstance(path, str) or not path.startswith("/") or path.startswith("//")
                    or not isinstance(key, str) or len(bytes.fromhex(key)) != 32):
                raise ValueError("invalid manifest path or key")
            return manifest
        except (ValueError, TypeError) as exc:
            sys.exit(f"{GDPVAL_URL}: invalid flight manifest ({exc})")
    records: list = []
    for found in re.finditer(r'"evalCost"\s*:', payload):
        row = fetch_aa_parse.enclosing_object(payload, found.start())
        if isinstance(row, dict) and INLINE_KEYS <= row.keys() and row not in records:
            records.append(row)
    if not records:
        sys.exit(neither)
    return records


def _pair(cached_page, cached_data, fetch_html, flight_payload, user_agent, timeout, sleep, window):
    """One read of the page, and of the data file a manifest names: the data path and its
    decrypted bytes, or the page URL and its inline records."""
    try:
        page = fetch_html(cached_page, GDPVAL_URL)
    except OSError as exc:
        sys.exit(f"{GDPVAL_URL}: page read failed: {exc}")
    location = _location(page, flight_payload)
    if isinstance(location, list):  # inline records: no data file to read
        return GDPVAL_URL, location
    path = location["path"]
    try:
        body = (pathlib.Path(cached_data).read_bytes() if cached_data else
                fetch_http.fetch_bytes("https://artificialanalysis.ai" + path,
                                       {"User-Agent": user_agent}, timeout, sleep=sleep, window=window))
    except OSError as exc:
        sys.exit(f"{path}: data read failed: {exc}")
    key = bytes.fromhex(location["key"])
    nonce = hashlib.sha256(key).digest()[:12]
    try:
        return path, aa_aes_gcm.decrypt(key, nonce, body)
    except ValueError as exc:
        sys.exit(f"{path}: data authentication or decryption failed: {exc}")


def _authenticated(cached_page, cached_data, fetch_html, flight_payload, user_agent, timeout,
                   sleep, window):
    """`_pair`'s result; a live read that fails in any way is re-read, page and data together."""
    read = (cached_page, cached_data, fetch_html, flight_payload, user_agent, timeout, sleep, window)
    attempts = 1 if cached_page or cached_data else AUTH_ATTEMPTS
    for attempt in range(1, attempts):
        try:
            return _pair(*read)
        except SystemExit as exc:
            print(f"GDPval-AA attempt {attempt} of {attempts} failed ({exc}); "
                  f"re-reading the page, with any data file it names, in {AUTH_REREAD_SECONDS}s", file=sys.stderr)
            sleep(AUTH_REREAD_SECONDS)
    return _pair(*read)


def fetch(cached_page, cached_data, fetch_html, flight_payload, user_agent, timeout, sleep, window=None):
    """Read the evaluation records and their costs by id, decrypting a manifest's data file."""
    path, content = _authenticated(cached_page, cached_data, fetch_html, flight_payload,
                                   user_agent, timeout, sleep, window)
    if isinstance(content, list):  # inline records, not compressed bytes
        return Evaluation(content, inline_costs(content, path), path)
    try:
        decoded = gzip.decompress(content)
    except (OSError, EOFError, zlib.error) as exc:
        sys.exit(f"{path}: gzip decompression failed: {exc}")
    try:
        data = json.loads(decoded)
    except (UnicodeDecodeError, ValueError) as exc:
        sys.exit(f"{path}: JSON decoding failed: {exc}")
    values = costs(data, path)
    return Evaluation(data["models"], values, path)
