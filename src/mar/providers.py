"""Static catalog of the user's 15 AI providers + integrity validation.

Editorial source: docs/providers.md (kept in sync with it). The catalog is the
single place MAR learns provider facts from; it never invents defaults or
keys. Entries flagged ``verified=True`` were confirmed on this machine
(2026-10-10): live ``~/.omp/agent/agent.db`` rows for cline/opencode/zai, and
OpenRouter's publicly documented credits API. Everything else ships
best-known values and must be confirmed before MAR writes it anywhere
(``mar doctor``, M9, is the promotion path).
"""

import re
from collections.abc import Sequence
from dataclasses import dataclass

__all__ = ["CATALOG", "Provider", "get", "ids", "unverified", "validate"]

_ID_PATTERN = r"^[a-z0-9][a-z0-9-]*$"
_ID_RE = re.compile(_ID_PATTERN)
# omp's roster uses dots for self-hosted engine ids (llama.cpp, lm-studio).
_OMP_ID_PATTERN = r"^[a-z0-9][a-z0-9.-]*$"
_OMP_ID_RE = re.compile(_OMP_ID_PATTERN)
_ENV_PATTERN = r"^[A-Z][A-Z0-9_]*$"
_ENV_RE = re.compile(_ENV_PATTERN)
_LIMITS_KINDS = frozenset({"api", "manual"})
_URL_FIELDS = ("key_url", "limits_url", "signup_url")


@dataclass(frozen=True)
class Provider:
    """One cataloged AI provider and the facts MAR knows about it.

    Attributes:
        id: Catalog identifier, lowercase kebab (``^[a-z0-9][a-z0-9-]*$``);
            the key used by registry entries to reference a provider.
        display: Human-readable name for CLI output.
        auth_methods: Supported auth kinds (``"api_key"`` for hosted
            providers, ``"none"`` for a keyless self-hosted endpoint).
        key_url: Where the user creates/manages an API key for this provider.
        limits_url: Where usage/limits are visible (web), or empty for a
            self-hosted endpoint whose ``base_url`` MAR probes instead.
        signup_url: Where a subscription is purchased/started.
        omp_provider_id: Value MAR writes into omp's ``agent.db``
            ``auth_credentials.provider``. Trustworthy only when
            ``verified`` is True.
        omp_env_var: When nonempty, omp accepts this provider's credential
            via this environment variable (written to the agent dir's
            ``.env`` by ``mar omp-sync``) instead of a login-sourced
            agent.db row. Empty means agent.db credential row.
        export_env_var: Environment variable omp recognizes for this
            provider on ANY machine, used by ``mar export`` to build the
            zero-install pastable. May differ from ``omp_env_var`` (the
            sync route) — e.g. providers MAR syncs as agent.db rows still
            have documented env aliases. Empty means the provider has no
            env route (OAuth-only); export tells the user to ``/login``.
        export_oauth_env_var: Environment variable for this provider's
            OAuth access token on any machine (``mar pull`` + ``mar
            export``). Empty means no documented OAuth env route.
        default_model: Always None — the user picks the default at
            ``mar add`` time; the catalog never invents one.
        limits_kind: ``"api"`` (real fetcher exists) or ``"manual"``
            (point the user at ``limits_url``); drives limits.py dispatch.
        verified: True only for facts confirmed live on this machine or via
            documented public API; False means best-known, unconfirmed.
        notes: Short human note; unconfirmed omp ids say "omp id unverified".
        base_url: OpenAI-compatible root of a keyless self-hosted LOCALAI
            endpoint (plain ``http://`` on the LAN is expected); empty for
            every hosted provider.
        omp_models_api: When nonempty, MAR declares the endpoint's models in
            omp's ``models.yml`` under this API, discovered live from the
            endpoint's ``/v1/models`` (omp's built-in discovery cannot read
            a bare llama.cpp server). Requires ``base_url``.
    """

    id: str
    display: str
    auth_methods: tuple[str, ...]
    key_url: str
    limits_url: str
    signup_url: str
    omp_provider_id: str
    omp_env_var: str
    export_env_var: str
    export_oauth_env_var: str
    default_model: str | None
    limits_kind: str
    verified: bool
    notes: str
    base_url: str = ""
    omp_models_api: str = ""


