"""Tests for LOCALAI discovery (keyless LAN endpoints -> models.yml entries).

Network access is faked through ``localai._open``; no LAN endpoint is hit.
"""

from __future__ import annotations

import json
import urllib.error

import pytest

from mar import localai

QWEN = "qwen3.8-flash-next-abliterated-iq3_s"


class FakeResponse:
    def __init__(self, body: bytes) -> None:
        self._body = body

    def read(self) -> bytes:
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *args: object) -> bool:
        return False


def body(payload: object) -> bytes:
    return json.dumps(payload).encode()


def opener(payloads: dict[str, object]):
    """Return a fake urlopen keyed by request URL."""
    seen: list[str] = []

    def fake(request, timeout):
        seen.append(request.full_url)
        return FakeResponse(body(payloads[request.full_url]))

    fake.seen = seen  # type: ignore[attr-defined]
    return fake


def row(model_id: str, **overrides: object) -> dict[str, object]:
    data: dict[str, object] = {
        "id": model_id,
        "object": "model",
        "architecture": {"input_modalities": ["text"]},
    }
    data.update(overrides)
    return data


# ---------------------------------------------------------------- fetch_models


def test_fetch_models_reads_ids_names_and_context(monkeypatch):
    monkeypatch.setattr(
        localai,
        "_open",
        opener(
            {
                "http://host/v1/models": {
                    "data": [
                        row(QWEN, meta={"n_ctx": 1048576}),
                        row("second", name="Second Model", context_length=8192),
                        row("third", context_window=32768),
                    ]
                }
            }
        ),
    )
    models = localai.fetch_models("http://host/v1")

    assert [(m.id, m.name, m.context_window) for m in models] == [
        (QWEN, QWEN, 1048576),
        ("second", "Second Model", 8192),
        ("third", "third", 32768),
    ]


def test_fetch_models_skips_malformed_and_duplicate_rows(monkeypatch):
    monkeypatch.setattr(
        localai,
        "_open",
        opener(
            {
                "http://host/v1/models": {
                    "data": [
                        row(QWEN),
                        row(QWEN),
                        {"name": "no id"},
                        "not-a-row",
                    ]
                }
            }
        ),
    )
    models = localai.fetch_models("http://host/v1")
    assert [m.id for m in models] == [QWEN]


def test_fetch_models_fills_missing_context_from_context_list(monkeypatch):
    fake = opener(
        {
            "http://host/v1/models": {
                "data": [row("a"), row("b", meta={"n_ctx": 16384})]
            },
            "http://host/api/models": {"data": [{"id": "a", "context": 8192}]},
        }
    )
    monkeypatch.setattr(localai, "_open", fake)

    models = localai.fetch_models(
        "http://host/v1", context_url="http://host/api/models"
    )

    assert [(m.id, m.context_window) for m in models] == [("a", 8192), ("b", 16384)]
    assert fake.seen == ["http://host/v1/models", "http://host/api/models"]


def test_fetch_models_skips_context_list_when_every_window_is_known(monkeypatch):
    fake = opener(
        {"http://host/v1/models": {"data": [row("a", meta={"n_ctx": 16384})]}}
    )
    monkeypatch.setattr(localai, "_open", fake)

    localai.fetch_models("http://host/v1", context_url="http://host/api/models")

    assert fake.seen == ["http://host/v1/models"]


ERROR_CASES = [
    pytest.param(
        {"object": "list"},
        "response has no data list",
        id="missing-data",
    ),
    pytest.param({"data": []}, "advertises no usable models", id="empty-data"),
    pytest.param(
        {"data": [{"name": "no id"}]}, "advertises no usable models", id="no-id"
    ),
]


@pytest.mark.parametrize(("payload", "expected"), ERROR_CASES)
def test_fetch_models_error_payloads(monkeypatch, payload, expected):
    monkeypatch.setattr(
        localai, "_open", opener({"http://host/v1/models": payload})
    )
    with pytest.raises(localai.LocalAIError) as excinfo:
        localai.fetch_models("http://host/v1")
    assert expected in str(excinfo.value)


