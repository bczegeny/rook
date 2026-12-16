# Rook's experimental voice agent

**The experiment is off by default.** When enabled, `fishaudio/realtime1-mini-thinker` handles desktop speech and typed requests. It answers questions directly and can read the time, open work, Rook status and public preferences.

**The voice agent** can check progress with `list_active_work`, `list_t3_threads` and `read_t3_thread`. It uses `list_mailbox` for open requests and `list_timers` for timers and jobs.

**A direct send** uses `send_to_t3_thread` to pass your exact words to one clearly identified, idle T3 thread. The voice agent automatically hands busy threads, new threads and pending question cards to main Rook. Main Rook also handles shipping, destructive actions, edits, commands and other delegation.

**Main Rook** translates engineering reports, watcher notices, mailbox updates and timer alerts into plain English. The voice agent remembers each update and relays it once or returns `PASS` to stay quiet. If the model is offline, Rook speaks the original summary and keeps it in the conversation.

```text
Microphone -> AirType -> WAV + transcript ----+
Typed request without images ----------------+-> Realtime1 Mini Thinker
                                                    |       |
                          reads and idle T3 sends <-+       +-> text -> Rook speech
                                                    |
                                             handoff_to_rook
                                                    |
                                             main Rook thread
                                                    |
                                           silent action result
                                                    |
                                         Realtime1 Mini Thinker
                                                    |
                                            Rook speech or PASS
```

**Rook still handles** spoken stop commands and pasted images directly. If the front end cannot answer, Rook uses the transcript or typed text. Once a handoff starts, Rook avoids a second submission. The front end keeps up to 24 recent messages plus its instructions. It replaces audio with the transcript after each turn.

**Voice and personality stay in sync.** The front end builds its system prompt from `prompts/house-style.md`, the live `~/.config/rook/personality.md` file, Rook's spoken voice and phonetic rules, and the available skills list. Personality edits route through `handoff_to_rook` using the `rook:rook` skill, and the front end reloads updated personality, pronunciation, or skill files on the next turn without a restart.

**The model uses** a mixture of experts with 35 billion parameters and 3 billion active per token. It accepts speech and returns text and tool calls. Rook uses its existing Qwen3-TTS or Phonon speech worker.

**The local test used** `llama.cpp` build `b13361` and the official `ggml-org/Realtime1-Mini-Thinker-GGUF` files. The model file `Realtime1-Mini-Thinker-Q4_K_M.gguf` takes 20.56 GB. The audio projector `mmproj-Realtime1-Mini-Thinker-Q8_0.gguf` takes 0.70 GB, for 21.26 GB total.

**The CPU smoke test** used no VRAM and generated 3.1 to 6.2 tokens per second. The server turned a 16 kHz mono PCM16 WAV request into a native tool call. It separated `reasoning_content` from speech and called `handoff_to_rook`.

**The GPU estimate** for full offload on an RTX 5090 with `-ngl 99` is about 21.5 GiB of VRAM. Local Qwen3-TTS needs about 5.7 GiB. Together they should fit on a 32 GiB GPU once heavy jobs such as ComfyUI stop.

**Start the local server** from the model directory with the prepared launch script. The script lives outside this repository. Use `--jinja --reasoning-format deepseek` when configuring the server.

```sh
./serve.sh --gpu
```

**Start Rook** in a second terminal from the repository root. Use Rook's Python environment and run only one Rook instance.

```sh
python desktop/rook.py --realtime-front
```

**The environment flag** enables the same mode for one run.

```sh
ROOK_REALTIME_FRONT=1 python desktop/rook.py
```

**The local base URL** defaults to `http://127.0.0.1:8089/v1`. Rook appends `/chat/completions`. The default model is `realtime1-mini-thinker`. Set `ROOK_REALTIME_MODEL` to change it. Set `ROOK_REALTIME_TIMEOUT` to change the 30-second request timeout. Set `ROOK_REALTIME_MAX_TOKENS` to change the default limit of 512 tokens.

**Fish Audio's hosted API** receives audio, conversation history, tool results and handoff summaries. Only use it if you want to share those details. In Bash, enter the OpenAI-compatible base URL and API key when prompted.

```bash
read -r -p "Fish Audio base URL including the API version: " ROOK_REALTIME_URL
read -rs -p "Fish Audio API key: " ROOK_REALTIME_API_KEY
printf '\n'
export ROOK_REALTIME_URL ROOK_REALTIME_API_KEY
python desktop/rook.py --realtime-front
unset ROOK_REALTIME_API_KEY ROOK_REALTIME_URL
```

**Saved settings** accept `realtime_front` as `"on"` or `"off"`, plus `realtime_front_url` and `realtime_front_model` as strings. Environment variables override saved settings. The flags `--realtime-url` and `--no-realtime-front` override the environment. Rook reads the API key only from the environment.
