"""Tests for usage-limit snapshots (M4): API fetch + manual hints.

Network is fully mocked: every test monkeypatches ``limits._open`` (the
module-level injectable ``urllib.request.urlopen``); no test touches the
network. Keys are obviously fake, and every error-path test asserts the fake
key never leaks into the message.
"""

from __future__ import annotations

import dataclasses
import json
import urllib.error
from datetime import datetime

import pytest

from mar import limits
from mar.limits import (
    LimitError,
    LimitItem,
    LimitSnapshot,
    fetch,
    manual_hint,
    supported,
)
from mar.providers import CATALOG

KEY = "mar-fake-key-LEAK-7f3a9"  # distinctive; must never appear in any message
CREDITS_URL = "https://openrouter.ai/api/v1/credits"


class FakeResponse:
    """Minimal urlopen stand-in: context manager returning canned bytes."""

    def __init__(self, body: bytes, status: int = 200):
        self.status = status
        self._body = body

    def read(self) -> bytes:
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        return False


def ok_open(request, timeout):
    """Fake urlopen returning a well-formed openrouter credits payload."""
    return FakeResponse(json.dumps({"data": {"total_credits": 50.0, "total_usage": 12.5}}).encode())


def raises_open(exc: Exception):
    def fake(request, timeout):
        raise exc

    return fake


# ---------------------------------------------------------------- supported()


def test_supported_lists_api_kind_ids_in_catalog_order():
    from mar.providers import CATALOG

    assert supported() == [
        "cline",
        "opencode",
        "openrouter",
        "gemini",
        "commandcode",
        "localai-deepseek",
        "localai-qwen",
        "localai-strata",
    ]
    assert supported() == [p.id for p in CATALOG if p.limits_kind == "api"]

STRATA_URL = "http://strata.nj02.gurov.us/v1"
STRATA_MODEL = "qwen35-9b-coder"
QWEN_URL = "http://qwen.nj02.gurov.us/v1"
QWEN_MODEL = "qwen3.8-flash-next-abliterated-iq3_s"


def _local_model(model_id: str, ctx: int = 1048576) -> dict:
    return {
        "id": model_id,
        "object": "model",
        "status": {"value": "loaded"},
        "meta": {"n_ctx": ctx},
        "architecture": {
            "input_modalities": ["text"],
            "output_modalities": ["text"],
        },
    }


# -------------------------------------------------- localai (LAN engines)


def test_fetch_localai_probes_the_catalog_endpoint_without_a_key(monkeypatch):
    captured = {}

    def fake_open(request, timeout):
        captured["url"] = request.full_url
        captured["auth"] = request.get_header("Authorization")
        captured["timeout"] = timeout
        return FakeResponse(json.dumps({"data": [_local_model(QWEN_MODEL)]}).encode())

    monkeypatch.setattr(limits, "_open", fake_open)
    snapshot = fetch("localai-deepseek", "", timeout=4.0)

    assert captured["url"] == "http://deepseek.nj02.gurov.us/v1/models"
    assert captured["auth"] is None
    assert captured["timeout"] == 4.0
    assert snapshot.provider == "localai-deepseek"
    assert snapshot.source == "api"
    assert snapshot.items == ()
    assert snapshot.note == f"up: 1 model \u00b7 {QWEN_MODEL} \u00b7 1048576 ctx \u00b7 text"


def test_fetch_localai_counts_every_served_model(monkeypatch):
    payload = {
        "data": [_local_model(STRATA_MODEL), _local_model("second-model", ctx=8192)]
    }
    monkeypatch.setattr(limits, "_open", _payload(payload))
    assert fetch("localai-strata", "").note.startswith("up: 2 models \u00b7 ")


def test_fetch_qwen_probes_its_own_endpoint(monkeypatch):
    captured = {}

    def fake_open(request, timeout):
        captured["url"] = request.full_url
        return FakeResponse(
            json.dumps({"data": [_local_model(QWEN_MODEL, ctx=1048576)]}).encode()
        )

    monkeypatch.setattr(limits, "_open", fake_open)
    snapshot = fetch("localai-qwen", "")

    assert captured["url"] == f"{QWEN_URL}/models"
    assert snapshot.provider == "localai-qwen"
    assert snapshot.source == "api"
    assert snapshot.note == f"up: 1 model \u00b7 {QWEN_MODEL} \u00b7 1048576 ctx \u00b7 text"


