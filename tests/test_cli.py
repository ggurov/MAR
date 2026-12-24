"""Tests for the mar CLI: exit codes, masking, error mapping, real wiring."""

from __future__ import annotations

import io
import json
import re
import sqlite3

import pytest

from mar import cli, localai

FAKE_KEY = "sk-test-1234567890abcd"

QWEN_MODEL = "qwen3.8-flash-next-abliterated-iq3_s"


class _LocalAIResponse:
    """Minimal urlopen response for LOCALAI export tests."""

    def __init__(self, body: bytes) -> None:
        self._body = body

    def read(self) -> bytes:
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *args: object) -> bool:
        return False


def _localai_open():
    """Return a fake urlopen serving one Qwen model with a 1M window."""
    body = json.dumps(
        {
            "data": [
                {
                    "id": QWEN_MODEL,
                    "meta": {"n_ctx": 1048576},
                    "architecture": {"input_modalities": ["text"]},
                }
            ]
        }
    ).encode()
    return lambda request, timeout: _LocalAIResponse(body)


@pytest.fixture()
def reg_path(tmp_path):
    return tmp_path / "registry.json"


def run(reg_path, *argv):
    """Invoke main with --registry pointing at the temp registry."""
    return cli.main([*argv, "--registry", str(reg_path)])


def add_zai(reg_path, key=FAKE_KEY):
    return run(reg_path, "add", "zai", "--key", key)


class TestAdd:
    def test_add_persists_subscription_and_masks_key(self, reg_path, capsys):
        assert add_zai(reg_path) == 0
        data = json.loads(reg_path.read_text(encoding="utf-8"))
        assert data["version"] == 2
        assert data["subscriptions"][0]["provider"] == "zai"
        out = capsys.readouterr().out
        assert FAKE_KEY not in out
        assert "…" in out or "..." in out

    def test_add_unknown_provider_is_usage_error(self, reg_path, capsys):
        with pytest.raises(SystemExit) as exc:
            run(reg_path, "add", "not-a-provider", "--key", FAKE_KEY)
        assert exc.value.code == 2
        assert "openrouter" in capsys.readouterr().err  # valid ids listed

    @pytest.mark.parametrize("flag", ["--key-stdin"])
    def test_add_reads_key_from_stdin(self, reg_path, monkeypatch, capsys, flag):
        monkeypatch.setattr("sys.stdin", io.StringIO(FAKE_KEY + "\n"))
        assert run(reg_path, "add", "zai", flag) == 0
        assert reg_path.exists()
        out = capsys.readouterr().out
        assert FAKE_KEY not in out

    def test_add_api_key_requires_key(self, reg_path):
        assert run(reg_path, "add", "zai") == 1

    def test_add_keyless_provider_needs_no_key(self, reg_path, capsys):
        assert run(reg_path, "add", "localai-strata", "--default", QWEN_MODEL) == 0
        sub = json.loads(reg_path.read_text(encoding="utf-8"))["subscriptions"][0]
        assert (sub["provider"], sub["auth_method"], sub["key"]) == (
            "localai-strata",
            "none",
            None,
        )
        assert sub["default_model"] == QWEN_MODEL
        assert QWEN_MODEL in capsys.readouterr().out

    def test_add_keyless_provider_rejects_a_key(self, reg_path, capsys):
        assert run(reg_path, "add", "localai-strata", "--key", FAKE_KEY) == 2
        assert "keyless" in capsys.readouterr().err
        assert not reg_path.exists()

    def test_add_duplicate_fails(self, reg_path):
        assert add_zai(reg_path) == 0
        assert add_zai(reg_path) == 1

    def test_add_default_model_auto_appended(self, reg_path):
        assert run(reg_path, "add", "zai", "--key", FAKE_KEY, "--default", "glm-5.3-flash") == 0
        data = json.loads(reg_path.read_text(encoding="utf-8"))
        sub = data["subscriptions"][0]
        assert sub["default_model"] == "glm-5.3-flash"
        assert "glm-5.3-flash" in sub["models"]


class TestRemoveAndList:
    def test_remove_then_list_empty(self, reg_path, capsys):
        add_zai(reg_path)
        assert run(reg_path, "remove", "zai") == 0
        assert run(reg_path, "list") == 0
        assert "no subscriptions" in capsys.readouterr().out

    def test_remove_missing_is_error(self, reg_path):
        assert run(reg_path, "remove", "zai") == 1

    def test_list_json_masks_keys(self, reg_path, capsys):
        add_zai(reg_path)
        capsys.readouterr()  # flush add output
        assert run(reg_path, "list", "--json") == 0
        rows = json.loads(capsys.readouterr().out)
        assert rows[0]["provider"] == "zai"
        assert FAKE_KEY not in json.dumps(rows)
        assert rows[0]["key"] != FAKE_KEY


class TestLimits:
    def test_limits_manual_provider_prints_catalog_url(self, reg_path, capsys):
        assert run(reg_path, "limits", "codex") == 0
        out = capsys.readouterr().out
        assert "https://platform.openai.com/usage" in out

    def test_limits_unknown_registered_provider_api_kind_without_key(self, reg_path):
        # openrouter is api-kind; without a stored key it must fail cleanly
        assert run(reg_path, "limits", "openrouter") == 1

    def test_limits_api_provider_live_fetch(self, reg_path, monkeypatch, capsys):
        add_zai(reg_path)  # ensure registry non-empty
        run(reg_path, "add", "openrouter", "--key", "sk-or-fake-123456")

        class FakeResponse:
            status = 200

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def read(self):
                return json.dumps({"data": {"total_credits": 25.0, "total_usage": 5.25}}).encode()

        seen = {}

        def fake_open(req, timeout=10.0):
            seen["url"] = req.full_url
            seen["header"] = req.headers
            return FakeResponse()

        monkeypatch.setattr("mar.limits._open", fake_open)
        assert run(reg_path, "limits", "openrouter") == 0
        out = capsys.readouterr().out
        assert seen["url"] == "https://openrouter.ai/api/v1/credits"
        assert seen["header"]["Authorization"] == "Bearer sk-or-fake-123456"
        assert "$19.75 left" in out
        assert "Balance" in out
        assert "█" not in out  # OpenRouter is a balance, not a bounded quota

    def test_limits_no_active_subscriptions(self, reg_path):
        assert run(reg_path, "limits") == 1

    def test_limits_gemini_prints_liveness_note(self, reg_path, monkeypatch, capsys):
        run(reg_path, "add", "gemini", "--key", "AQ.gemini-fake-key-1234567890")
        capsys.readouterr()

        class FakeResponse:
            status = 200

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def read(self):
                return json.dumps({"models": [{"name": "models/gemini-3-flash"}]}).encode()

        monkeypatch.setattr("mar.limits._open", lambda request, timeout=10.0: FakeResponse())
        assert run(reg_path, "limits", "gemini") == 0
        out = capsys.readouterr().out
        assert "gemini (api):" in out
        assert "key alive: 1 models visible (1 gemini)" in out

    def test_limits_keyless_local_endpoint_probes_its_models_list(
        self, reg_path, monkeypatch, capsys
    ):
        run(reg_path, "add", "localai-deepseek", "--default", QWEN_MODEL)
        capsys.readouterr()
        seen = {}

        class FakeResponse:
            status = 200

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def read(self):
                return json.dumps(
                    {
                        "data": [
                            {
                                "id": QWEN_MODEL,
                                "meta": {"n_ctx": 1048576},
                                "architecture": {
                                    "input_modalities": ["text"],
                                    "output_modalities": ["text"],
                                },
                            }
                        ]
                    }
                ).encode()

        def fake_open(req, timeout=10.0):
            seen["url"] = req.full_url
            return FakeResponse()

        monkeypatch.setattr("mar.limits._open", fake_open)
        assert run(reg_path, "limits", "localai-deepseek") == 0
        out = capsys.readouterr().out
        assert seen["url"] == "http://deepseek.nj02.gurov.us/v1/models"
        assert "localai-deepseek (api):" in out
        assert f"up: 1 model \u00b7 {QWEN_MODEL}" in out
        assert "1048576 ctx" in out