CATALOG: tuple[Provider, ...] = (
    Provider(
        id="cursor-grok",
        display="Cursor / Grok",
        auth_methods=("api_key",),
        key_url="https://cursor.com/settings",
        limits_url="https://cursor.com/dashboard/spending",
        signup_url="https://cursor.com/signup",
        omp_provider_id="cursor",
        omp_env_var="CURSOR_ACCESS_TOKEN",
        export_env_var="CURSOR_ACCESS_TOKEN",
        export_oauth_env_var="CURSOR_ACCESS_TOKEN",
        default_model=None,
        limits_kind="manual",
        verified=True,
        notes=(
            "omp id + env fallback confirmed in omp's provider roster "
            "(2026-10-10). Cursor is OAuth-first in omp; MAR writes the "
            "access token or crsr_ token to agent .env and exports OAuth "
            "access tokens via the same env var. One subscription line "
            "covering Cursor's Grok models; split only if the user says so."),
    ),
    Provider(
        id="codex",
        display="OpenAI Codex",
        auth_methods=("api_key",),
        key_url="https://platform.openai.com/api-keys",
        limits_url="https://platform.openai.com/usage",
        signup_url="https://platform.openai.com/signup",
        omp_provider_id="openai-codex",
        omp_env_var="OPENAI_CODEX_OAUTH_TOKEN",
        export_env_var="",
        export_oauth_env_var="OPENAI_CODEX_OAUTH_TOKEN",
        default_model=None,
        limits_kind="manual",
        verified=True,
        notes="omp id + env confirmed in omp's provider roster (2026-10-10).",
    ),
    Provider(
        id="claude",
        display="Anthropic Claude",
        auth_methods=("api_key",),
        key_url="https://console.anthropic.com/settings/keys",
        limits_url="https://claude.ai/new#settings/usage",
        signup_url="https://console.anthropic.com/",
        omp_provider_id="anthropic",
        omp_env_var="ANTHROPIC_API_KEY",
        export_env_var="ANTHROPIC_API_KEY",
        export_oauth_env_var="ANTHROPIC_OAUTH_TOKEN",
        default_model=None,
        limits_kind="manual",
        verified=True,
        notes="omp id + env confirmed in omp's provider roster (2026-10-10).",
    ),
    Provider(
        id="cline",
        display="Cline",
        auth_methods=("api_key",),
        key_url="https://cline.bot",
        limits_url="https://app.cline.bot/dashboard/subscription",
        signup_url="https://cline.bot",
        omp_provider_id="cline-pass",
        omp_env_var="",
        export_env_var="CLINE_API_KEY",
        export_oauth_env_var="",
        default_model=None,
        limits_kind="api",
        verified=True,
        notes=(
            "omp provider id observed live in ~/.omp/agent/agent.db "
            "(2026-10-10). Credit balance from "
            "GET /api/v1/users/{id}/balance (integer millionths USD); "
            "ClinePass windows come from omp usage. Verified 2026-11-10."),
    ),
    Provider(
        id="opencode",
        display="OpenCode",
        auth_methods=("api_key",),
        key_url="https://opencode.ai",
        limits_url="https://opencode.ai/console/",
        signup_url="https://opencode.ai",
        omp_provider_id="opencode-go",
        omp_env_var="",
        export_env_var="OPENCODE_API_KEY",
        export_oauth_env_var="",
        default_model=None,
        limits_kind="api",
        verified=True,
        notes=(
            "omp provider id observed live in ~/.omp/agent/agent.db "
            "(2026-10-10). Go quota windows from GET /zen/go/v1/usage; "
            "API keys cannot read the Zen wallet balance (console session "
            "only). Verified 2026-11-10."),
    ),
    Provider(
        id="zai",
        display="Z.ai",
        auth_methods=("api_key",),
        key_url="https://z.ai/manage-apikey/apikey-list",
        limits_url="https://z.ai/manage-apikey/coding-plan/personal/usage",
        signup_url="https://z.ai",
        omp_provider_id="zai",
        omp_env_var="",
        export_env_var="ZAI_API_KEY",
        export_oauth_env_var="",
        default_model=None,
        limits_kind="manual",
        verified=True,
        notes=(
            "omp provider id observed live in ~/.omp/agent/agent.db "
            "(2026-10-10); key/limits pages not yet confirmed."),
    ),
    Provider(
        id="openrouter",
        display="OpenRouter",
        auth_methods=("api_key",),
        key_url="https://openrouter.ai/settings/keys",
        limits_url="https://openrouter.ai/credits",
        signup_url="https://openrouter.ai/",
        omp_provider_id="openrouter",
        omp_env_var="",
        export_env_var="OPENROUTER_API_KEY",
        export_oauth_env_var="",
        default_model=None,
        limits_kind="api",
        verified=True,
        notes=(
            "limits_kind 'api': GET /api/v1/credits is a publicly documented "
            "endpoint. omp id confirmed in omp's provider roster "
            "(2026-10-10); MAR writes a login-style agent.db row (same tier "
            "as /login, which omp validates against the provider)."),
    ),
    Provider(
        id="antigravity",
        display="Google Antigravity",
        auth_methods=("api_key",),
        key_url="https://antigravity.google",
        limits_url="https://antigravity.google",
        signup_url="https://antigravity.google",
        omp_provider_id="google-antigravity",
        omp_env_var="",
        export_env_var="",
        export_oauth_env_var="",
        default_model=None,
        limits_kind="manual",
        verified=True,
        notes="omp id confirmed in omp's provider roster (2026-10-10); OAuth-backed provider.",
    ),
    Provider(
        id="copilot",
        display="GitHub Copilot",
        auth_methods=("api_key",),
        key_url="https://github.com/settings/tokens",
        limits_url="https://github.com/settings/copilot",
        signup_url="https://github.com/features/copilot",
        omp_provider_id="github-copilot",
        omp_env_var="COPILOT_GITHUB_TOKEN",
        export_env_var="COPILOT_GITHUB_TOKEN",
        export_oauth_env_var="COPILOT_GITHUB_TOKEN",
        default_model=None,
        limits_kind="manual",
        verified=True,
        notes="omp id + env confirmed in omp's provider roster (2026-10-10).",
    ),
    Provider(
        id="jev",
        display="Jev (Typesafe)",
        auth_methods=("api_key",),
        key_url="https://typesafe.ai",
        limits_url="https://console.typesafe.ai/usage",
        signup_url="https://typesafe.ai",
        omp_provider_id="typesafe",
        omp_env_var="TYPESAFE_API_KEY",
        export_env_var="TYPESAFE_API_KEY",
        export_oauth_env_var="",
        default_model=None,
        limits_kind="manual",
        verified=True,
        notes=(
            "Judge-kind models (jev-latest, jev-preview) wired to omp's "
            "modelRoles.judge; NOT chat-selectable. Env confirmed in omp's "
            "provider roster and live in the user's environment."),
    ),
    Provider(
        id="gemini",
        display="Google Gemini",
        auth_methods=("api_key",),
        key_url="https://aistudio.google.com/api/keys",
        limits_url="https://aistudio.google.com/usage",
        signup_url="https://aistudio.google.com/",
        omp_provider_id="google",
        omp_env_var="GEMINI_API_KEY",
        export_env_var="GEMINI_API_KEY",
        export_oauth_env_var="",
        default_model=None,
        limits_kind="api",
        verified=True,
        notes=(
            "limits_kind 'api': MAR checks key liveness via the documented "
            "models list (Google publishes no usage API for AI Studio keys; "
            "usage is visible only in the AI Studio UI). omp id + env "
            "confirmed in omp's provider roster (2026-10-10)."),
    ),
    Provider(
        id="commandcode",
        display="Command Code",
        auth_methods=("api_key",),
        key_url="https://commandcode.ai",
        limits_url="https://commandcode.ai/settings/usage",
        signup_url="https://commandcode.ai",
        omp_provider_id="commandcode",
        omp_env_var="COMMAND_CODE_API_KEY",
        export_env_var="COMMAND_CODE_API_KEY",
        export_oauth_env_var="",
        default_model=None,
        limits_kind="api",
        verified=True,
        notes=(
            "omp id + env confirmed in omp's provider roster and model cache "
            "(2026-10-10; 88 models: Claude/DeepSeek/GPT lines). Live usage "
            "from GET /alpha/billing/credits (per-key balance + 5h/weekly "
            "windows, both reset epochs) verified 2026-11-08; keys validated "
            "against /alpha/whoami."),
    ),
    Provider(
        id="localai-deepseek",
        display="LOCALAI \u2014 deepseek.nj02",
        auth_methods=("none",),
        key_url="",
        limits_url="",
        signup_url="",
        omp_provider_id="localai-deepseek",
        omp_env_var="",
        export_env_var="",
        export_oauth_env_var="",
        default_model=None,
        limits_kind="api",
        verified=True,
        notes=(
            "Keyless LOCALAI endpoint on the LAN; MAR writes no credential "
            "and no env var, only a models.yml provider entry discovered "
            "from GET /v1/models. Probed live 2026-11-21: reports "
            "qwen3.8-flash-next-abliterated-iq3_s (n_ctx 1048576, input "
            "text). Serves the same model id as localai-qwen; the declared "
            "display name carries the host so the two stay distinguishable "
            "in omp."),
        base_url="http://deepseek.nj02.gurov.us/v1",
        omp_models_api="openai-completions",
    ),
    Provider(
        id="localai-qwen",
        display="LOCALAI \u2014 qwen.nj02",
        auth_methods=("none",),
        key_url="",
        limits_url="",
        signup_url="",
        omp_provider_id="localai-qwen",
        omp_env_var="",
        export_env_var="",
        export_oauth_env_var="",
        default_model=None,
        limits_kind="api",
        verified=True,
        notes=(
            "Keyless LOCALAI endpoint on the LAN; MAR writes no credential "
            "and no env var, only a models.yml provider entry discovered "
            "from GET /v1/models. Probed live 2026-11-18: reports "
            "qwen3.8-flash-next-abliterated-iq3_s (n_ctx 1048576, input "
            "text). Serves the same model id as localai-deepseek; the "
            "declared display name carries the host so the two stay "
            "distinguishable in omp."),
        base_url="http://qwen.nj02.gurov.us/v1",
        omp_models_api="openai-completions",
    ),
    Provider(
        id="localai-strata",
        display="LOCALAI \u2014 strata.nj02",
        auth_methods=("none",),
        key_url="",
        limits_url="",
        signup_url="",
        omp_provider_id="localai-strata",
        omp_env_var="",
        export_env_var="",
        export_oauth_env_var="",
        default_model=None,
        limits_kind="api",
        verified=True,
        notes=(
            "Keyless llama-swap endpoint on the LAN; MAR writes no "
            "credential and no env var, only a models.yml provider entry "
            "listing every model the server advertises. Probed live "
            "2026-11-18: GET /v1/models lists 14 models; per-model context "
            "windows come from llama-swap's /api/models (most 8k-32k)."),
        base_url="http://strata.nj02.gurov.us/v1",
        omp_models_api="openai-completions",
    ),
)


