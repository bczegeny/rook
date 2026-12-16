# Rook's experimental voice agent

**The experiment is off by default.** When enabled, `fishaudio/realtime1-mini-thinker` handles speech and typed requests without images. Rook still handles stop commands directly.

**Start the server** from the model directory with the external launch script. The test used `llama.cpp` build `b13361` with `--jinja --reasoning-format deepseek`. Use `Realtime1-Mini-Thinker-Q4_K_M.gguf` and `mmproj-Realtime1-Mini-Thinker-Q8_0.gguf` from `ggml-org/Realtime1-Mini-Thinker-GGUF`.

```sh
./serve.sh --gpu --ctx 262144 -ctk q8_0 -ctv q8_0
```

**The RTX 5090 test** used 24.8 GiB of VRAM for the server and 5.7 GiB for Qwen3-TTS. The Q8 key and value cache preserves more precision than Q4. Both processes fit in 32 GiB, so Q4's memory savings were unnecessary. At **198,000 prompt tokens**, the test measured **112 tokens per second** and a 1.60 second response.

**Start one Rook instance** from the repository root in Rook's Python environment.

```sh
python desktop/rook.py --realtime-front
```

**One shared context** includes house style, personality, pronunciation, workspace instructions, model preferences, memory and skill summaries in full. The voice agent starts with up to 20 recent journal exchanges. Main Rook receives a digest of recent speech and actions with its next handoff or incoming update.

1. **The read tools** check time, work, status, settings, T3 threads, mail, timers and jobs. `recall_memory` searches past turns and notes or reads one Markdown note.
2. **The desktop tools** control playback, timers, web links, presence, voice settings and dark mode. The agent can send your exact words to one known idle T3 thread. It says the thread title aloud.
3. **Main Rook handles** images, coding, commands, MCP tools, web searches, edits and shipping approvals. It steers busy threads and answers pending question cards. It launches new threads across machines with `generateTitle: true`.

**Speech starts sentence by sentence.** The model has 4,096 tokens for reasoning, tool calls and speech by default. If the server sends no response data within three seconds, main Rook receives the transcript or typed request. Rook avoids repeating actions or speech. The voice agent speaks main Rook's incoming updates verbatim without another model call.

**The prompt cache** keeps the same system message and tool list. Rook appends each turn and adds changed instructions to the newest user message. After a spoken turn, Rook replaces only the latest WAV with its transcript. The server can reuse the earlier tokens.

**Background compaction** starts at `realtime_compact_tokens`, normally 150000. Choose a value from 16000 to 240000. Rook summarizes older messages and rebuilds the system prompt. It keeps at least six recent messages and any turns that arrived during compaction.

**Saved settings** include `realtime_front` (on or off), `realtime_front_url`, `realtime_front_model` and `realtime_first_token_timeout` (0.5 to 30 seconds). The local defaults are `http://127.0.0.1:8089/v1` and `realtime1-mini-thinker`.

**Environment variables** override saved settings. Use `ROOK_REALTIME_FRONT`, `ROOK_REALTIME_URL`, `ROOK_REALTIME_MODEL`, `ROOK_REALTIME_COMPACT_TOKENS` or `ROOK_REALTIME_FIRST_TOKEN_TIMEOUT`. Set `ROOK_REALTIME_MAX_TOKENS` for the output limit and `ROOK_REALTIME_TIMEOUT` for subsequent reads, normally 30 seconds. The flags `--realtime-url` and `--no-realtime-front` override the environment.

**A hosted server** receives audio, workspace instructions, memory, conversation history and tool results. Only use a server you trust. Rook reads `ROOK_REALTIME_API_KEY` only from the environment.