class TestOmpSync:
    def test_omp_sync_writes_db_rows_and_env_vars(self, reg_path, tmp_path, capsys):
        agent_dir = tmp_path / "agent"
        run(reg_path, "add", "zai", "--key", FAKE_KEY)
        run(reg_path, "add", "cursor-grok", "--key", "crsr_fake_1234567890")
        code = run(reg_path, "omp-sync", "--agent-dir", str(agent_dir))
        assert code == 0
        out = capsys.readouterr().out
        assert "written: zai" in out
        assert "written: cursor" in out
        with sqlite3.connect(agent_dir / "agent.db") as conn:
            rows = conn.execute(
                "SELECT provider, credential_type, data FROM auth_credentials"
            ).fetchall()
        assert rows == [("zai", "api_key", '{"key":"' + FAKE_KEY + '"}')]
        env = (agent_dir / ".env").read_text(encoding="utf-8")
        assert env == "CURSOR_ACCESS_TOKEN=crsr_fake_1234567890\n"

    def test_omp_sync_sets_model_role(self, reg_path, tmp_path, capsys):
        agent_dir = tmp_path / "agent"
        run(reg_path, "add", "zai", "--key", FAKE_KEY)
        code = run(
            reg_path,
            "omp-sync",
            "--agent-dir",
            str(agent_dir),
            "--set-role",
            "default=zai/glm-5.3-flash",
        )
        assert code == 0
        import yaml

        config = yaml.safe_load((agent_dir / "config.yml").read_text(encoding="utf-8"))
        assert config["modelRoles"]["default"] == "zai/glm-5.3-flash"

    def test_omp_sync_bad_role_spec_is_usage_error(self, reg_path):
        run(reg_path, "add", "zai", "--key", FAKE_KEY)
        assert run(reg_path, "omp-sync", "--set-role", "defaultzai") == 2


class TestPrompt:
    def test_prompt_lists_providers_never_keys(self, reg_path, capsys):
        run(reg_path, "add", "zai", "--key", FAKE_KEY, "--default", "glm-5.3-flash")
        assert run(reg_path, "prompt") == 0
        out = capsys.readouterr().out
        assert "zai" in out
        assert "glm-5.3-flash" in out
        assert "mar export" in out
        assert FAKE_KEY not in out

    def test_prompt_empty_registry_is_error(self, reg_path):
        assert run(reg_path, "prompt") == 1

    def test_prompt_custom_file_appended(self, reg_path, tmp_path, capsys):
        custom = tmp_path / "custom.md"
        custom.write_text("install vim bindings", encoding="utf-8")
        run(reg_path, "add", "zai", "--key", FAKE_KEY)
        assert run(reg_path, "prompt", "--custom", str(custom)) == 0
        assert "install vim bindings" in capsys.readouterr().out

    def test_prompt_output_writes_file(self, reg_path, tmp_path):
        run(reg_path, "add", "zai", "--key", FAKE_KEY)
        out_path = tmp_path / "prompt.md"
        assert run(reg_path, "prompt", "--output", str(out_path)) == 0
        assert "zai" in out_path.read_text(encoding="utf-8")


@pytest.fixture(autouse=True)
def _isolate_agent_dir(tmp_path, monkeypatch):
    """Keep export/pull from reading the real machine's omp config."""
    monkeypatch.setattr(cli.omp, "default_agent_dir", lambda: tmp_path / "iso-agent")