LOCALAI_ERROR_CASES = [
    pytest.param({"object": "list"}, "missing the 'data' list", id="missing-data"),
    pytest.param({"data": []}, "no loaded model", id="empty-data"),
    pytest.param({"data": [{"object": "model"}]}, "no loaded model", id="entry-without-id"),
]


@pytest.mark.parametrize(("payload", "expected"), LOCALAI_ERROR_CASES)
def test_fetch_localai_error_paths(monkeypatch, payload, expected):
    monkeypatch.setattr(limits, "_open", _payload(payload))
    with pytest.raises(LimitError) as excinfo:
        fetch("localai-strata", "")
    assert expected in str(excinfo.value)


def test_fetch_localai_http_error_names_the_endpoint(monkeypatch):
    monkeypatch.setattr(
        limits, "_open", raises_open(urllib.error.URLError("connection refused"))
    )
    with pytest.raises(LimitError) as excinfo:
        fetch("localai-strata", "")
    assert "localai-strata models API" in str(excinfo.value)
    assert "connection refused" in str(excinfo.value)

# ---------------------------------------------------------------- gemini fetcher()


def test_fetch_gemini_reports_key_liveness(monkeypatch):
    captured = {}
    payload = json.dumps(
        {
            "models": [
                {"name": "models/gemini-3-flash"},
                {"name": "models/gemini-flash-lite-latest"},
                {"name": "models/text-embedding-005"},
            ]
        }
    ).encode()

    def fake_open(request, timeout=10.0):
        captured["url"] = request.full_url
        captured["header"] = request.headers
        return _body(payload)(request, timeout)

    monkeypatch.setattr("mar.limits._open", fake_open)
    snap = fetch("gemini", "gemini-key-1234567890")
    assert captured["url"].startswith("https://generativelanguage.googleapis.com/v1beta/models")
    headers = {k.lower(): v for k, v in captured["header"].items()}
    assert headers["x-goog-api-key"] == "gemini-key-1234567890"
    assert snap.source == "api"
    assert snap.items == ()
    assert snap.note == "key alive: 3 models visible (2 gemini)"
    assert "gemini-key-1234567890" not in snap.note


def test_fetch_gemini_missing_models_list(monkeypatch):
    monkeypatch.setattr("mar.limits._open", _payload({"models": None}))
    with pytest.raises(LimitError) as excinfo:
        fetch("gemini", "gemini-key-1234567890")
    assert "missing the 'models' list" in str(excinfo.value)


def test_fetch_gemini_http_error_names_gemini(monkeypatch):
    monkeypatch.setattr(
        "mar.limits._open",
        raises_open(urllib.error.HTTPError("https://x", 400, "Bad Request", None, None)),
    )
    with pytest.raises(LimitError) as excinfo:
        fetch("gemini", "gemini-key-1234567890")
    assert "gemini models API returned HTTP 400" in str(excinfo.value)
    assert "gemini-key-1234567890" not in str(excinfo.value)


# ------------------------------------------------------------- manual_hint()


@pytest.mark.parametrize(
    "provider",
    [p for p in CATALOG if p.limits_url],
    ids=lambda p: p.id,
)
def test_manual_hint_is_two_lines_with_url_then_instruction(provider):
    hint = manual_hint(provider.id)
    lines = hint.splitlines()
    assert len(lines) == 2
    assert lines[0] == provider.limits_url
    assert "open this page and check usage manually" in lines[1].lower()


def test_manual_hint_for_self_hosted_entry_points_at_its_endpoint():
    hint = manual_hint("localai-strata")
    lines = hint.splitlines()
    assert len(lines) == 2
    assert lines[0] == STRATA_URL
    assert "mar limits localai-strata" in lines[1]


def test_manual_hint_openrouter_carries_catalog_page_url():
    assert "https://openrouter.ai/credits" in manual_hint("openrouter")


def test_manual_hint_unknown_id_raises_limit_error_listing_valid_ids():
    with pytest.raises(LimitError) as excinfo:
        manual_hint("nope")
    message = str(excinfo.value)
    assert "nope" in message
    assert "zai" in message  # one of the listed valid ids
    assert KEY not in message


# ------------------------------------------------------------------- fetch()


