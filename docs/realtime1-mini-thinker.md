# Rook's Experimental Realtime Mode

**Realtime mode is experimental and off by default.** Standard Rook installs run without it. Users who want low-latency voice conversation can opt in by linking a GPU server on their machine or tailnet, a Rook server-client host, or an OpenAI-compatible API such as OpenRouter.

## Ways to Run It

1. **Local or Tailscale GPU (`llama-server`):** Run `fishaudio/realtime1-mini-thinker` (`Realtime1-Mini-Thinker-Q4_K_M.gguf` plus `mmproj-Realtime1-Mini-Thinker-Q8_0.gguf`, optionally with Fish's Q4_0 MTP draft head) on a GPU host with `--jinja --reasoning-format deepseek`.
2. **Rook server-client host:** Point `realtime_front_url` at the OpenAI-compatible `/v1` endpoint served by your Rook server host over Tailscale.
3. **Cloud API (OpenRouter or any OpenAI-compatible endpoint):** Set `ROOK_REALTIME_API_KEY` in the environment and pass `--audio off` if the model does not accept raw `input_audio` WAV chunks (Rook sends the AirType transcript directly).

## Quick Setup and CLI Flags

Link and verify an endpoint with one command:

```sh
python desktop/relay.py realtime enable --url https://<gpu-or-server>:8089/v1 --model realtime1-mini-thinker
python desktop/relay.py realtime status
python desktop/relay.py realtime probe
```

For a text-only cloud API such as OpenRouter:

```sh
export ROOK_REALTIME_API_KEY="sk-or-..."
python desktop/relay.py realtime enable --url https://openrouter.ai/api/v1 --model <model-slug> --audio off
```

Turn it off at any time without losing your saved URL:

```sh
python desktop/relay.py realtime disable
```

You can also start a single session directly with the experimental CLI flag:

```sh
python desktop/rook.py --realtime --realtime-url http://127.0.0.1:8089/v1
```

Optional CLI overrides: `--realtime` / `--no-realtime-front`, `--realtime-url`, `--realtime-model`, and `--realtime-audio` / `--no-realtime-audio`.

## How Shared Tools, Plugins, and Logs Work

1. **One shared context and plugin layer:** Realtime Rook loads House Style, `personality.md`, pronunciations, workspace notes, model preferences, the live T3 model table, `MEMORY.md`, and all active builtin, owner, and plugin skills. It also loads validated plugin `front_tools` (such as Omarchy window control and Makase desktop settings) plus full T3 Code MCP delegation (listing projects and live threads, launching threads with config model defaults, bulk `organize_t3_threads`, renaming, interrupting, and answering question cards).
2. **Automatic fallback to main Rook:** Whenever a realtime tool cannot complete a request, needs raw shell/file/web work, requires shipping approval, or the realtime endpoint fails before taking an action, Rook hands off cleanly to main Rook so nothing is dropped.
3. **Lazy SQLite turn log sync:** Realtime turns are stored in `front_turns` inside `journal.sqlite`, while main Rook turns stay in `requests`. Main Rook stays idle during normal voice turns (zero extra API or subscription calls) and reads only the unread realtime digest on its next handoff or background wake.

## Settings and Environment Overrides

- **Saved settings:** `realtime_front` (`on` or `off`, default `off`), `realtime_front_url`, `realtime_front_model`, `realtime_audio_input` (`on` or `off`, default `on`), `realtime_vision_url`, `realtime_compact_tokens` (16000 to 240000, default 150000), `realtime_first_token_timeout` (0.5 to 30 seconds, default 8.0), and `realtime_reasoning_budget` (64 to 4096, 0 for off, -1 for unlimited, default 512).
- **Environment variables:** `ROOK_REALTIME_FRONT`, `ROOK_REALTIME_URL`, `ROOK_REALTIME_MODEL`, `ROOK_REALTIME_AUDIO_INPUT`, `ROOK_REALTIME_API_KEY`, `ROOK_VISION_URL`, `ROOK_REALTIME_COMPACT_TOKENS`, `ROOK_REALTIME_FIRST_TOKEN_TIMEOUT`, `ROOK_REALTIME_REASONING_BUDGET`, `ROOK_REALTIME_MAX_TOKENS`, and `ROOK_REALTIME_TIMEOUT`.
- **Privacy note:** Any configured realtime endpoint receives your conversation history, workspace instructions, memory, and tool results. Only use a server or API you trust. `ROOK_REALTIME_API_KEY` is read only from the environment and never written to `settings.json`.