class TestExport:
    def test_export_powershell_contains_all_keys(self, reg_path, capsys):
        run(reg_path, "add", "zai", "--key", "zai-key-1234567890")
        run(reg_path, "add", "cursor-grok", "--key", "cursor-key-1234567890")
        capsys.readouterr()
        assert run(reg_path, "export") == 0
        captured = capsys.readouterr()
        out = captured.out
        assert out.startswith(cli._EXPORT_BEGIN + "\n")
        assert cli._EXPORT_END in out
        assert "#" not in out.replace(cli._EXPORT_BEGIN, "").replace(cli._EXPORT_END, "")
        assert "ZAI_API_KEY=zai-key-1234567890" in out
        assert "CURSOR_ACCESS_TOKEN=cursor-key-1234567890" in out
        assert "@'" in out and "Set-Content" in out
        assert "$env:USERPROFILE\\.omp\\agent\\.env" in out
        assert "omp usage" in captured.err

    def test_export_bash_heredoc(self, reg_path, capsys):
        run(reg_path, "add", "openrouter", "--key", "or-key-123456789012")
        capsys.readouterr()
        assert run(reg_path, "export", "--shell", "bash") == 0
        out = capsys.readouterr().out
        assert "<<'MAR_EOF'" in out
        assert "OPENROUTER_API_KEY=or-key-123456789012" in out

    def test_export_declares_localai_endpoints(self, reg_path, monkeypatch, capsys):
        run(reg_path, "add", "localai-deepseek", "--default", QWEN_MODEL)
        run(reg_path, "add", "localai-qwen", "--default", QWEN_MODEL)
        capsys.readouterr()
        monkeypatch.setattr(localai, "_open", _localai_open())
        assert run(reg_path, "export", "--shell", "bash") == 0
        captured = capsys.readouterr()
        out = captured.out
        assert "models.yml" in out
        assert "localai-deepseek:" in out and "localai-qwen:" in out
        assert "baseUrl: http://deepseek.nj02.gurov.us/v1" in out
        assert "baseUrl: http://qwen.nj02.gurov.us/v1" in out
        assert f"{QWEN_MODEL} \u2014 deepseek.nj02.gurov.us" in out
        assert f"{QWEN_MODEL} \u2014 qwen.nj02.gurov.us" in out
        assert "contextWindow: 1048576" in out
        assert "models.yml declares" in captured.err

    def test_export_localai_only_needs_no_keys(self, reg_path, monkeypatch, capsys):
        run(reg_path, "add", "localai-qwen", "--default", QWEN_MODEL)
        capsys.readouterr()
        monkeypatch.setattr(localai, "_open", _localai_open())
        assert run(reg_path, "export", "--shell", "bash") == 0
        assert "models.yml" in capsys.readouterr().out

    def test_export_omits_models_yml_without_a_declared_endpoint(self, reg_path, capsys):
        run(reg_path, "add", "zai", "--key", "zai-key-1234567890")
        capsys.readouterr()
        assert run(reg_path, "export", "--shell", "bash") == 0
        assert "models.yml" not in capsys.readouterr().out

    def test_export_redact_keeps_localai_endpoint_plain(
        self, reg_path, monkeypatch, capsys
    ):
        run(reg_path, "add", "localai-qwen", "--default", QWEN_MODEL)
        run(reg_path, "add", "zai", "--key", "zai-key-1234567890")
        capsys.readouterr()
        monkeypatch.setattr(localai, "_open", _localai_open())
        assert run(reg_path, "export", "--redact", "--shell", "bash") == 0
        out = capsys.readouterr().out
        assert "baseUrl: http://qwen.nj02.gurov.us/v1" in out
        assert "zai-key-1234567890" not in out
        assert "ZAI_API_KEY=zai-...7890" in out

    def test_export_renders_the_same_localai_datasources_for_both_shells(
        self, reg_path, monkeypatch, capsys
    ):
        # The Windows (PowerShell) and Linux (bash) pastables must declare the
        # same providers from the same live endpoints.
        run(reg_path, "add", "localai-deepseek", "--default", QWEN_MODEL)
        run(reg_path, "add", "localai-qwen", "--default", QWEN_MODEL)
        capsys.readouterr()
        monkeypatch.setattr(localai, "_open", _localai_open())
        payloads = {}
        for shell in ("bash", "powershell"):
            assert run(reg_path, "export", "--shell", shell) == 0
            payloads[shell] = capsys.readouterr()
        blocks = {}
        for shell, captured in payloads.items():
            assert "models.yml declares" in captured.err, shell
            yaml_block = captured.out.split("providers:\n", 1)[1]
            yaml_block = yaml_block.split("MAR_MODELS_EOF", 1)[0]
            yaml_block = yaml_block.split("'@", 1)[0]
            blocks[shell] = yaml_block
        assert "localai-deepseek:" in blocks["powershell"]
        assert "localai-qwen:" in blocks["powershell"]
        assert blocks["bash"] == blocks["powershell"]

    def test_export_skips_oauth_and_unknown_and_envless(self, reg_path, capsys):
        run(reg_path, "add", "zai", "--key", "zai-key-1234567890")
        # hand-edit registry to hold an oauth sub and an unknown provider
        data = json.loads(reg_path.read_text(encoding="utf-8"))
        data["subscriptions"].append(
            {
                "provider": "claude",
                "auth_method": "oauth",
                "key": None,
                "models": [],
                "default_model": None,
                "added_at": "2026-10-10T00:00:00+00:00",
                "status": "active",
                "notes": "",
            }
        )
        data["subscriptions"].append(
            {
                "provider": "ghost-labs",
                "auth_method": "api_key",
                "key": "ghost-key-1234567890",
                "models": [],
                "default_model": None,
                "added_at": "2026-10-10T00:00:00+00:00",
                "status": "active",
                "notes": "",
            }
        )
        reg_path.write_text(json.dumps(data), encoding="utf-8")
        capsys.readouterr()
        assert run(reg_path, "export") == 0
        captured = capsys.readouterr()
        out = captured.out
        err = captured.err
        assert "ANTHROPIC_API_KEY" not in out
        assert "ghost-key" not in out
        assert "oauth token missing; run mar pull" in err
        assert "unknown provider" in err
        assert "skipped" in err


    def test_export_cursor_oauth_token(self, reg_path, capsys):
        run(
            reg_path,
            "add",
            "cursor-grok",
            "--method",
            "oauth",
            "--key",
            "cursor-oauth-token-1234567890",
        )
        capsys.readouterr()
        assert run(reg_path, "export", "--shell", "bash") == 0
        captured = capsys.readouterr()
        assert "CURSOR_ACCESS_TOKEN=cursor-oauth-token-1234567890" in captured.out
        assert "includes OAuth tokens" in captured.err

    def test_export_accepts_original_account_pin_for_oauth(self, reg_path, capsys):
        run(
            reg_path,
            "add",
            "cursor-grok",
            "--method",
            "oauth",
            "--key",
            "cursor-oauth-token-1234567890",
        )
        capsys.readouterr()
        assert run(reg_path, "export", "--account", "cursor-grok=original") == 0
        assert "CURSOR_ACCESS_TOKEN=cursor-oauth-token-1234567890" in capsys.readouterr().out

    def test_export_antigravity_envless_note(self, reg_path, capsys):
        run(reg_path, "add", "zai", "--key", "zai-key-1234567890")
        run(reg_path, "add", "antigravity", "--key", "ag-key-123456789012")
        capsys.readouterr()
        assert run(reg_path, "export") == 0
        captured = capsys.readouterr()
        assert "no env route" in captured.err
        assert "/login google-antigravity" in captured.err
        assert "ag-key-123456789012" not in captured.out  # unexportable key never prints

    def test_export_empty_registry_is_error(self, reg_path):
        assert run(reg_path, "export") == 1

    def test_export_sets_model_roles_from_agent_config(self, reg_path, tmp_path, capsys):
        agent_dir = tmp_path / "iso-agent"
        agent_dir.mkdir()
        (agent_dir / "config.yml").write_text(
            "modelRoles:\n  judge: typesafe/jev-latest\n  default: zai/glm-5.3-flash:max\n",
            encoding="utf-8",
        )
        run(reg_path, "add", "zai", "--key", "zai-key-1234567890")
        capsys.readouterr()
        assert run(reg_path, "export") == 0
        captured = capsys.readouterr()
        out = captured.out
        assert "modelRoles:" in out
        assert "  judge: typesafe/jev-latest" in out
        assert "  default: zai/glm-5.3-flash:max" in out
        assert "Select-String" in out  # idempotent guard for existing configs
        assert "role-set for judge, default" in captured.err
        # paste-safety: interactive PowerShell runs line-by-line; no statement
        # may continue onto a following line (a bare `else` breaks paste).
        assert re.search(r"(?m)^\s*else\b", out) is None
        for line in out.splitlines():
            if line.startswith("if ("):
                # One-line ifs close on the same line; the version branch
                # opens a block with `{` and closes it on its own `}` line.
                assert line.rstrip().endswith(("}", "{")), (
                    f"dangling if-block line: {line!r}"
                )

    def test_export_roles_bash_variant(self, reg_path, tmp_path, capsys):
        agent_dir = tmp_path / "iso-agent"
        agent_dir.mkdir()
        (agent_dir / "config.yml").write_text(
            "modelRoles:\n  judge: typesafe/jev-latest\n", encoding="utf-8"
        )
        run(reg_path, "add", "zai", "--key", "zai-key-1234567890")
        capsys.readouterr()
        assert run(reg_path, "export", "--shell", "bash") == 0
        out = capsys.readouterr().out
        assert "grep -q '^modelRoles:'" in out
        assert "judge: typesafe/jev-latest" in out

    def test_export_without_roles_has_no_role_block(self, reg_path, capsys):
        run(reg_path, "add", "zai", "--key", "zai-key-1234567890")
        capsys.readouterr()
        assert run(reg_path, "export") == 0
        out = capsys.readouterr().out
        assert "modelRoles" not in out
        assert "role-set" not in capsys.readouterr().err

    def test_export_carries_local_env_overrides_but_not_credentials(
        self, reg_path, tmp_path, capsys
    ):
        agent_dir = tmp_path / "iso-agent"
        agent_dir.mkdir()
        (agent_dir / ".env").write_text(
            "OLLAMA_BASE_URL=http://192.168.1.242:1234/v1\n"
            "OPENROUTER_API_KEY=stale-local-key-123456789\n"
            "# comment\n"
            "export ZAI_API_KEY=stale-zai-123456789012\n",
            encoding="utf-8",
        )
        run(reg_path, "add", "zai", "--key", "zai-key-1234567890")
        capsys.readouterr()
        assert run(reg_path, "export") == 0
        captured = capsys.readouterr()
        out = captured.out
        assert "OLLAMA_BASE_URL=http://192.168.1.242:1234/v1" in out
        assert "stale-local-key" not in out  # provider vars never pass through
        assert "stale-zai" not in out
        assert "ZAI_API_KEY=zai-key-1234567890" in out  # registry is authoritative
        assert "carried local env override(s): OLLAMA_BASE_URL" in captured.err

    def test_export_bash_carries_edit_standard_statusline_and_path(
        self, reg_path, tmp_path, capsys
    ):
        agent_dir = tmp_path / "iso-agent"
        agent_dir.mkdir()
        (agent_dir / "config.yml").write_text(
            "modelRoles:\n  judge: typesafe/jev-latest\n"
            "statusLine:\n  preset: custom\n"
            "  leftSegments: [vim, hostname, model]\n"
            "  rightSegments: [token_total]\n",
            encoding="utf-8",
        )
        run(reg_path, "add", "zai", "--key", "zai-key-1234567890")
        capsys.readouterr()
        assert run(reg_path, "export", "--shell", "bash") == 0
        captured = capsys.readouterr()
        out = captured.out
        assert "omp config set edit.mode hashline" in out
        assert 'omp config set edit.modelVariants \'{"deepseek":"hashline"}\'' in out
        assert "omp config set statusLine.preset custom" in out
        assert (
            'omp config set statusLine.leftSegments'
            ' \'["vim","hostname","mode","path","git","pr"]\'' in out
        )
        assert (
            'omp config set statusLine.rightSegments'
            ' \'["session_name","token_total","cost","context_pct"]\'' in out
        )
        assert (
            "cat > ~/.omp/agent/extensions/mar-statusline.js"
            " <<'MAR_STATUSLINE_EOF'" in out
        )
        assert "aboveEditor" in out  # extension renders the provider/id line
        assert 'case ":$PATH:"' in out  # live PATH for the paste session
        assert "grep -qs" in out and ".bashrc" in out  # persistent PATH fix
        assert "hashline" in captured.err
        assert "omp config set tools.approvalMode yolo" in out
        assert "omp config set task.agentAdvisor '{\"task\":\"off\"}'" in out
        assert "omp config set hideThinkingBlock true" in out
        assert "omp config set memory.backend hindsight" in out
        assert (
            "omp config set hindsight.apiUrl http://hub.nj02.gurov.us:8888" in out
        )
        assert "omp config set composer.tokenRate true" in out
        assert (
            "omp config set searxng.endpoint http://search.nj02.gurov.us" in out
        )
        assert "web search" in captured.err
        assert "thinking blocks hidden" in captured.err
        assert "advisor engagement is pinned OFF" in captured.err
        assert "approval pinned to yolo" in captured.err
        assert "run /vibe in the omp session" in captured.err
        assert "routing follows modelRoles.task" in captured.err
        assert "statusLine standardized" in captured.err
        assert "global memory" in captured.err
        assert "generation rate display" in captured.err

    def test_export_powershell_settings_skip_bashrc_fix(self, reg_path, tmp_path, capsys):
        agent_dir = tmp_path / "iso-agent"
        agent_dir.mkdir()
        (agent_dir / "config.yml").write_text(
            "statusLine:\n  preset: custom\n  leftSegments: [vim, hostname]\n",
            encoding="utf-8",
        )
        run(reg_path, "add", "zai", "--key", "zai-key-1234567890")
        capsys.readouterr()
        assert run(reg_path, "export") == 0
        captured = capsys.readouterr()
        out = captured.out
        assert "omp config set edit.mode hashline" in out
        assert (
            'omp --% config set edit.modelVariants "{\\"deepseek\\":\\"hashline\\"}"'
            in out
        )
        assert (
            'omp --% config set statusLine.leftSegments'
            ' "[\\"vim\\",\\"hostname\\",\\"mode\\",\\"path\\",\\"git\\",\\"pr\\"]"'
            in out
        )
        assert "omp config set tools.approvalMode yolo" in out
        assert 'omp --% config set task.agentAdvisor "{\\"task\\":\\"off\\"}"' in out
        assert "omp config set hideThinkingBlock true" in out
        assert "omp config set memory.backend hindsight" in out
        assert (
            "omp config set hindsight.apiUrl http://hub.nj02.gurov.us:8888" in out
        )
        assert "omp config set composer.tokenRate true" in out
        assert (
            "omp config set searxng.endpoint http://search.nj02.gurov.us" in out
        )
        assert "advisor engagement is pinned OFF" in captured.err
        assert "global memory" in captured.err
        assert (
            'Set-Content "$env:USERPROFILE\\.omp\\agent\\extensions\\mar-statusline.js"'
            in out
        )
        assert ".bashrc" not in out

    def test_export_memory_off_emits_no_memory(self, reg_path, capsys):
        run(reg_path, "add", "zai", "--key", "zai-key-1234567890")
        capsys.readouterr()
        assert run(reg_path, "export", "--shell", "bash", "--memory", "off") == 0
        out = capsys.readouterr().out
        assert "omp config set memory.backend off" in out
        assert "hindsight" not in out

    def test_export_memory_url_override(self, reg_path, capsys):
        run(reg_path, "add", "zai", "--key", "zai-key-1234567890")
        capsys.readouterr()
        assert (
            run(
                reg_path,
                "export",
                "--shell",
                "bash",
                "--memory-url",
                "http://mem.example:9999",
            )
            == 0
        )
        out = capsys.readouterr().out
        assert "omp config set hindsight.apiUrl http://mem.example:9999" in out

    def test_export_powershell_json_args_pick_legacy_or_standard(
        self, reg_path, tmp_path, capsys
    ):
        """PS 5.1-7.2 need ``--%``; PS 7.3+ needs the plain string form."""
        agent_dir = tmp_path / "iso-agent"
        agent_dir.mkdir()
        (agent_dir / "config.yml").write_text(
            "statusLine:\n"
            "  leftSegments: [vim, hostname]\n"
            "  rightSegments: [token_total, cost]\n",
            encoding="utf-8",
        )
        run(reg_path, "add", "zai", "--key", "zai-key-1234567890")
        capsys.readouterr()
        assert run(reg_path, "export") == 0
        out = capsys.readouterr().out
        legacy = (
            'omp --% config set edit.modelVariants "{\\"deepseek\\":\\"hashline\\"}"'
        )
        modern = "omp config set edit.modelVariants '{\"deepseek\":\"hashline\"}'"
        assert "$marNap = Get-Variable PSNativeCommandArgumentPassing" in out
        assert "if ($PSVersionTable.PSVersion.Major -lt 6 -or $null -eq $marNap" in out
        assert "} else {" in out
        assert out.index(legacy) < out.index("} else {") < out.index(modern)
        assert (
            'omp --% config set task.agentAdvisor "{\\"task\\":\\"off\\"}"' in out
        )
        left_json = (
            '"[\\"vim\\",\\"hostname\\",\\"mode\\",\\"path\\",\\"git\\",\\"pr\\"]"'
        )
        right_json = (
            '"[\\"session_name\\",\\"token_total\\",\\"cost\\",\\"context_pct\\"]"'
        )
        assert f"omp --% config set statusLine.leftSegments {left_json}" in out
        assert f"omp --% config set statusLine.rightSegments {right_json}" in out
        assert "omp config set task.agentAdvisor '{\"task\":\"off\"}'" in out
        assert (
            "omp config set statusLine.leftSegments"
            " '[\"vim\",\"hostname\",\"mode\",\"path\",\"git\",\"pr\"]'" in out
        )
        assert (
            "omp config set statusLine.rightSegments"
            " '[\"session_name\",\"token_total\",\"cost\",\"context_pct\"]'" in out
        )

    def test_export_standardizes_statusline_without_local_config(self, reg_path, capsys):
        run(reg_path, "add", "zai", "--key", "zai-key-1234567890")
        capsys.readouterr()
        assert run(reg_path, "export", "--shell", "bash") == 0
        captured = capsys.readouterr()
        assert "omp config set edit.mode hashline" in captured.out  # policy always carried
        assert "omp config set statusLine.preset custom" in captured.out
        assert "mar-statusline.js" in captured.out
        assert "statusLine standardized" in captured.err

    def test_export_ships_strict_edit_mode_env(self, reg_path, tmp_path, capsys):
        agent_dir = tmp_path / "iso-agent"
        agent_dir.mkdir()
        run(reg_path, "add", "zai", "--key", "zai-key-1234567890")
        capsys.readouterr()
        assert run(reg_path, "export") == 0
        captured = capsys.readouterr()
        assert "PI_STRICT_EDIT_MODE=1" in captured.out  # inside the .env block
        assert "strict" in captured.err
        assert run(reg_path, "export", "--shell", "bash") == 0
        out = capsys.readouterr().out
        assert "PI_STRICT_EDIT_MODE=1" in out

    def test_export_output_writes_file(self, reg_path, tmp_path):
        run(reg_path, "add", "zai", "--key", "zai-key-1234567890")
        out_path = tmp_path / "pastable.ps1"
        assert run(reg_path, "export", "--output", str(out_path)) == 0
        assert "ZAI_API_KEY=zai-key-1234567890" in out_path.read_text(encoding="utf-8")