def ids() -> tuple[str, ...]:
    """Return the catalog ids in their fixed, documented order.

    Returns:
        Tuple of provider ids, exactly the 15 lines of docs/providers.md.
    """
    return tuple(provider.id for provider in CATALOG)


def get(provider_id: str) -> Provider:
    """Look up a provider by its catalog id.

    Args:
        provider_id: Catalog id such as ``"zai"`` or ``"cursor-grok"``.

    Returns:
        The matching Provider entry from CATALOG.

    Raises:
        KeyError: If ``provider_id`` is not in the catalog; the message
            lists every valid id so the caller can recover.
    """
    for provider in CATALOG:
        if provider.id == provider_id:
            return provider
    raise KeyError(
        f"unknown provider {provider_id!r}; valid ids: {', '.join(ids())}"
    )


def validate(catalog: Sequence[Provider] = CATALOG) -> list[str]:
    """Check catalog integrity; healthy input yields no problems.

    Rules: unique ids; catalog ids match ``^[a-z0-9][a-z0-9-]*$``;
    omp_provider_id matches ``^[a-z0-9][a-z0-9.-]*$`` (omp spells
    self-hosted engines with a dot: ``llama.cpp``); omp_env_var and
    export_oauth_env_var match ``^[A-Z][A-Z0-9_]*$``;
    key_url/limits_url/signup_url start with ``https://``; a non-empty
    base_url starts with ``http://``/``https://`` and comes with an
    ``omp_models_api`` declaration; ``omp_models_api`` requires base_url;
    limits_kind in {"api", "manual"}; verified entries must have a
    non-empty omp_provider_id and either limits_url or base_url.

    Args:
        catalog: Entries to check; defaults to the shipped CATALOG so the
            healthy-catalog check is a zero-argument call. Tamper tests pass
            a modified sequence.

    Returns:
        Problem strings, one per violation, each naming the provider id;
        empty list for a healthy catalog.
    """
    problems: list[str] = []
    seen: set[str] = set()
    for provider in catalog:
        pid = provider.id
        if pid in seen:
            problems.append(f"duplicate provider id '{pid}'")
        seen.add(pid)
        if not _ID_RE.match(pid):
            problems.append(f"provider '{pid}': id '{pid}' does not match {_ID_PATTERN}")
        for field in _URL_FIELDS:
            url = getattr(provider, field)
            if url and not url.startswith("https://"):
                problems.append(
                    f"provider '{pid}': {field} must start with https:// (got '{url}')"
                )
        if provider.limits_kind not in _LIMITS_KINDS:
            kinds = ", ".join(sorted(_LIMITS_KINDS))
            problems.append(
                f"provider '{pid}': limits_kind '{provider.limits_kind}' "
                f"not in {{{kinds}}}"
            )
        if provider.verified and not provider.omp_provider_id:
            problems.append(
                f"provider '{pid}': verified=True but omp_provider_id is empty"
            )
        if provider.base_url:
            if not provider.base_url.startswith(("http://", "https://")):
                problems.append(
                    f"provider '{pid}': base_url must start with http:// or "
                    f"https:// (got '{provider.base_url}')"
                )
            if not provider.omp_models_api:
                problems.append(
                    f"provider '{pid}': base_url requires omp_models_api "
                    "(omp cannot discover this endpoint's models)"
                )
        if provider.omp_models_api and not provider.base_url:
            problems.append(f"provider '{pid}': omp_models_api requires a base_url")
        if provider.verified and not (provider.limits_url or provider.base_url):
            problems.append(
                f"provider '{pid}': verified=True but limits_url is empty"
            )
        omp_id = provider.omp_provider_id
        if omp_id and not _OMP_ID_RE.match(omp_id):
            problems.append(
                f"provider '{pid}': omp_provider_id '{omp_id}' "
                f"does not match {_OMP_ID_PATTERN}"
            )
        if provider.omp_env_var and not _ENV_RE.match(provider.omp_env_var):
            problems.append(
                f"provider '{pid}': omp_env_var '{provider.omp_env_var}' "
                f"does not match {_ENV_PATTERN}"
            )
        if provider.export_oauth_env_var and not _ENV_RE.match(
            provider.export_oauth_env_var
        ):
            problems.append(
                f"provider '{pid}': export_oauth_env_var "
                f"'{provider.export_oauth_env_var}' does not match {_ENV_PATTERN}"
            )
    return problems


def unverified() -> tuple[Provider, ...]:
    """Return every catalog entry whose facts are not yet confirmed.

    Returns:
        Providers with ``verified=False`` in catalog order; these carry
        best-known values and a warning note.
    """
    return tuple(provider for provider in CATALOG if not provider.verified)