def test_fetch_openrouter_success_parses_credits(monkeypatch):
    captured = {}

    def fake_open(request, timeout):
        captured["url"] = request.full_url
        captured["method"] = request.get_method()
        captured["auth"] = request.get_header("Authorization")
        captured["timeout"] = timeout
        return FakeResponse(
            json.dumps({"data": {"total_credits": 50.0, "total_usage": 12.5}}).encode()
        )

    monkeypatch.setattr(limits, "_open", fake_open)
    snapshot = fetch("openrouter", KEY, timeout=3.5)

    assert isinstance(snapshot, LimitSnapshot)
    assert snapshot.provider == "openrouter"
    assert snapshot.source == "api"
    assert snapshot.note == ""
    assert snapshot.items == (
        LimitItem(name="Balance", used=None, limit=37.5, unit="USD", window="all-time"),
    )
    assert captured["url"] == CREDITS_URL
    assert captured["method"] == "GET"
    assert captured["auth"] == f"Bearer {KEY}"
    assert captured["timeout"] == 3.5


def test_fetch_forwards_default_timeout_of_10(monkeypatch):
    captured = {}

    def fake_open(request, timeout):
        captured["timeout"] = timeout
        return FakeResponse(json.dumps({"data": {"total_credits": 1, "total_usage": 0}}).encode())

    monkeypatch.setattr(limits, "_open", fake_open)
    fetch("openrouter", KEY)
    assert captured["timeout"] == 10.0


def test_fetch_fetched_at_is_iso8601_utc(monkeypatch):
    monkeypatch.setattr(limits, "_open", ok_open)
    snapshot = fetch("openrouter", KEY)
    parsed = datetime.fromisoformat(snapshot.fetched_at)  # raises if not ISO 8601
    assert parsed.tzinfo is not None
    assert parsed.utcoffset().total_seconds() == 0


# Error paths: table-driven; every message must hide the key.


def _body(body: bytes, status: int = 200):
    def fake(request, timeout):
        return FakeResponse(body, status)

    return fake


def _payload(payload):
    return _body(json.dumps(payload).encode())


ERROR_CASES = [
    (
        "http_401",
        raises_open(urllib.error.HTTPError(CREDITS_URL, 401, "Unauthorized", None, None)),
        "401",
    ),
    (
        "http_403",
        raises_open(urllib.error.HTTPError(CREDITS_URL, 403, "Forbidden", None, None)),
        "403",
    ),
    ("non_200_status", _body(b"{}", 500), "500"),
    (
        "url_error",
        raises_open(urllib.error.URLError("name or service not known")),
        "name or service not known",
    ),
    ("timeout", raises_open(TimeoutError("timed out")), "timed out"),
    ("malformed_json", _body(b"<html>not json</html>"), "malformed"),
    ("top_level_not_object", _body(b"[1, 2]"), "JSON"),
    ("missing_data_key", _payload({"total_credits": 50.0, "total_usage": 12.5}), "data"),
    ("data_not_object", _payload({"data": [1, 2]}), "data"),
    (
        "non_numeric_usage",
        _payload({"data": {"total_credits": 50.0, "total_usage": "lots"}}),
        "total_usage",
    ),
    (
        "bool_is_not_numeric",
        _payload({"data": {"total_credits": True, "total_usage": 12.5}}),
        "total_credits",
    ),
    ("missing_usage_field", _payload({"data": {"total_credits": 50.0}}), "total_usage"),
]


@pytest.mark.parametrize(
    ("case_name", "fake", "expected_fragment"),
    ERROR_CASES,
    ids=[c[0] for c in ERROR_CASES],
)
def test_fetch_error_paths_raise_limit_error_without_leaking_key(
    monkeypatch, case_name, fake, expected_fragment
):
    monkeypatch.setattr(limits, "_open", fake)
    with pytest.raises(LimitError) as excinfo:
        fetch("openrouter", KEY)
    message = str(excinfo.value)
    assert expected_fragment in message
    assert KEY not in message


@pytest.mark.parametrize("provider_id", ["zai", "cursor-grok"])
def test_fetch_manual_kind_provider_points_to_manual_hint(monkeypatch, provider_id):
    def fail_if_called(request, timeout):
        raise AssertionError("network must not be touched for manual-kind providers")

    monkeypatch.setattr(limits, "_open", fail_if_called)
    with pytest.raises(LimitError) as excinfo:
        fetch(provider_id, KEY)
    message = str(excinfo.value)
    assert "manual_hint" in message
    assert provider_id in message
    assert KEY not in message