class TestPull:
    @pytest.fixture()
    def agent_db(self, tmp_path):
        """omp agent dir with the live schema, one oauth + one api_key row."""
        import sqlite3

        from mar.omp import upsert_credential

        agent_dir = tmp_path / "agent"
        agent_dir.mkdir()
        conn = sqlite3.connect(agent_dir / "agent.db")
        conn.execute(
            "CREATE TABLE auth_credentials ("
            "id INTEGER PRIMARY KEY AUTOINCREMENT, provider TEXT NOT NULL, "
            "credential_type TEXT NOT NULL, data TEXT NOT NULL, "
            "disabled_cause TEXT DEFAULT NULL, identity_key TEXT DEFAULT NULL, "
            "created_at INTEGER NOT NULL DEFAULT 0, updated_at INTEGER NOT NULL DEFAULT 0)"
        )
        conn.execute(
            "INSERT INTO auth_credentials (provider, credential_type, data) VALUES (?, ?, ?)",
            (
                "anthropic",
                "oauth",
                json.dumps(
                    {
                        "access": "anthropic-access-token-123",
                        "refresh": "anthropic-refresh-token-123",
                        "expires": 1791660887205,
                        "authorizedAt": 1791632387205,
                        "email": "user@example.com",
                        "accountId": "acct-1",
                        "orgId": "org-1",
                        "orgName": "example org",
                    }
                ),
            ),
        )
        conn.execute(
            "INSERT INTO auth_credentials (provider, credential_type, data) VALUES (?, ?, ?)",
            ("mystery-provider", "oauth", json.dumps({"access": "mystery-token-12345"})),
        )
        conn.commit()
        conn.close()
        upsert_credential(agent_dir, "zai", "zai-db-key-123456789")
        return agent_dir

    def test_pull_adopts_oauth_rows_into_registry(self, reg_path, agent_db, capsys):
        assert run(reg_path, "pull", "--agent-dir", str(agent_db)) == 0
        data = json.loads(reg_path.read_text(encoding="utf-8"))
        subs = {s["provider"]: s for s in data["subscriptions"]}
        assert subs["claude"]["auth_method"] == "oauth"
        assert subs["claude"]["key"] == "anthropic-access-token-123"
        assert subs["claude"]["expires_at_ms"] == 1791660887205
        assert "expires 2026-10-10T19:34Z" in subs["claude"]["notes"]
        assert "user@example.com" in subs["claude"]["notes"]
        out = capsys.readouterr().out
        assert "pulled: claude (anthropic)" in out

    def test_pull_skips_unknown_omp_provider_and_api_rows(self, reg_path, agent_db, capsys):
        assert run(reg_path, "pull", "--agent-dir", str(agent_db)) == 0
        data = json.loads(reg_path.read_text(encoding="utf-8"))
        subs = {s["provider"]: s for s in data["subscriptions"]}
        assert "zai" not in subs  # api_key rows are not adopted
        err = capsys.readouterr().err
        assert "mystery-provider" in err

    def test_pull_replaces_instead_of_duplicating(self, reg_path, agent_db):
        run(reg_path, "pull", "--agent-dir", str(agent_db))
        assert run(reg_path, "pull", "--agent-dir", str(agent_db)) == 0
        data = json.loads(reg_path.read_text(encoding="utf-8"))
        assert [s["provider"] for s in data["subscriptions"]].count("claude") == 1

    def test_pull_preserves_models_on_existing_sub(self, reg_path, agent_db):
        run(
            reg_path,
            "add",
            "claude",
            "--key",
            "claude-key-12345678901",
            "--default",
            "claude-haiku",
        )
        assert run(reg_path, "pull", "--agent-dir", str(agent_db)) == 0
        data = json.loads(reg_path.read_text(encoding="utf-8"))
        sub = next(s for s in data["subscriptions"] if s["provider"] == "claude")
        assert sub["default_model"] == "claude-haiku"
        assert sub["auth_method"] == "oauth"

    def test_pull_with_no_oauth_rows_is_error(self, reg_path, tmp_path):
        empty = tmp_path / "empty-agent"
        empty.mkdir()
        assert run(reg_path, "pull", "--agent-dir", str(empty)) == 1

    @pytest.fixture()
    def env_agent(self, tmp_path):
        """omp agent dir configured the way this machine is: credentials in .env."""
        agent_dir = tmp_path / "env-agent"
        agent_dir.mkdir()
        (agent_dir / ".env").write_text(
            "ANTHROPIC_OAUTH_TOKEN=anthropic-env-token-123\n"
            "OPENAI_CODEX_OAUTH_TOKEN=codex-env-token-123\n"
            "ZAI_API_KEY=zai-env-key-1234567890\n"
            "CLINE_API_KEY=cline-env-key-1234567890\n"
            "PI_STRICT_EDIT_MODE=1\n",
            encoding="utf-8",
        )
        return agent_dir

    def test_pull_adopts_env_credentials(self, reg_path, env_agent, capsys):
        assert run(reg_path, "pull", "--agent-dir", str(env_agent)) == 0
        data = json.loads(reg_path.read_text(encoding="utf-8"))
        subs = {s["provider"]: s for s in data["subscriptions"]}
        assert subs["claude"]["auth_method"] == "oauth"
        assert subs["claude"]["key"] == "anthropic-env-token-123"
        assert "ANTHROPIC_OAUTH_TOKEN" in subs["claude"]["notes"]
        assert subs["codex"]["auth_method"] == "oauth"
        assert subs["codex"]["key"] == "codex-env-token-123"
        assert subs["zai"]["auth_method"] == "api_key"
        assert subs["zai"]["key"] == "zai-env-key-1234567890"
        assert "ZAI_API_KEY" in subs["zai"]["notes"]
        assert subs["cline"]["auth_method"] == "api_key"
        assert "PI_STRICT_EDIT_MODE" not in json.dumps(data)
        out = capsys.readouterr().out
        assert "pulled: claude (.env ANTHROPIC_OAUTH_TOKEN)" in out
        assert "pulled: zai (.env ZAI_API_KEY)" in out

    def test_pull_agent_db_oauth_wins_over_env(self, reg_path, agent_db, capsys):
        (agent_db / ".env").write_text(
            "ANTHROPIC_OAUTH_TOKEN=env-shadow-token-123\n"
            "GEMINI_API_KEY=gemini-env-key-1234567890\n",
            encoding="utf-8",
        )
        assert run(reg_path, "pull", "--agent-dir", str(agent_db)) == 0
        data = json.loads(reg_path.read_text(encoding="utf-8"))
        subs = {s["provider"]: s for s in data["subscriptions"]}
        assert subs["claude"]["key"] == "anthropic-access-token-123"
        assert subs["claude"]["expires_at_ms"] == 1791660887205
        assert subs["gemini"]["key"] == "gemini-env-key-1234567890"

    def test_pull_env_preserves_models_on_existing_sub(self, reg_path, env_agent):
        run(reg_path, "add", "zai", "--key", "old-key-1234567890", "--default", "glm-4.7")
        assert run(reg_path, "pull", "--agent-dir", str(env_agent)) == 0
        data = json.loads(reg_path.read_text(encoding="utf-8"))
        sub = next(s for s in data["subscriptions"] if s["provider"] == "zai")
        assert sub["key"] == "zai-env-key-1234567890"
        assert sub["default_model"] == "glm-4.7"
        assert sub["models"] == ["glm-4.7"]

    @pytest.fixture()
    def account_env_agent(self, tmp_path):
        """omp .env as mar export writes it for a multi-account provider:
        only the selected account's key, under the provider env var."""
        agent_dir = tmp_path / "account-agent"
        agent_dir.mkdir()
        (agent_dir / ".env").write_text(
            "COMMAND_CODE_API_KEY=goat-key-1234567890\n", encoding="utf-8"
        )
        return agent_dir

    def setup_commandcode_accounts(self, reg_path):
        """Registry with a primary key plus the selected gurovgoat2 account."""
        run(reg_path, "add", "commandcode", "--key", "orig-key-1234567890")
        run(
            reg_path,
            "account",
            "add",
            "commandcode",
            "gurovgoat2",
            "--key",
            "goat-key-1234567890",
        )
        run(reg_path, "account", "select", "commandcode", "gurovgoat2")

    def commandcode_sub(self, reg_path):
        data = json.loads(reg_path.read_text(encoding="utf-8"))
        return next(
            s for s in data["subscriptions"] if s["provider"] == "commandcode"
        )

    def test_pull_env_keeps_primary_key_when_env_holds_selected_account(
        self, reg_path, account_env_agent
    ):
        """mar pull must not copy the served account key into the primary slot.

        Duplicate keys collapse in tokenpool routing, so both accounts would
        show one billing account's usage.
        """
        self.setup_commandcode_accounts(reg_path)
        assert run(reg_path, "pull", "--agent-dir", str(account_env_agent)) == 0
        sub = self.commandcode_sub(reg_path)
        assert sub["key"] == "orig-key-1234567890"
        assert sub["selected_account"] == "gurovgoat2"
        assert [a["key"] for a in sub["accounts"]] == ["goat-key-1234567890"]

    def test_pull_env_rotates_only_the_selected_account(
        self, reg_path, account_env_agent
    ):
        """A changed env key under a selected account is that account's rotation."""
        self.setup_commandcode_accounts(reg_path)
        (account_env_agent / ".env").write_text(
            "COMMAND_CODE_API_KEY=goat-key-rotated-9876\n", encoding="utf-8"
        )
        assert run(reg_path, "pull", "--agent-dir", str(account_env_agent)) == 0
        sub = self.commandcode_sub(reg_path)
        assert sub["key"] == "orig-key-1234567890"
        assert [a["key"] for a in sub["accounts"]] == ["goat-key-rotated-9876"]

    def test_pull_env_stale_account_key_never_overwrites_primary(
        self, reg_path, account_env_agent
    ):
        """With 'original' selected, a stale alternate key is not a rotation."""
        self.setup_commandcode_accounts(reg_path)
        run(reg_path, "account", "select", "commandcode", "original")
        assert run(reg_path, "pull", "--agent-dir", str(account_env_agent)) == 0
        sub = self.commandcode_sub(reg_path)
        assert sub["key"] == "orig-key-1234567890"
        assert [a["key"] for a in sub["accounts"]] == ["goat-key-1234567890"]

    def test_pull_no_credentials_names_both_sources(self, reg_path, tmp_path, capsys):
        empty = tmp_path / "empty-agent"
        empty.mkdir()
        assert run(reg_path, "pull", "--agent-dir", str(empty)) == 1
        err = capsys.readouterr().err
        assert "agent.db" in err and ".env" in err


