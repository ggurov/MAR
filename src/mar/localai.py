"""LOCALAI integration: discover keyless LAN endpoints and declare omp providers.

MAR never proxies model traffic. This module only reads each endpoint's
OpenAI-compatible ``/v1/models`` metadata so ``mar export`` and ``mar
omp-sync`` can write matching ``models.yml`` provider entries. The endpoints
are keyless and live on the LAN, so plain ``http://`` is expected.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from dataclasses import dataclass
from urllib.parse import urlsplit

__all__ = [
    "CONTEXT_URLS",
    "DEFAULT_TIMEOUT",
    "LocalAIError",
    "LocalAIModel",
    "declare",
    "declare_all",
    "fetch_models",
    "provider_entry",
]

DEFAULT_TIMEOUT = 8.0

# llama-swap reports per-model context on its native list, not on
# ``/v1/models`` for unloaded models.
CONTEXT_URLS = {
    "localai-strata": "http://strata.nj02.gurov.us/api/models",
}


class LocalAIError(Exception):
    """Raised when a LOCALAI endpoint's metadata cannot be fetched or parsed."""


@dataclass(frozen=True)
class LocalAIModel:
    """One model served by a LOCALAI endpoint.

    Attributes:
        id: Model id the endpoint accepts in chat requests.
        name: Human display name; catalog discovery falls back to ``id``.
        context_window: Prompt window in tokens; 0 when the endpoint does
            not report it.
        max_tokens: Output cap in tokens; 0 when the endpoint does not
            report it (omp then applies its own default).
        reasoning: Whether the model exposes reasoning/thinking controls.
        input: Accepted input modalities.
    """

    id: str
    name: str
    context_window: int = 0
    max_tokens: int = 0
    reasoning: bool = False
    input: tuple[str, ...] = ("text",)


def _positive_int(value: object) -> int:
    """Return ``value`` as a positive int, or 0 when it is not one."""
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        return 0
    return value


def _row_context(row: dict) -> int:
    """Read a model row's prompt window from the fields llama.cpp servers use."""
    meta = row.get("meta")
    for value in (
        row.get("context_window"),
        row.get("context_length"),
        meta.get("n_ctx") if isinstance(meta, dict) else None,
    ):
        window = _positive_int(value)
        if window:
            return window
    return 0


def _contexts(url: str, timeout: float) -> dict[str, int]:
    """GET a llama-swap-style ``/api/models`` list as an id -> context map."""
    request = urllib.request.Request(url, method="GET")
    try:
        with _open(request, timeout=timeout) as response:
            raw = response.read()
    except (OSError, urllib.error.URLError, urllib.error.HTTPError) as exc:
        raise LocalAIError(f"localai context list {url} unreachable: {exc}") from exc
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise LocalAIError(f"localai context list {url} returned invalid JSON") from exc
    rows = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(rows, list):
        raise LocalAIError(f"localai context list {url} has no data list")
    contexts: dict[str, int] = {}
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get("id"), str):
            continue
        window = _positive_int(row.get("context")) or _row_context(row)
        if window:
            contexts[row["id"]] = window
    return contexts


_open = urllib.request.urlopen  # module-level injectable; tests monkeypatch localai._open


def fetch_models(
    base_url: str,
    *,
    timeout: float = DEFAULT_TIMEOUT,
    context_url: str = "",
) -> list[LocalAIModel]:
    """GET a LOCALAI endpoint's ``/v1/models`` list.

    Args:
        base_url: OpenAI-compatible root (``http://host/v1``).
        timeout: Request timeout in seconds.
        context_url: Optional llama-swap ``/api/models`` URL used to fill
            per-model context windows that ``/v1/models`` omits.

    Returns:
        One entry per model id the endpoint advertises, in server order;
        malformed rows are skipped.

    Raises:
        LocalAIError: On HTTP/connection/timeout failures, malformed JSON, a
            response without a ``data`` list, or no usable model ids.
    """
    base = base_url.rstrip("/")
    request = urllib.request.Request(f"{base}/models", method="GET")
    try:
        with _open(request, timeout=timeout) as response:
            raw = response.read()
    except (OSError, urllib.error.URLError, urllib.error.HTTPError) as exc:
        raise LocalAIError(f"localai {base} unreachable: {exc}") from exc
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise LocalAIError(f"localai {base} returned invalid JSON") from exc
    rows = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(rows, list):
        raise LocalAIError(f"localai {base} response has no data list")

    models: list[LocalAIModel] = []
    seen: set[str] = set()
    for row in rows:
        if not isinstance(row, dict):
            continue
        model_id = row.get("id")
        if not isinstance(model_id, str) or not model_id or model_id in seen:
            continue
        seen.add(model_id)
        architecture = row.get("architecture")
        modalities = (
            architecture.get("input_modalities")
            if isinstance(architecture, dict)
            else None
        )
        inputs = (
            tuple(m for m in modalities if isinstance(m, str) and m)
            if isinstance(modalities, list)
            else ("text",)
        )
        name = row.get("name")
        models.append(
            LocalAIModel(
                id=model_id,
                name=name if isinstance(name, str) and name else model_id,
                context_window=_row_context(row),
                max_tokens=_positive_int(row.get("max_tokens")),
                reasoning=bool(row.get("reasoning", False)),
                input=inputs or ("text",),
            )
        )
    if not models:
        raise LocalAIError(f"localai {base} advertises no usable models")

    if context_url and any(model.context_window == 0 for model in models):
        contexts = _contexts(context_url, timeout)
        models = [
            LocalAIModel(
                id=model.id,
                name=model.name,
                context_window=model.context_window or contexts.get(model.id, 0),
                max_tokens=model.max_tokens,
                reasoning=model.reasoning,
                input=model.input,
            )
            for model in models
        ]
    return models


