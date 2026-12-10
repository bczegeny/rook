"""Rook's medium voice, run locally: Qwen3-TTS 0.6B, cloning Rook's own voices.

On an Apple Silicon Mac it runs on MLX. On Linux it runs qwentts.cpp (GGML) on an NVIDIA GPU through CUDA.
It answers on loopback with the same HTTP interface as the remote medium voice server.
  GET  /health   -> {"loaded": bool, "model": ..., "default_voice": ..., "voices": [...], "temperature": {...}}
  POST /load     {"voice": "late-night-architect"} -> load the model and warm the named voice
  POST /unload   -> free its memory
  POST /tts      {"text": "...", "voice": "late-night-architect", "language": "English", "temperature": 0.9}
                 -> streamed 24 kHz mono 16-bit WAV; the first byte is the first audio

  python medium_voice.py             serve on 127.0.0.1:8090 (ROOK_MEDIUM_PORT)
  python medium_voice.py --download  fetch the pinned model and exit (the installer runs this)
"""

import contextlib
import gc
import json
import multiprocessing as mp
import os
import struct
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import numpy as np

import desk

VOICE_DIR = Path(__file__).resolve().parent.parent / "assets/voices/medium"
# A voice reference says this line, unless a <voice>.txt beside its clip holds its own words.
# The voices were designed with Qwen3-TTS VoiceDesign.
REF_TEXT = ("Morning. I went through the overnight logs and nothing is on fire. "
            "The deploy can wait until after coffee, and honestly, so can the inbox.")
VOICES = {path.stem: path for path in sorted(VOICE_DIR.glob("*.wav"))}
REF_TEXTS = {name: text.read_text().strip() if (text := path.with_suffix(".txt")).exists() else REF_TEXT
             for name, path in VOICES.items()}