class TestExportOauth:
    def test_export_includes_oauth_tokens_with_warning(self, reg_path, capsys):
        run(reg_path, "add", "zai", "--key", "zai-key-1234567890")
        # hand-edit registry to hold an oauth claude sub (as mar pull writes it)
        data = json.loads(reg_path.read_text(encoding="utf-8"))
        data["subscriptions"].append(
            {
                "provider": "claude",
                "auth_method": "oauth",
                "key": "anthropic-access-token-123",
                "models": [],
                "default_model": None,
                "added_at": "2026-10-10T00:00:00+00:00",
                "status": "active",
                "notes": "oauth via mar pull",
            }
        )
        reg_path.write_text(json.dumps(data), encoding="utf-8")
        capsys.readouterr()
        assert run(reg_path, "export") == 0
        captured = capsys.readouterr()
        out = captured.out
        assert "ANTHROPIC_OAUTH_TOKEN=anthropic-access-token-123" in out
        assert "ZAI_API_KEY=zai-key-1234567890" in out
        assert "they EXPIRE" in captured.err

    def test_export_warns_on_expired_or_dying_oauth_token(self, reg_path, capsys):
        import time

        now_ms = int(time.time() * 1000)
        run(reg_path, "add", "zai", "--key", "zai-key-1234567890")
        data = json.loads(reg_path.read_text(encoding="utf-8"))
        base = {
            "auth_method": "oauth",
            "key": "anthropic-access-token-123",
            "models": [],
            "default_model": None,
            "added_at": "2026-10-10T00:00:00+00:00",
            "status": "active",
            "notes": "oauth via mar pull",
        }
        data["subscriptions"].append(
            {"provider": "claude", **base, "expires_at_ms": now_ms - 60_000}
        )
        data["subscriptions"].append(
            {
                "provider": "codex",
                **base,
                "key": "codex-token-12345678",
                "expires_at_ms": now_ms + 30 * 60_000,
            }
        )
        reg_path.write_text(json.dumps(data), encoding="utf-8")
        capsys.readouterr()
        assert run(reg_path, "export") == 0
        captured = capsys.readouterr()
        assert "claude: token ALREADY EXPIRED" in captured.err
        assert "codex: token expires in" in captured.err

    def test_export_oauth_without_route_notes_login(self, reg_path, capsys):
        run(reg_path, "add", "zai", "--key", "zai-key-1234567890")
        data = json.loads(reg_path.read_text(encoding="utf-8"))
        data["subscriptions"].append(
            {
                "provider": "antigravity",
                "auth_method": "oauth",
                "key": "antigravity-access-token-123456",
                "models": [],
                "default_model": None,
                "added_at": "2026-10-10T00:00:00+00:00",
                "status": "active",
                "notes": "",
            }
        )
        reg_path.write_text(json.dumps(data), encoding="utf-8")
        capsys.readouterr()
        assert run(reg_path, "export") == 0
        captured = capsys.readouterr()
        assert "no oauth env route" in captured.err
        assert "/login google-antigravity" in captured.err
        assert "antigravity-access-token-123456" not in captured.out  # unexportable key never prints