def test_fetch_models_invalid_json(monkeypatch):
    monkeypatch.setattr(
        localai,
        "_open",
        lambda request, timeout: FakeResponse(b"{not json"),
    )
    with pytest.raises(localai.LocalAIError, match="invalid JSON"):
        localai.fetch_models("http://host/v1")


def test_fetch_models_unreachable_names_the_endpoint(monkeypatch):
    def refuse(request, timeout):
        raise urllib.error.URLError("connection refused")

    monkeypatch.setattr(localai, "_open", refuse)
    with pytest.raises(localai.LocalAIError) as excinfo:
        localai.fetch_models("http://host/v1")
    assert "http://host/v1 unreachable" in str(excinfo.value)
    assert "connection refused" in str(excinfo.value)


# --------------------------------------------------------------- provider_entry


def test_provider_entry_is_keyless_with_zero_cost_and_host_in_name():
    models = [
        localai.LocalAIModel(
            id=QWEN,
            name=QWEN,
            context_window=1048576,
            max_tokens=8192,
            input=("text",),
        )
    ]
    entry = localai.provider_entry("http://deepseek.nj02.gurov.us/v1", models)

    assert entry["api"] == "openai-completions"
    assert entry["auth"] == "none"
    assert entry["baseUrl"] == "http://deepseek.nj02.gurov.us/v1"
    (model,) = entry["models"]
    assert model["id"] == QWEN
    assert model["name"] == f"{QWEN} \u2014 deepseek.nj02.gurov.us"
    assert model["cost"] == {"input": 0, "output": 0, "cacheRead": 0, "cacheWrite": 0}
    assert model["contextWindow"] == 1048576
    assert model["maxTokens"] == 8192


def test_provider_entry_distinguishes_same_model_on_two_hosts():
    models = [localai.LocalAIModel(id=QWEN, name=QWEN, context_window=1048576)]
    deepseek = localai.provider_entry("http://deepseek.nj02.gurov.us/v1", models)
    qwen = localai.provider_entry("http://qwen.nj02.gurov.us/v1", models)

    assert deepseek["models"][0]["name"] != qwen["models"][0]["name"]
    assert deepseek["models"][0]["name"].endswith("\u2014 deepseek.nj02.gurov.us")
    assert qwen["models"][0]["name"].endswith("\u2014 qwen.nj02.gurov.us")


def test_provider_entry_omits_unknown_context_and_max_tokens():
    models = [localai.LocalAIModel(id="m", name="m")]
    (model,) = localai.provider_entry("http://host/v1", models)["models"]
    assert "contextWindow" not in model
    assert "maxTokens" not in model


def test_provider_entry_rejects_bad_url_and_empty_models():
    with pytest.raises(localai.LocalAIError, match="invalid localai URL"):
        localai.provider_entry("ftp://host/v1", [localai.LocalAIModel("m", "m")])
    with pytest.raises(localai.LocalAIError, match="at least one model"):
        localai.provider_entry("http://host/v1", [])


# ---------------------------------------------------------------------- declare


def test_declare_uses_the_strata_context_list(monkeypatch):
    fake = opener(
        {
            "http://strata.nj02.gurov.us/v1/models": {
                "data": [row("cydonia-24b")]
            },
            "http://strata.nj02.gurov.us/api/models": {
                "data": [{"id": "cydonia-24b", "context": 16384}]
            },
        }
    )
    monkeypatch.setattr(localai, "_open", fake)

    entry = localai.declare("localai-strata", "http://strata.nj02.gurov.us/v1")

    (model,) = entry["models"]
    assert model["name"] == "cydonia-24b \u2014 strata.nj02.gurov.us"
    assert model["contextWindow"] == 16384


def test_declare_all_tolerates_one_unreachable_endpoint(monkeypatch):
    def fake(request, timeout):
        if "bad" in request.full_url:
            raise urllib.error.URLError("connection refused")
        return FakeResponse(
            body({"data": [row(QWEN, meta={"n_ctx": 1048576})]})
        )

    monkeypatch.setattr(localai, "_open", fake)
    declared, notes = localai.declare_all(
        {"localai-qwen": "http://good/v1", "localai-bad": "http://bad/v1"}
    )

    assert list(declared) == ["localai-qwen"]
    assert len(notes) == 1
    assert notes[0].startswith("localai-bad not declared: ")