DEFAULT_VOICE = "late-night-architect"
# Measured on an M4 Pro (2026-11-25): 8-bit runs at RTF 0.27 and 4-bit at 0.23, and both read back at 99%.
MODELS = {
    "8bit": ("mlx-community/Qwen3-TTS-12Hz-0.6B-Base-8bit", "50f45ef0047cde7e84c2ef04326acb8ada2436a7"),
    "4bit": ("mlx-community/Qwen3-TTS-12Hz-0.6B-Base-4bit", "0d6bb6fe33f92d47a507e23b9148940e8366ab5b"),
}
# Linux: GGUF builds for qwentts.cpp. Measured on an RTX 5090 (2026-11-25): BF16 and Q8_0 both run at RTF 0.07
# with the first audio in 0.05 s, 4 times faster than the torch CUDA-graph route of the remote server.
GGUF = ("Serveurperso/Qwen3-TTS-GGUF", "b7ee2e8c7459c3bea99da23e3d178125a7d1713c")
MAC = sys.platform == "darwin"
QUANT = os.environ.get("ROOK_MEDIUM_QUANT", "8bit" if MAC else "BF16")
MODEL_NAME = MODELS[QUANT][0] if MAC else f"{GGUF[0]}:{QUANT}"
SAMPLE_RATE = 24000
CACHE = desk.LazyPath(lambda: Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share") / "rook/medium-voice/models")
PORT = int(os.environ.get("ROOK_MEDIUM_PORT", "8090"))
CHUNK_SECONDS = 0.32  # 4 codec steps per chunk, as on the remote server.
MAX_TEXT = 2000
TEMPERATURE = {"default": 0.9, "min": 0.5, "max": 1.2}  # The same limits as the remote server.
CLIP_FADE_MS = 30
# Cap MLX's reusable Metal buffer pool on Mac so buffers stay warm between sentences without growing unbounded.
MLX_CACHE_LIMIT_BYTES = 256 * 1024 * 1024


def _configure_mlx_cache():
    """Set a bounded MLX Metal cache limit so buffers reuse cleanly across /tts calls."""
    try:
        import mlx.core as mx
    except ImportError:
        return
    setter = getattr(mx, "set_cache_limit", None) or getattr(getattr(mx, "metal", None), "set_cache_limit", None)
    if callable(setter):
        setter(MLX_CACHE_LIMIT_BYTES)


@contextlib.contextmanager
def _keep_metal_cache():
    """Suppress mlx-audio's per-request mx.clear_cache() during /tts while keeping unload() able to clear cache."""
    try:
        import mlx.core as mx
    except ImportError:
        yield
        return
    clear = getattr(mx, "clear_cache", None)
    if not callable(clear):
        yield
        return
    mx.clear_cache = lambda: None
    try:
        yield
    finally:
        mx.clear_cache = clear


def _cache_speaker_embeddings(model, refs):
    """Cache extract_speaker_embedding() per loaded reference clip; mlx-audio 0.6.8 skips caching it on /tts."""
    extract = getattr(model, "extract_speaker_embedding", None)
    if not callable(extract):
        return
    cache = {}

    def cached(audio, sr=SAMPLE_RATE):
        key = (id(audio), sr)
        entry = cache.get(key)
        if entry is not None and entry[0] is audio:
            return entry[1]
        embed = extract(audio, sr)
        if any(ref is audio for ref in refs.values()):
            cache[key] = (audio, embed)
        return embed

    model.extract_speaker_embedding = cached


def max_audio_seconds(text):
    """Per-request audio safety ceiling (>2x normal English TTS speed plus 6 s cushion) for missed EOS."""
    return max(8.0, len(text) / 8.0 + 6.0)


def model_path(download=False):
    from huggingface_hub import hf_hub_download, snapshot_download
    if not MAC:  # The talker and the codec, as two GGUF files.
        return [Path(hf_hub_download(GGUF[0], name, revision=GGUF[1], cache_dir=str(CACHE), local_files_only=not download))
                for name in (f"qwen-talker-0.6b-base-{QUANT}.gguf", f"qwen-tokenizer-12hz-{QUANT}.gguf")]
    repo, revision = MODELS[QUANT]
    return Path(snapshot_download(repo, revision=revision, cache_dir=str(CACHE), local_files_only=not download))


def load_ggml():
    import ctypes

    import nvidia  # The CUDA runtime and cuBLAS come from pip wheels, so the system needs only the NVIDIA driver.
    base = Path(list(nvidia.__path__)[0])
    for lib in ("cuda_runtime/lib/libcudart.so.12", "cublas/lib/libcublasLt.so.12", "cublas/lib/libcublas.so.12"):
        ctypes.CDLL(str(base / lib), mode=ctypes.RTLD_GLOBAL)
    from qwentts_cpp import QwenTTS
    return QwenTTS(*model_path(), log_level="error")


def load_ref(model, voice):
    path = str(VOICES[voice])
    if MAC:
        from mlx_audio.utils import load_audio
        return load_audio(path, sample_rate=model.sample_rate)
    import wave
    # The clips are 24 kHz mono 16-bit. Add 0.5 s of silence as upstream does.
    with wave.open(path) as clip:
        audio = np.frombuffer(clip.readframes(clip.getnframes()), "<i2").astype(np.float32) / 32768
    return model.extract_voice_ref(np.concatenate([audio, np.zeros(SAMPLE_RATE // 2, np.float32)]))


class Engine:
    def __init__(self):
        self.lock = threading.Lock()  # ponytail: one request at a time, as on the remote server.
        self.model = None
        self.refs = {}

    def load(self, voice=None):
        if self.model is not None:
            return
        refs = {}
        if MAC:
            from mlx_audio.tts.utils import load_model
            _configure_mlx_cache()
            model = load_model(model_path())
            _cache_speaker_embeddings(model, refs)
        else:
            model = load_ggml()
        if not isinstance(voice, str) or voice not in VOICES:
            voice = DEFAULT_VOICE
        for _ in self.speak({"text": "Ready.", "voice": voice, "language": "English", "temperature": 0.9},
                            model, refs):
            pass
        self.model, self.refs = model, refs  # /health says loaded only once the warm-up is done.

    def unload(self):
        import mlx.core as mx
        self.model, self.refs = None, {}
        gc.collect()
        mx.clear_cache()

    def speak(self, req, model=None, refs=None):
        model, refs = model if model is not None else self.model, refs if refs is not None else self.refs
        voice = req["voice"]
        if voice not in refs:
            refs[voice] = load_ref(model, voice)
        limit = max(1, int(max_audio_seconds(req["text"]) * SAMPLE_RATE))
        emitted = 0

        def bounded(stream):
            nonlocal emitted
            for audio in stream:
                arr = np.asarray(audio, dtype=np.float32).reshape(-1)
                if emitted + len(arr) >= limit:
                    keep = max(0, limit - emitted)
                    if keep:
                        tail = np.array(arr[:keep], dtype=np.float32, copy=True)
                        fade = min(len(tail), max(1, int(SAMPLE_RATE * CLIP_FADE_MS / 1000)))
                        tail[-fade:] *= np.linspace(1.0, 0.0, fade, dtype=np.float32) if fade > 1 else 0.0
                        yield tail
                    print(f"The medium voice clipped runaway audio at {limit / SAMPLE_RATE:.1f} s",
                          file=sys.stderr, flush=True)
                    return
                emitted += len(arr)
                yield arr

        if not MAC:
            ref = refs[voice]
            yield from bounded(audio for audio, _ in model.stream(
                text=req["text"], lang=req["language"].lower(), ref_spk_emb=ref.ref_spk_emb,
                ref_codes=ref.ref_codes, ref_text=REF_TEXTS[voice], temperature=req["temperature"],
                codec_chunk_sec=CHUNK_SECONDS))
            return
        with _keep_metal_cache():
            yield from bounded(result.audio for result in model.generate(
                text=req["text"], ref_audio=refs[voice], ref_text=REF_TEXTS[voice],
                lang_code=req["language"].lower(), temperature=req["temperature"],
                stream=True, streaming_interval=CHUNK_SECONDS))


def child(conn, cancel, voice):
    engine = Engine()
    engine.load(voice)
    conn.send("ready")
    while True:
        req = conn.recv()
        cancel.clear()
        try:
            for audio in engine.speak(req):
                if cancel.is_set():
                    break
                conn.send(audio)
            conn.send(None)
        except Exception as error:
            conn.send(f"{error!r}")


class ChildEngine:
    """Linux: the model runs in a child process, so /unload gives back all graphics memory and a crash in
    the native library cannot take the server down. The design is the same as the remote server's."""

    def __init__(self):
        self.lock = threading.Lock()
        self.proc = self.conn = None
        self.cancel = mp.get_context("spawn").Event()

    @property
    def model(self):
        return self.proc if self.proc is not None and self.proc.is_alive() else None

    def load(self, voice=None):
        if self.model is not None:
            return
        ctx = mp.get_context("spawn")
        self.conn, end = ctx.Pipe()
        self.proc = ctx.Process(target=child, args=(end, self.cancel, voice), daemon=True)
        self.proc.start()
        end.close()  # A crash in the child now raises EOFError here instead of hanging.
        if self.conn.recv() != "ready":
            raise RuntimeError("the model child did not start")

    def unload(self):
        if self.proc is not None:
            self.proc.kill()
            self.proc.join()
        self.proc = self.conn = None

    def speak(self, req):
        self.conn.send(req)
        finished = False
        try:
            while isinstance(item := self.conn.recv(), np.ndarray):
                yield item
            finished = True
        finally:  # A stop: tell the child, then read to its end, so the pipe is clean for the next request.
            if not finished:
                self.cancel.set()
                while isinstance(self.conn.recv(), np.ndarray):
                    pass
        if item is not None:  # The child's error, as text.
            raise RuntimeError(item)


ENGINE = Engine() if MAC else ChildEngine()


def wav_header(sr):
    # Unknown length: data size 0xFFFFFFFF. Players and decoders read to EOF.
    return (b"RIFF" + struct.pack("<I", 0xFFFFFFFF) + b"WAVEfmt "
            + struct.pack("<IHHIIHH", 16, 1, 1, sr, sr * 2, 2, 16)
            + b"data" + struct.pack("<I", 0xFFFFFFFF))


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_):  # Request lines would log nothing useful; replies never log their text.
        pass

    def reply(self, code, body):
        data = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path != "/health":
            return self.reply(404, {"error": "not found"})
        self.reply(200, {"loaded": ENGINE.model is not None, "model": MODEL_NAME, "default_voice": DEFAULT_VOICE,
                         "voices": sorted(VOICES), "temperature": TEMPERATURE})

    def do_POST(self):
        if self.path in ("/load", "/unload"):
            voice = None
            if self.path == "/load":
                try:
                    body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
                except ValueError:
                    return self.reply(400, {"error": "body must be JSON"})
                if isinstance(body, dict):
                    voice = body.get("voice")
            with ENGINE.lock:
                try:
                    ENGINE.load(voice) if self.path == "/load" else ENGINE.unload()
                except Exception as error:
                    print(f"The medium voice failed to load: {error!r}", file=sys.stderr, flush=True)
                    ENGINE.unload()
                    return self.reply(500, {"error": "model failed to load, see the server log"})
            return self.reply(200, {"loaded": ENGINE.model is not None})
        if self.path != "/tts":
            return self.reply(404, {"error": "not found"})
        try:
            body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
            text = str(body.get("text", "")).strip()
        except (ValueError, AttributeError):
            return self.reply(400, {"error": "body must be JSON with a text field"})
        if not text or len(text) > MAX_TEXT:
            return self.reply(400, {"error": f"text must be 1 to {MAX_TEXT} characters"})
        voice = body.get("voice") or DEFAULT_VOICE
        if voice not in VOICES:  # A saved voice this server no longer has, such as a retired one, speaks as the default.
            print(f"There is no voice {voice!r}, so {DEFAULT_VOICE} speaks.", file=sys.stderr, flush=True)
            voice = DEFAULT_VOICE
        temp = body.get("temperature")
        temp = TEMPERATURE["default"] if temp is None else temp
        if isinstance(temp, bool) or not isinstance(temp, (int, float)) or temp != temp:
            return self.reply(400, {"error": "temperature must be a number"})
        temp = min(max(float(temp), TEMPERATURE["min"]), TEMPERATURE["max"])
        req = {"text": text, "voice": voice, "language": str(body.get("language") or "English"), "temperature": temp}
        with ENGINE.lock:
            if ENGINE.model is None:  # speech.py loads first; a bare /tts gets the same 503 a cold server gives.
                return self.reply(503, {"error": "the model is not loaded; POST /load first"})
            started = False
            try:
                for audio in ENGINE.speak(req):
                    if not started:  # Headers wait for the first chunk: first byte = first audio.
                        self.send_response(200)
                        self.send_header("Content-Type", "audio/wav")
                        self.send_header("X-TTS-Temperature", str(temp))
                        self.end_headers()
                        self.wfile.write(wav_header(SAMPLE_RATE))
                        started = True
                    self.wfile.write((np.clip(audio, -1, 1) * 32767).astype("<i2").tobytes())
                    self.wfile.flush()
            except OSError:
                pass  # The client went away (a stop): leaving the loop stops the generation.
            except Exception as error:
                print(f"The medium voice failed mid-request: {error!r}", file=sys.stderr, flush=True)
                if not started:
                    self.reply(500, {"error": "tts failed, see the server log"})


PINNED = Path(__file__).resolve().parent.parent / "install/medium-voice-model-8bit.json"


def check_load():
    """Exercise HTTP load and voice switching with stand-in MLX and GGML models."""
    from http.client import HTTPConnection
    from types import SimpleNamespace
    from unittest.mock import Mock, patch

    other = next(name for name in VOICES if name != DEFAULT_VOICE)
    audio = np.array([0.25, -0.25], dtype=np.float32)
    other_audio = np.array([0.5, -0.5], dtype=np.float32)
    clear_calls = []
    cache_limits = []
    fake_mx = SimpleNamespace(clear_cache=lambda: clear_calls.append("clear"),
                              set_cache_limit=lambda n: cache_limits.append(n))
    spk_extract = Mock(side_effect=lambda ref, sr=SAMPLE_RATE: ("spk", id(ref), sr))
    model = Mock(sample_rate=SAMPLE_RATE)

    def fake_generate(**kw):
        model.extract_speaker_embedding(kw["ref_audio"])
        yield SimpleNamespace(audio=audio)
        fake_mx.clear_cache()

    model.generate.side_effect = fake_generate
    model.stream.side_effect = lambda **_kw: iter([(audio, None)])
    model.extract_voice_ref.return_value = SimpleNamespace(ref_spk_emb="embedding", ref_codes="codes")
    mlx_ref = Mock(side_effect=lambda path, **_kw: other_audio if other in path else audio)
    imports = {"mlx": SimpleNamespace(core=fake_mx), "mlx.core": fake_mx,
               "mlx_audio.tts.utils": SimpleNamespace(load_model=Mock(return_value=model)),
               "mlx_audio.utils": SimpleNamespace(load_audio=mlx_ref)}
    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()

    def request(method, path, body=None):
        conn = HTTPConnection(*srv.server_address, timeout=2)
        try:
            conn.request(method, path, None if body is None else json.dumps(body))
            response = conn.getresponse()
            return response.status, response.read()
        finally:
            conn.close()

    try:
        for mac in (True, False):
            model.reset_mock()
            model.extract_speaker_embedding = spk_extract
            spk_extract.reset_mock()
            mlx_ref.reset_mock()
            clear_calls.clear()
            cache_limits.clear()
            engine = Engine()
            with patch.dict(globals(), MAC=mac, ENGINE=engine), patch.dict(sys.modules, imports), \
                    patch(__name__ + ".load_ggml", return_value=model), patch(__name__ + ".model_path"):
                assert request("POST", "/load", {"voice": other})[0] == 200
                assert list(engine.refs) == [other]
                ref_loader, synthesis = (mlx_ref, model.generate) if mac else (model.extract_voice_ref, model.stream)
                assert ref_loader.call_count == synthesis.call_count == 1
                assert synthesis.call_args.kwargs["text"] == "Ready."
                if mac:
                    assert spk_extract.call_count == 1 and cache_limits == [MLX_CACHE_LIMIT_BYTES]
                    assert clear_calls == []
                health = json.loads(request("GET", "/health")[1])
                assert health["loaded"] is True and health["voices"] == sorted(VOICES)
                status, wav = request("POST", "/tts", {"voice": DEFAULT_VOICE, "text": "Hello."})
                assert status == 200 and wav[:4] == b"RIFF" and len(wav) == 48
                assert list(engine.refs) == [other, DEFAULT_VOICE] and ref_loader.call_count == 2
                assert synthesis.call_args.kwargs["text"] == "Hello."
                assert request("POST", "/tts", {"voice": DEFAULT_VOICE, "text": "Again."})[0] == 200
                assert ref_loader.call_count == 2
                if mac:
                    assert spk_extract.call_count == 2, spk_extract.call_count  # Cached on repeat /tts.
                    assert clear_calls == [], clear_calls  # Suppressed during /tts.
                    assert request("POST", "/unload")[0] == 200
                    assert clear_calls == ["clear"], clear_calls  # Restored for /unload.
                for body in (None, {"voice": "retired"}):
                    model.extract_speaker_embedding = spk_extract
                    fresh = Engine()
                    with patch.dict(globals(), ENGINE=fresh):
                        assert request("POST", "/load", body)[0] == 200 and list(fresh.refs) == [DEFAULT_VOICE]
    finally:
        srv.shutdown()
        srv.server_close()
        thread.join()

    ctx, parent, end = Mock(), Mock(), Mock()
    ctx.Pipe.return_value = parent, end
    parent.recv.return_value = "ready"
    with patch.object(mp, "get_context", return_value=ctx):
        client = ChildEngine()
        client.load(other)
    ctx.Process.assert_called_once_with(target=child, args=(end, client.cancel, other), daemon=True)
    parent.recv.side_effect = EOFError
    voice_engine = Mock()
    with patch(__name__ + ".Engine", return_value=voice_engine):
        try:
            child(parent, client.cancel, other)
        except EOFError:
            pass
    voice_engine.load.assert_called_once_with(other)
    parent.send.assert_called_once_with("ready")
    print("Medium voice load and voice switching passed.")


def drop_bad(path):
    """Delete a bad model file and the cache blob behind it, so the next download fetches it again."""
    if path.is_dir() and not path.is_symlink():
        sys.exit(f"{path} is a folder where the medium voice expects a model file. Move it away, then run the install "
                 "again.")
    blob = path.resolve() if path.is_symlink() else None
    path.unlink(missing_ok=True)
    if blob is not None and blob.name and blob.parent.name == "blobs":
        blob.unlink(missing_ok=True)


def model_problem(folder, drop=False):
    """On a Mac with the 8-bit model: the first file in folder that is missing or differs from its pinned size and
    SHA-256, as a sentence, or None. With drop, a file that differs is deleted with its cache blob. Other builds have
    no pinned table."""
    import hashlib
    if not (MAC and QUANT == "8bit"):
        return None
    for name, (size, sha) in json.loads(PINNED.read_text())["files"].items():
        path = Path(folder) / name
        if not path.is_file() or path.stat().st_size != size:
            if drop and path.exists():
                drop_bad(path)
            return f"The medium voice's model file {name} is missing or the wrong size."
        digest = hashlib.sha256()
        with open(path, "rb") as data:
            for block in iter(lambda: data.read(1 << 20), b""):
                digest.update(block)
        if digest.hexdigest() != sha:
            if drop:
                drop_bad(path)
            return f"The medium voice's model file {name} does not match its pinned SHA-256."
    return None


if __name__ == "__main__":
    if sys.argv[1:] == ["--check"]:
        desk.refuse_real_state()
        check_load()
    elif sys.argv[1:] == ["--download"]:
        folder = model_path(download=True)
        if problem := model_problem(folder, drop=True):
            sys.exit(problem + " It was deleted, so running the install again fetches it fresh.")
        print(folder)
    else:
        ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()