class TestTopLevel:
    def test_version_flag(self, capsys):
        assert cli.main(["--version"]) == 0
        assert "mar " in capsys.readouterr().out

    def test_no_subcommand_is_usage_error(self):
        with pytest.raises(SystemExit) as exc:
            cli.main([])
        assert exc.value.code == 2

    def test_unknown_subcommand_is_usage_error(self):
        with pytest.raises(SystemExit) as exc:
            cli.main(["frobnicate"])
        assert exc.value.code == 2


class TestRotate:
    def test_rotate_replaces_key_preserving_fields(self, reg_path, capsys):
        assert (
            run(
                reg_path,
                "add",
                "zai",
                "--key",
                FAKE_KEY,
                "--model",
                "glm-4.7",
                "--default",
                "glm-4.7",
                "--notes",
                "primary",
            )
            == 0
        )
        capsys.readouterr()
        assert run(reg_path, "rotate", "zai", "--key", "new-key-abcdef987654") == 0
        data = json.loads(reg_path.read_text(encoding="utf-8"))
        sub = data["subscriptions"][0]
        assert sub["key"] == "new-key-abcdef987654"
        assert sub["models"] == ["glm-4.7"]
        assert sub["default_model"] == "glm-4.7"
        assert sub["notes"] == "primary"
        out = capsys.readouterr().out
        assert "new-key-abcdef987654" not in out
        assert "rotated zai" in out

    def test_rotate_reads_key_from_stdin(self, reg_path, monkeypatch):
        assert add_zai(reg_path) == 0
        monkeypatch.setattr("sys.stdin", io.StringIO("stdin-key-123456789\n"))
        assert run(reg_path, "rotate", "zai", "--key-stdin") == 0
        data = json.loads(reg_path.read_text(encoding="utf-8"))
        assert data["subscriptions"][0]["key"] == "stdin-key-123456789"

    def test_rotate_requires_key(self, reg_path):
        assert add_zai(reg_path) == 0
        assert run(reg_path, "rotate", "zai") == 1

    def test_rotate_unknown_provider_is_usage_error(self, reg_path):
        with pytest.raises(SystemExit) as exc:
            run(reg_path, "rotate", "not-a-provider", "--key", FAKE_KEY)
        assert exc.value.code == 2

    def test_rotate_missing_subscription_fails(self, reg_path):
        assert run(reg_path, "rotate", "zai", "--key", FAKE_KEY) == 1

    def test_rotate_rejects_oauth_subscription(self, reg_path):
        assert run(reg_path, "add", "claude", "--method", "oauth") == 0
        assert run(reg_path, "rotate", "claude", "--key", FAKE_KEY) == 1


