"""Tests for the static provider catalog (M2).

The catalog must mirror docs/providers.md exactly: 15 providers, fixed order,
verification flags confirmed against omp's provider roster (2026-10-10) and
live LAN LOCALAI probes (2026-11-18 through 2026-11-21). Validation rules are
exercised by tampering with copies of catalog entries (the shipped CATALOG is
frozen).
"""

import dataclasses

import pytest

from mar.providers import CATALOG, Provider, get, ids, unverified, validate

EXPECTED_IDS = (
    "cursor-grok",
    "codex",
    "claude",
    "cline",
    "opencode",
    "zai",
    "openrouter",
    "antigravity",
    "copilot",
    "jev",
    "gemini",
    "commandcode",
    "localai-deepseek",
    "localai-qwen",
    "localai-strata",
)

UNVERIFIED_IDS: set[str] = set()

VERIFIED_IDS = set(EXPECTED_IDS)

OMP_IDS = {
    "cursor-grok": "cursor",
    "codex": "openai-codex",
    "claude": "anthropic",
    "cline": "cline-pass",
    "opencode": "opencode-go",
    "zai": "zai",
    "openrouter": "openrouter",
    "antigravity": "google-antigravity",
    "copilot": "github-copilot",
    "localai-deepseek": "localai-deepseek",
    "localai-qwen": "localai-qwen",
    "localai-strata": "localai-strata",
}

ENV_VARS = {
    "cursor-grok": "CURSOR_ACCESS_TOKEN",
    "codex": "OPENAI_CODEX_OAUTH_TOKEN",
    "claude": "ANTHROPIC_API_KEY",
    "cline": "",
    "opencode": "",
    "zai": "",
    "openrouter": "",
    "antigravity": "",
    "copilot": "COPILOT_GITHUB_TOKEN",
    "jev": "TYPESAFE_API_KEY",
    "gemini": "GEMINI_API_KEY",
    "commandcode": "COMMAND_CODE_API_KEY",
    "localai-deepseek": "",
    "localai-qwen": "",
    "localai-strata": "",
}

OAUTH_ENV_VARS = {
    "cursor-grok": "CURSOR_ACCESS_TOKEN",
    "codex": "OPENAI_CODEX_OAUTH_TOKEN",
    "claude": "ANTHROPIC_OAUTH_TOKEN",
    "cline": "",
    "opencode": "",
    "zai": "",
    "openrouter": "",
    "antigravity": "",
    "copilot": "COPILOT_GITHUB_TOKEN",
    "jev": "",
    "gemini": "",
    "commandcode": "",
    "localai-deepseek": "",
    "localai-qwen": "",
    "localai-strata": "",
}

EXPORT_KEY_ENV_VARS = {
    "cursor-grok": "CURSOR_ACCESS_TOKEN",
    "codex": "",
    "claude": "ANTHROPIC_API_KEY",
    "cline": "CLINE_API_KEY",
    "opencode": "OPENCODE_API_KEY",
    "zai": "ZAI_API_KEY",
    "openrouter": "OPENROUTER_API_KEY",
    "antigravity": "",
    "copilot": "COPILOT_GITHUB_TOKEN",
    "jev": "TYPESAFE_API_KEY",
    "gemini": "GEMINI_API_KEY",
    "commandcode": "COMMAND_CODE_API_KEY",
    "localai-deepseek": "",
    "localai-qwen": "",
    "localai-strata": "",
}

URL_FIELDS = ("key_url", "limits_url", "signup_url")

# Keyless LOCALAI endpoints: catalog id -> OpenAI-compatible base URL.
LOCAL_ENDPOINTS = {
    "localai-deepseek": "http://deepseek.nj02.gurov.us/v1",
    "localai-qwen": "http://qwen.nj02.gurov.us/v1",
    "localai-strata": "http://strata.nj02.gurov.us/v1",
}

AUTH_METHODS = {pid: ("api_key",) for pid in EXPECTED_IDS}
AUTH_METHODS["localai-deepseek"] = ("none",)
AUTH_METHODS["localai-qwen"] = ("none",)
AUTH_METHODS["localai-strata"] = ("none",)


def test_ids_returns_exact_catalog_in_order():
    assert ids() == EXPECTED_IDS
    assert tuple(p.id for p in CATALOG) == EXPECTED_IDS
    assert len(CATALOG) == 15


def test_get_returns_matching_provider():
    zai = get("zai")
    assert isinstance(zai, Provider)
    assert zai.id == "zai"
    assert zai.verified is True
    assert zai.omp_provider_id == "zai"


def test_get_unknown_id_raises_key_error_listing_valid_ids():
    with pytest.raises(KeyError) as excinfo:
        get("does-not-exist")
    message = str(excinfo.value)
    assert "does-not-exist" in message
    for known in EXPECTED_IDS:
        assert known in message


@pytest.mark.parametrize("provider", CATALOG, ids=lambda p: p.id)
def test_every_url_field_is_https(provider):
    for field in URL_FIELDS:
        url = getattr(provider, field)
        assert not url or url.startswith("https://"), f"{provider.id}.{field} = {url!r}"


def test_validate_shipped_catalog_is_healthy():
    assert validate() == []


def test_unverified_is_empty_every_entry_confirmed():
    assert unverified() == ()
    assert all(p.verified for p in CATALOG)


def test_verified_are_all_fifteen_confirmed_providers():
    assert {p.id for p in CATALOG if p.verified} == VERIFIED_IDS


@pytest.mark.parametrize(("provider_id", "omp_id"), sorted(OMP_IDS.items()))
def test_omp_ids_match_official_roster(provider_id, omp_id):
    assert get(provider_id).omp_provider_id == omp_id