def test_fetch_unknown_provider_raises_limit_error_listing_valid_ids():
    with pytest.raises(LimitError) as excinfo:
        fetch("nope", KEY)
    message = str(excinfo.value)
    assert "nope" in message
    assert "zai" in message
    assert KEY not in message


# ------------------------------------------------- dataclass shape contracts


def test_limit_item_is_frozen_with_pinned_fields():
    item = LimitItem(name="credits", used=1.0, limit=2.0, unit="USD", window="all-time")
    assert (item.name, item.used, item.limit, item.unit, item.window) == (
        "credits",
        1.0,
        2.0,
        "USD",
        "all-time",
    )
    with pytest.raises(dataclasses.FrozenInstanceError):
        item.used = 3.0


def test_limit_snapshot_note_defaults_to_empty():
    snapshot = LimitSnapshot(
        provider="openrouter",
        fetched_at="2026-10-10T00:00:00+00:00",
        items=(),
        source="api",
    )
    assert snapshot.note == ""
    with pytest.raises(dataclasses.FrozenInstanceError):
        snapshot.provider = "zai"


COMMANDCODE_URL = "https://api.commandcode.ai/alpha/billing/credits"
COMMANDCODE_SUBSCRIPTIONS_URL = "https://api.commandcode.ai/alpha/billing/subscriptions"


def commandcode_payload(**overrides) -> dict:
    """Build a commandcode /alpha/billing/credits response body."""
    body = {
        "credits": {"monthlyCredits": 6.3993336754, "purchasedCredits": 0, "freeCredits": 0},
        "windowLimits": {
            "fiveHour": {"used": 0, "cap": 14, "exceeded": False, "resetAt": 1794209750036},
            "weekly": {"used": 7.3100395867, "cap": 35, "exceeded": False, "resetAt": 1794537384556},
        },
    }
    body.update(overrides)
    return body


def test_commandcode_fetches_balance_and_windows_per_key():
    """commandcode usage is key-scoped: balance + 5h/7d credits with resets."""
    calls = []

    def fake(request, timeout):
        calls.append(request)
        if request.full_url == COMMANDCODE_SUBSCRIPTIONS_URL:
            return FakeResponse(
                json.dumps(
                    {
                        "success": True,
                        "data": {"currentPeriodEnd": "2026-11-11T00:26:57.000Z"},
                    }
                ).encode()
            )
        return FakeResponse(json.dumps(commandcode_payload()).encode())

    import mar.limits as limits_mod

    original = limits_mod._open
    limits_mod._open = fake
    try:
        snap = fetch("commandcode", "user_fake_key_1234567890")
    finally:
        limits_mod._open = original

    assert snap.source == "api"
    assert [item.name for item in snap.items] == ["5-hour", "Weekly", "Monthly"]
    five, weekly, monthly = snap.items
    assert (five.used, five.limit, five.unit) == (0.0, 14.0, "credits")
    assert five.reset_at_ms == 1794209750036
    assert (weekly.used, weekly.limit) == (7.3100395867, 35.0)
    # monthly allowance = weekly cap * 2; remaining 6.399 -> ~91% used
    assert (monthly.limit, monthly.unit) == (70.0, "USD")
    assert monthly.used == pytest.approx(63.6006663246)
    assert monthly.used / monthly.limit == pytest.approx(0.9085809475)
    assert monthly.reset_at_ms == 1794356817000  # billing period end
    assert [call.full_url for call in calls] == [
        COMMANDCODE_URL,
        COMMANDCODE_SUBSCRIPTIONS_URL,
    ]
    assert calls[0].get_header("Authorization") == "Bearer user_fake_key_1234567890"
    assert calls[0].get_header("User-agent").startswith("MAR/")


