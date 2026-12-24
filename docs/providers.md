# Provider catalog data

The 15 lines below are the user's subscriptions (problem statement minus
codebuddy, dropped by the user; plus `jev`, the Typesafe judge model that
backs omp's `modelRoles.judge`; plus `gemini` and `commandcode`; plus the
user's three keyless LOCALAI endpoints, `localai-deepseek`, `localai-qwen`,
and `localai-strata`). Editorial source for `src/mar/providers.py`; keep both
in sync.

Verification: every omp id/env var below was confirmed against omp's official
provider roster (omp://providers.md, 2026-10-10); `cline`, `opencode`, `zai`
ids were additionally observed live in `~/.omp/agent/agent.db`; the
`localai-*` endpoints were probed live (2026-11-18 through 2026-11-21). All
fifteen are `verified=True`; `unverified()` returns empty.

| # | id | display | omp_provider_id | credential route | key_url | limits_url | limits_kind |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | cursor-grok | Cursor / Grok | cursor | env `CURSOR_ACCESS_TOKEN` | https://cursor.com/settings | https://cursor.com/dashboard/spending | manual |
| 2 | codex | OpenAI Codex | openai-codex | env `OPENAI_CODEX_OAUTH_TOKEN` | https://platform.openai.com/api-keys | https://platform.openai.com/usage | manual |
| 3 | claude | Anthropic Claude | anthropic | env `ANTHROPIC_API_KEY` | https://console.anthropic.com/settings/keys | https://claude.ai/new#settings/usage | manual |
| 4 | cline | Cline | cline-pass | agent.db login row | https://cline.bot | https://app.cline.bot/dashboard/subscription | api (`GET /api/v1/users/{id}/balance`, millionths USD) |
| 5 | opencode | OpenCode | opencode-go | agent.db login row | https://opencode.ai | https://opencode.ai/console/ | api (`GET /zen/go/v1/usage`: Go 5h/weekly/monthly windows) |
| 6 | zai | Z.ai | zai | agent.db login row | https://z.ai/manage-apikey/apikey-list | https://z.ai/manage-apikey/coding-plan/personal/usage | manual |
| 7 | openrouter | OpenRouter | openrouter | agent.db login row | https://openrouter.ai/settings/keys | https://openrouter.ai/credits | api |
| 8 | antigravity | Google Antigravity | google-antigravity | agent.db (OAuth-first) | https://antigravity.google | https://antigravity.google | manual |
| 9 | copilot | GitHub Copilot | github-copilot | env `COPILOT_GITHUB_TOKEN` | https://github.com/settings/tokens | https://github.com/settings/copilot | manual |
| 10 | jev | Jev (Typesafe) | typesafe | env `TYPESAFE_API_KEY` | https://typesafe.ai | https://console.typesafe.ai/usage | manual |
| 11 | gemini | Google Gemini | google | env `GEMINI_API_KEY` | https://aistudio.google.com/api/keys | https://aistudio.google.com/usage | manual |
| 12 | commandcode | Command Code | commandcode | env `COMMAND_CODE_API_KEY` | https://commandcode.ai | https://commandcode.ai/settings/usage | api (`GET /alpha/billing/credits`: per-key balance + 5h/weekly windows; monthly allowance derived from the rolling caps) |
| 13 | localai-deepseek | LOCALAI — deepseek.nj02 | localai-deepseek | no credential; `models.yml` (`auth: none`) | — | `{endpoint}/models` probe | api |
| 14 | localai-qwen | LOCALAI — qwen.nj02 | localai-qwen | no credential; `models.yml` (`auth: none`) | — | `{endpoint}/models` probe | api |
| 15 | localai-strata | LOCALAI — strata.nj02 | localai-strata | no credential; `models.yml` (`auth: none`) | — | `{endpoint}/models` probe | api |

Notes:

- `jev` is judge-kind infrastructure, not a chat model: omp wires
  `typesafe/jev-latest` (and `jev-preview`) to `modelRoles.judge` only —
  `omp --model typesafe/jev-latest` is intentionally "not found". On fresh
  machines add the role with
  `mar omp-sync --set-role judge=typesafe/jev-latest`.
- `cursor-grok` is one subscription line in the problem statement; kept as one
  catalog entry. omp's `cursor` provider is OAuth-first; MAR writes the
  access token or `crsr_` token to the agent dir's `.env` (documented env
  fallback) and exports OAuth access tokens as `CURSOR_ACCESS_TOKEN`, which
  omp picks up when no OAuth session is stored.