@pytest.mark.parametrize(("provider_id", "env_var"), sorted(ENV_VARS.items()))
def test_omp_env_vars_match_official_roster(provider_id, env_var):
    assert get(provider_id).omp_env_var == env_var


@pytest.mark.parametrize(("provider_id", "env_var"), sorted(OAUTH_ENV_VARS.items()))
def test_export_oauth_env_vars_match_official_roster(provider_id, env_var):
    assert get(provider_id).export_oauth_env_var == env_var


@pytest.mark.parametrize(("provider_id", "env_var"), sorted(EXPORT_KEY_ENV_VARS.items()))
def test_export_key_env_vars_match_official_roster(provider_id, env_var):
    assert get(provider_id).export_env_var == env_var


def test_limits_kind_api_providers_include_every_local_endpoint():
    api_providers = [p for p in CATALOG if p.limits_kind == "api"]
    assert [p.id for p in api_providers] == [
        "cline",
        "opencode",
        "openrouter",
        "gemini",
        "commandcode",
        "localai-deepseek",
        "localai-qwen",
        "localai-strata",
    ]
    manual = [p.id for p in CATALOG if p.limits_kind == "manual"]
    assert "gemini" not in manual


@pytest.mark.parametrize("provider", CATALOG, ids=lambda p: p.id)
def test_v1_defaults(provider):
    assert provider.auth_methods == AUTH_METHODS[provider.id]
    assert provider.default_model is None


@pytest.mark.parametrize(("provider_id", "base_url"), sorted(LOCAL_ENDPOINTS.items()))
def test_local_endpoint_base_urls(provider_id, base_url):
    assert get(provider_id).base_url == base_url


def test_only_local_endpoints_carry_a_base_url():
    assert [p.id for p in CATALOG if p.base_url] == list(LOCAL_ENDPOINTS)


@pytest.mark.parametrize("provider_id", list(LOCAL_ENDPOINTS))
def test_local_endpoints_are_keyless_with_no_web_pages(provider_id):
    provider = get(provider_id)
    assert provider.auth_methods == ("none",)
    assert provider.verified is True
    assert provider.omp_provider_id == provider_id
    assert provider.limits_kind == "api"
    assert (provider.key_url, provider.limits_url, provider.signup_url) == ("", "", "")
    assert provider.export_env_var == "" and provider.omp_env_var == ""
    assert provider.export_oauth_env_var == ""


@pytest.mark.parametrize("provider_id", list(LOCAL_ENDPOINTS))
def test_local_endpoints_declare_discovered_models_in_models_yml(provider_id):
    # omp cannot discover a bare llama.cpp endpoint's models, so MAR writes
    # a models.yml provider entry from the endpoint's /v1/models metadata.
    assert get(provider_id).omp_models_api == "openai-completions"


def test_only_local_endpoints_need_a_models_yml_declaration():
    assert [(p.id, p.omp_models_api) for p in CATALOG if p.omp_models_api] == [
        ("localai-deepseek", "openai-completions"),
        ("localai-qwen", "openai-completions"),
        ("localai-strata", "openai-completions"),
    ]


BASE = CATALOG[0]

TAMPER_CASES = [
    pytest.param(
        dataclasses.replace(BASE, id="codex"),
        "duplicate provider id 'codex'",
        id="duplicate-id",
    ),
    pytest.param(
        dataclasses.replace(BASE, id="Bad_Id"),
        "id 'Bad_Id' does not match",
        id="bad-id-shape",
    ),
    pytest.param(
        dataclasses.replace(BASE, key_url="http://insecure.example"),
        "key_url must start with https://",
        id="http-key-url",
    ),
    pytest.param(
        dataclasses.replace(BASE, limits_kind="psychic"),
        "limits_kind 'psychic' not in",
        id="bad-limits-kind",
    ),
    pytest.param(
        dataclasses.replace(BASE, verified=True, omp_provider_id=""),
        "verified=True but omp_provider_id is empty",
        id="verified-empty-omp-id",
    ),
    pytest.param(
        dataclasses.replace(BASE, verified=True, limits_url=""),
        "verified=True but limits_url is empty",
        id="verified-empty-limits-url",
    ),
    pytest.param(
        dataclasses.replace(BASE, omp_provider_id="Zai Main"),
        "omp_provider_id 'Zai Main' does not match",
        id="bad-omp-id-shape",
    ),
    pytest.param(
        dataclasses.replace(BASE, omp_env_var="not an env var"),
        "omp_env_var 'not an env var' does not match",
        id="bad-env-var-shape",
    ),
    pytest.param(
        dataclasses.replace(BASE, base_url="ftp://localhost:8080/v1"),
        "base_url must start with http:// or https://",
        id="bad-base-url-scheme",
    ),
    pytest.param(
        dataclasses.replace(BASE, base_url="http://localhost:8080/v1"),
        "base_url requires omp_models_api",
        id="base-url-without-declaration",
    ),
    pytest.param(
        dataclasses.replace(BASE, omp_models_api="openai-completions"),
        "omp_models_api requires a base_url",
        id="models-api-without-base-url",
    ),
]


@pytest.mark.parametrize(("broken", "expected"), TAMPER_CASES)
def test_validate_catches_each_tampered_rule(broken, expected):
    problems = validate(CATALOG + (broken,))
    assert any(expected in problem for problem in problems), problems


def test_validate_empty_catalog_is_healthy():
    assert validate(()) == []


def test_catalog_entries_are_frozen():
    with pytest.raises(dataclasses.FrozenInstanceError):
        CATALOG[0].id = "mutated"