class TestExportRedact:
    def test_redact_masks_keys_in_block(self, reg_path, capsys):
        assert add_zai(reg_path) == 0
        capsys.readouterr()
        assert run(reg_path, "export", "--redact") == 0
        captured = capsys.readouterr()
        assert FAKE_KEY not in captured.out
        assert "ZAI_API_KEY=sk-t...abcd" in captured.out  # masked form
        assert "NOT appliable" in captured.err

    def test_default_export_still_prints_real_keys(self, reg_path, capsys):
        assert add_zai(reg_path) == 0
        capsys.readouterr()
        assert run(reg_path, "export", "--shell", "bash") == 0
        assert f"ZAI_API_KEY={FAKE_KEY}" in capsys.readouterr().out


class TestConfig:
    def test_config_show_defaults_to_file(self, tmp_path, monkeypatch, capsys):
        monkeypatch.setenv("MAR_HOME", str(tmp_path))
        monkeypatch.delenv("MAR_BACKEND", raising=False)
        assert cli.main(["config", "show"]) == 0
        assert "backend: file" in capsys.readouterr().out

    def test_config_backend_file_clears_config(self, tmp_path, monkeypatch, capsys):
        monkeypatch.setenv("MAR_HOME", str(tmp_path))
        (tmp_path / "config.json").write_text(
            '{"backend": "vault", "vault": {"addr": "http://x:8200"}}', encoding="utf-8"
        )
        assert cli.main(["config", "backend", "file"]) == 0
        assert json.loads((tmp_path / "config.json").read_text()) == {}
        assert "backend: file" in capsys.readouterr().out

    def test_config_backend_vault_writes_config_and_redacts(self, tmp_path, monkeypatch, capsys):
        monkeypatch.setenv("MAR_HOME", str(tmp_path))
        token_file = tmp_path / "tok"
        token_file.write_text("vault-token-abcdef123456\n", encoding="utf-8")
        assert (
            cli.main(
                [
                    "config",
                    "backend",
                    "vault",
                    "--addr",
                    "http://127.0.0.1:8200",
                    "--token-file",
                    str(token_file),
                ]
            )
            == 0
        )
        cfg = json.loads((tmp_path / "config.json").read_text())
        assert cfg["backend"] == "vault"
        assert cfg["vault"]["addr"] == "http://127.0.0.1:8200"
        assert cfg["vault"]["token_file"] == str(token_file)
        out = capsys.readouterr().out
        assert "vault-token-abcdef123456" not in out  # token VALUE never printed

    def test_config_show_never_prints_token_value(self, tmp_path, monkeypatch, capsys):
        monkeypatch.setenv("MAR_HOME", str(tmp_path))
        token_file = tmp_path / "tok"
        token_file.write_text("vault-token-abcdef123456\n", encoding="utf-8")
        cli.main(
            [
                "config",
                "backend",
                "vault",
                "--addr",
                "http://x:8200",
                "--token-file",
                str(token_file),
            ]
        )
        capsys.readouterr()
        assert cli.main(["config", "show"]) == 0
        out = capsys.readouterr().out
        assert "vault-token-abcdef123456" not in out
        assert "token_file" in out

    def test_config_backend_vault_requires_addr(self, tmp_path, monkeypatch, capsys):
        monkeypatch.setenv("MAR_HOME", str(tmp_path))
        monkeypatch.delenv("VAULT_ADDR", raising=False)
        monkeypatch.delenv("VAULT_TOKEN", raising=False)
        monkeypatch.delenv("VAULT_TOKEN_FILE", raising=False)
        assert cli.main(["config", "backend", "vault"]) == 1
        assert "addr" in capsys.readouterr().err