- `codex` = ChatGPT/Codex OAuth subscription in omp (`openai-codex`). A plain
  platform.openai.com API key belongs to omp's `openai` provider instead —
  split the entry if the user holds both.
- Credential routes: `env VAR` → `mar omp-sync` writes `VAR=<key>` to
  `<agent_dir>/.env` (omp loads it as environment fallback); agent.db rows are
  login-style and rank above env in omp's credential precedence.
- Live checks 2026-10-10: openrouter key validated against
  `GET /api/v1/credits`; cline/opencode/zai validated by `omp usage` account
  endpoints in an isolated agent dir; cursor env token accepted by omp's
  registry (123 cursor models listed).
- Added 2026-11-10: cline credit balance via
  `GET /api/v1/users/{id}/balance` (integer millionths of USD; $13.57 live),
  and OpenCode Go windows via `GET /zen/go/v1/usage` (0/32/100% live). OpenCode
  API keys cannot read the Zen wallet balance; only a browser console session
  can, so MAR shows the Go windows instead.
- `omp usage` reports quota windows for cline, opencode, and zai out of the
  box; MAR also fetches the live cline balance and OpenCode Go windows.
- Default models are the user's choice at `mar add` time; the catalog never
  invents one.

## localai-deepseek and localai-qwen (LAN llama.cpp servers)

Probed live 2026-11-21 (`localai-deepseek`, `http://deepseek.nj02.gurov.us/v1`)
and 2026-11-18 (`localai-qwen`, `http://qwen.nj02.gurov.us/v1`):

- `GET /v1/models` → one model, `qwen3.8-flash-next-abliterated-iq3_s`,
  `status.value: loaded`, `meta.n_ctx: 1048576`, input modality `text`.
  Both hosts serve the same model id, so the declared display name carries
  the host (`qwen3.8-… — deepseek.nj02.gurov.us`) and the omp model
  references stay distinct: `localai-deepseek/<id>` vs `localai-qwen/<id>`.
- Keyless: the registry row uses `auth_method: "none"`, MAR writes no
  credential and no env var. `mar omp-sync` / `mar export` discover the
  endpoint's models and write a `models.yml` provider entry (`api:
  openai-completions`, `auth: none`, literal `baseUrl`, per-model
  `contextWindow` from `meta.n_ctx`).
- `mar limits localai-deepseek|localai-qwen` probes `{endpoint}/models`.

## localai-strata (LAN llama-swap server)

Probed live 2026-11-18 at `http://strata.nj02.gurov.us/v1`:

- `GET /v1/models` lists the models the swap server advertises; per-model
  context windows come from llama-swap's native `GET /api/models` (most
  8k–32k) because unloaded models omit the window on the OpenAI-compatible
  list.
- Keyless like the other LOCALAI entries: only a `models.yml` provider
  entry, no credential, no env var. An unreachable server is a per-provider
  skip in `mar export` / `mar omp-sync` (the offline box must not block the
  rest). `mar limits localai-strata` probes `{endpoint}/models`.

## omp route rationale

omp's built-in `llama.cpp` / `lm-studio` routes were dropped: each is a
single fixed slot per install, they carry their own env vars, and their
discovery cannot read a bare llama.cpp model list. Declaring
`localai-<host>` providers in `models.yml` gives every LAN engine its own
name, keeps the same model id distinguishable per host, and carries the
real per-model context window.