def provider_entry(base_url: str, models: list[LocalAIModel]) -> dict[str, object]:
    """Build one omp ``models.yml`` provider entry for a LOCALAI endpoint.

    Model display names carry the endpoint host, because ``deepseek.nj02``
    and ``qwen.nj02`` serve the same model id and must stay distinguishable
    in omp's model picker.

    Args:
        base_url: OpenAI-compatible root (``http://host/v1``).
        models: Models returned by :func:`fetch_models`.

    Returns:
        A provider mapping with ``api``, ``auth: none``, ``baseUrl`` and one
        keyless model entry per alias (zero local cost).

    Raises:
        LocalAIError: If the URL is not http(s) or no models are supplied.
    """
    base = base_url.rstrip("/")
    parsed = urlsplit(base)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise LocalAIError(f"invalid localai URL {base_url!r}")
    if not models:
        raise LocalAIError("localai provider needs at least one model")
    host = parsed.hostname
    entries: list[dict[str, object]] = []
    for model in models:
        entry: dict[str, object] = {
            "id": model.id,
            "name": f"{model.name} \u2014 {host}",
            "input": list(model.input),
            "cost": {"input": 0, "output": 0, "cacheRead": 0, "cacheWrite": 0},
        }
        if model.reasoning:
            entry["reasoning"] = True
        if model.context_window:
            entry["contextWindow"] = model.context_window
        if model.max_tokens:
            entry["maxTokens"] = model.max_tokens
        entries.append(entry)
    return {
        "api": "openai-completions",
        "auth": "none",
        "baseUrl": base,
        "models": entries,
    }


def declare(
    provider_id: str,
    base_url: str,
    *,
    timeout: float = DEFAULT_TIMEOUT,
) -> dict[str, object]:
    """Discover one catalog endpoint and return its omp provider entry.

    Args:
        provider_id: Catalog id, used to pick the optional context-list URL.
        base_url: OpenAI-compatible root from the catalog.
        timeout: Request timeout in seconds.

    Returns:
        The provider mapping for ``models.yml``.

    Raises:
        LocalAIError: When discovery or entry construction fails.
    """
    models = fetch_models(
        base_url,
        timeout=timeout,
        context_url=CONTEXT_URLS.get(provider_id, ""),
    )
    return provider_entry(base_url, models)


def declare_all(
    endpoints: dict[str, str],
    *,
    timeout: float = DEFAULT_TIMEOUT,
) -> tuple[dict[str, dict[str, object]], list[str]]:
    """Discover several catalog endpoints, tolerating individual failures.

    Args:
        endpoints: Catalog provider id -> OpenAI-compatible base URL.
        timeout: Per-endpoint request timeout in seconds.

    Returns:
        ``(declared, notes)`` where ``declared`` maps omp provider ids to
        provider entries for every reachable endpoint, and ``notes`` holds
        one human-readable failure line per unreachable endpoint.
    """
    declared: dict[str, dict[str, object]] = {}
    notes: list[str] = []
    for provider_id, base_url in endpoints.items():
        try:
            declared[provider_id] = declare(provider_id, base_url, timeout=timeout)
        except LocalAIError as exc:
            notes.append(f"{provider_id} not declared: {exc}")
    return declared, notes