class TestAccounts:
    """Alternate per-provider keys: add, select, and export the chosen one."""

    PRIMARY = "user_primary-key-1234567890"
    ALT = "user_joesacct1-key-9876543210"

    def _seed(self, reg_path, capsys):
        assert run(reg_path, "add", "commandcode", "--key", self.PRIMARY) == 0
        assert (
            run(reg_path, "account", "add", "commandcode", "joesacct1", "--key", self.ALT)
            == 0
        )
        capsys.readouterr()

    def test_export_serves_primary_until_switched(self, reg_path, capsys):
        self._seed(reg_path, capsys)
        assert run(reg_path, "export", "--shell", "bash") == 0
        out = capsys.readouterr().out
        assert f"COMMAND_CODE_API_KEY={self.PRIMARY}" in out
        assert self.ALT not in out

    def test_export_serves_selected_account(self, reg_path, capsys):
        self._seed(reg_path, capsys)
        assert run(reg_path, "account", "select", "commandcode", "joesacct1") == 0
        assert run(reg_path, "export", "--shell", "bash") == 0
        out = capsys.readouterr().out
        assert f"COMMAND_CODE_API_KEY={self.ALT}" in out
        assert self.PRIMARY not in out
        # switching back restores the primary key
        assert run(reg_path, "account", "select", "commandcode", "original") == 0
        assert run(reg_path, "export", "--shell", "bash") == 0
        assert f"COMMAND_CODE_API_KEY={self.PRIMARY}" in capsys.readouterr().out

    def test_account_add_reads_key_from_stdin(self, reg_path, monkeypatch, capsys):
        assert run(reg_path, "add", "commandcode", "--key", self.PRIMARY) == 0
        monkeypatch.setattr("sys.stdin", io.StringIO(self.ALT + "\n"))
        assert run(reg_path, "account", "add", "commandcode", "joesacct1", "--key-stdin") == 0
        capsys.readouterr()
        assert run(reg_path, "account", "select", "commandcode", "joesacct1") == 0
        assert run(reg_path, "export", "--shell", "bash") == 0
        assert f"COMMAND_CODE_API_KEY={self.ALT}" in capsys.readouterr().out

    def test_account_add_requires_a_key(self, reg_path):
        assert run(reg_path, "add", "commandcode", "--key", self.PRIMARY) == 0
        assert run(reg_path, "account", "add", "commandcode", "joesacct1") == 1

    def test_account_add_duplicate_is_error(self, reg_path):
        assert run(reg_path, "add", "commandcode", "--key", self.PRIMARY) == 0
        assert run(reg_path, "account", "add", "commandcode", "joe", "--key", self.ALT) == 0
        assert run(reg_path, "account", "add", "commandcode", "joe", "--key", self.ALT) == 1

    def test_account_list_shows_labels_and_masks(self, reg_path, capsys):
        self._seed(reg_path, capsys)
        assert run(reg_path, "list") == 0
        out = capsys.readouterr().out
        assert "joesacct1" in out
        assert self.ALT not in out
        assert self.PRIMARY[:8] not in out or "..." in out
        assert run(reg_path, "list", "--json") == 0
        rows = json.loads(capsys.readouterr().out)
        account = rows[0]["accounts"][0]
        assert account["name"] == "joesacct1"
        assert account["selected"] is False
        assert self.ALT not in json.dumps(rows)

    def test_account_remove(self, reg_path, capsys):
        self._seed(reg_path, capsys)
        assert run(reg_path, "account", "remove", "commandcode", "joesacct1") == 0
        capsys.readouterr()
        assert run(reg_path, "list", "--json") == 0
        assert json.loads(capsys.readouterr().out)[0]["accounts"] == []
        assert run(reg_path, "account", "remove", "commandcode", "joesacct1") == 1


class TestExportAccountOverride:
    def test_export_account_pins_key_without_persisting(self, reg_path, capsys):
        run(reg_path, "add", "commandcode", "--key", "user_primary-key-1234567890")
        run(
            reg_path, "account", "add", "commandcode", "joesacct1",
            "--key", "user_joesacct1-key-9876543210",
        )
        capsys.readouterr()
        assert (
            run(
                reg_path, "export", "--shell", "bash",
                "--account", "commandcode=joesacct1",
            )
            == 0
        )
        out = capsys.readouterr().out
        assert "COMMAND_CODE_API_KEY=user_joesacct1-key-9876543210" in out
        data = json.loads(reg_path.read_text(encoding="utf-8"))
        assert data["subscriptions"][0]["selected_account"] == ""

    def test_export_account_malformed_spec_is_usage_error(self, reg_path):
        run(reg_path, "add", "commandcode", "--key", "user_primary-key-1234567890")
        assert run(reg_path, "export", "--account", "commandcode") == 2

    def test_export_account_unknown_label_is_runtime_error(self, reg_path):
        run(reg_path, "add", "commandcode", "--key", "user_primary-key-1234567890")
        assert run(reg_path, "export", "--account", "commandcode=ghost") == 1


class TestLimitsBars:
    def test_api_items_render_progress_bars(self, reg_path, monkeypatch, capsys):
        run(reg_path, "add", "commandcode", "--key", "cc-key-1234567890")
        capsys.readouterr()

        def fake_fetch(provider_id, key, **kwargs):
            from mar.limits import LimitItem, LimitSnapshot

            return LimitSnapshot(
                provider=provider_id,
                fetched_at="2026-11-08T00:00:00+00:00",
                items=(
                    LimitItem("5-hour", 7.0, 14.0, "credits", "5-hour"),
                    LimitItem("Balance", None, 6.4, "USD", "monthly"),
                ),
                source="api",
            )

        monkeypatch.setattr(cli.limits, "fetch", fake_fetch)
        assert run(reg_path, "limits", "commandcode") == 0
        out = capsys.readouterr().out
        assert "50%" in out and "7 / 14 cr used" in out
        assert "█" in out and "░" in out
        assert "$6.40 left (monthly)" in out


class TestTokenpoolExport:
    def test_export_declares_tokenpool_provider(self, reg_path, monkeypatch, capsys):
        from mar import tokenpool

        run(reg_path, "add", "zai", "--key", FAKE_KEY)
        monkeypatch.setattr(
            cli.tokenpool,
            "fetch_models",
            lambda url, **kwargs: [
                tokenpool.TokenpoolModel(
                    "deepseek-v4.1-flash", "DeepSeek V4.1 Flash", 1048576, 65536
                )
            ],
        )
        capsys.readouterr()
        assert (
            run(
                reg_path,
                "export",
                "--shell",
                "bash",
                "--tokenpool",
                "http://pool.example:8940",
            )
            == 0
        )
        captured = capsys.readouterr()
        out = captured.out
        assert "tokenpool:" in out
        assert "api: openai-completions" in out
        assert "auth: none" in out
        assert "baseUrl: http://pool.example:8940/v1" in out
        assert "id: deepseek-v4.1-flash" in out
        assert "contextWindow: 1048576" in out
        assert "maxTokens: 65536" in out
        assert "tokenpool provider declared" in captured.err

    def test_export_without_tokenpool_has_no_provider(self, reg_path, capsys):
        run(reg_path, "add", "zai", "--key", FAKE_KEY)
        capsys.readouterr()
        assert run(reg_path, "export", "--shell", "bash") == 0
        assert "tokenpool:" not in capsys.readouterr().out