def test_commandcode_without_window_caps_falls_back_to_balance():
    """No rolling caps means the monthly allowance is unknown: text only."""
    import mar.limits as limits_mod

    original = limits_mod._open
    limits_mod._open = lambda request, timeout: FakeResponse(
        json.dumps({"credits": {"monthlyCredits": 6.4}}).encode()
    )
    try:
        snap = fetch("commandcode", KEY)
    finally:
        limits_mod._open = original
    assert [item.name for item in snap.items] == ["Balance"]
    assert (snap.items[0].used, snap.items[0].limit) == (None, 6.4)


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"credits": None, "windowLimits": None},
        {"windowLimits": {"fiveHour": {"used": "nope", "cap": 14}}},
    ],
)
def test_commandcode_malformed_payload_raises(payload):
    """Missing/non-numeric usage data is a LimitError, never a fake zero."""
    import mar.limits as limits_mod

    original = limits_mod._open
    limits_mod._open = lambda request, timeout: FakeResponse(json.dumps(payload).encode())
    try:
        with pytest.raises(LimitError):
            fetch("commandcode", KEY)
    finally:
        limits_mod._open = original


def test_commandcode_subscription_failure_keeps_usage(monkeypatch):
    """A failed period lookup only drops the Monthly reset, not the snapshot."""

    def fake(request, timeout):
        if request.full_url == COMMANDCODE_SUBSCRIPTIONS_URL:
            raise urllib.error.HTTPError(request.full_url, 500, "down", {}, None)
        return FakeResponse(json.dumps(commandcode_payload()).encode())

    monkeypatch.setattr(limits, "_open", fake)
    snap = fetch("commandcode", KEY)
    monthly = next(item for item in snap.items if item.name == "Monthly")
    assert monthly.reset_at_ms == 0
    assert monthly.used is not None


def test_commandcode_error_never_leaks_key(monkeypatch):
    """A 401 from the billing route surfaces without the key in the message."""
    monkeypatch.setattr(
        limits, "_open", raises_open(urllib.error.HTTPError(COMMANDCODE_URL, 401, "denied", {}, None))
    )
    with pytest.raises(LimitError) as excinfo:
        fetch("commandcode", KEY)
    assert KEY not in str(excinfo.value)


def test_cline_balance_uses_millionth_usd_units(monkeypatch):
    """Cline's integer balance is millionths of a dollar."""
    calls = []

    def fake(request, timeout):
        calls.append(request.full_url)
        if request.full_url.endswith("/users/me"):
            return FakeResponse(json.dumps({"data": {"id": "usr-1"}}).encode())
        return FakeResponse(json.dumps({"data": {"balance": 13569324}}).encode())

    monkeypatch.setattr(limits, "_open", fake)
    snap = fetch("cline", KEY)
    assert snap.items == (
        LimitItem(name="Balance", used=None, limit=13.569324, unit="USD", window="credits"),
    )
    assert snap.items[0].reset_at_ms == 0
    assert calls == [
        "https://api.cline.bot/api/v1/users/me",
        "https://api.cline.bot/api/v1/users/usr-1/balance",
    ]


def test_opencode_go_usage_windows(monkeypatch):
    """OpenCode Go windows plus a wallet note (balance is console-only)."""
    payload = {
        "usage": {
            "rolling": {"status": "ok", "percent": 0, "resetsAt": "2026-11-10T17:51:55.460Z"},
            "weekly": {"status": "ok", "percent": 32, "resetsAt": "2026-11-16T00:00:00.000Z"},
            "monthly": {"status": "rate-limited", "percent": 100, "resetsAt": "2026-11-22T21:38:47.000Z"},
        }
    }

    def fake(request, timeout):
        assert request.full_url == "https://opencode.ai/zen/go/v1/usage"
        assert request.get_header("Authorization") == f"Bearer {KEY}"
        return FakeResponse(json.dumps(payload).encode())

    monkeypatch.setattr(limits, "_open", fake)
    snap = fetch("opencode", KEY)
    percent_items = [item for item in snap.items if item.unit == "percent"]
    assert [(item.name, item.used, item.unit) for item in percent_items] == [
        ("5-hour", 0.0, "percent"),
        ("Weekly", 32.0, "percent"),
        ("Monthly", 100.0, "percent"),
    ]
    assert all(item.reset_at_ms > 0 for item in percent_items)
    wallet = snap.items[-1]
    assert wallet.name == "Wallet balance"
    assert wallet.used is None and wallet.limit is None
    assert wallet.note == "OpenCode console session only (API keys cannot read it)"


def test_opencode_without_windows_raises(monkeypatch):
    monkeypatch.setattr(
        limits,
        "_open",
        lambda request, timeout: FakeResponse(json.dumps({"usage": {}}).encode()),
    )
    with pytest.raises(LimitError):
        fetch("opencode", KEY)
