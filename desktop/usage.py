"""Usage facts per turn: token counts and timing, the same small record for every agent.

Each harness puts a Claude Code shaped usage dict on its result message: input_tokens, cache_read_input_tokens,
cache_creation_input_tokens and output_tokens, as Claude Code's own result carries them. A harness that knows the size
of the session's context adds context_tokens. Claude Code gives no context size in its result, so Rook takes it from
the last assistant message of the turn. Rook adds the seconds the agent sat idle before the turn and the seconds to its
first output, keeps the last record in memory for relay.py status, and writes the numbers, never any text, to the
record's usage table. Standard library only. Each harness checks its own parser on a recorded stream line.
"""
from dataclasses import asdict, dataclass, fields


@dataclass(frozen=True)
class TurnUsage:
    """One turn's numbers. None means the agent did not say."""
    input_tokens: int | None = None  # Input the provider did not read from its cache.
    cache_read: int | None = None
    cache_write: int | None = None
    output_tokens: int | None = None
    context_size: int | None = None  # Tokens in the session's context after the turn.
    idle_seconds: float | None = None  # How long the agent sat idle before the turn. None for its first turn.
    first_output_seconds: float | None = None  # From the turn's hand-over to the agent's first output.

    def line(self):
        """One line for relay.py status."""
        def count(value):
            return "unknown" if value is None else f"{value:,}"
        seconds = ("" if self.first_output_seconds is None else f", first output after {self.first_output_seconds} s")
        idle = "" if self.idle_seconds is None else f", idle {round(self.idle_seconds)} s before it"
        return (f"Last turn: input {count(self.input_tokens)}, cache read {count(self.cache_read)}, cache write "
                f"{count(self.cache_write)}, output {count(self.output_tokens)}, context {count(self.context_size)} "
                f"tokens{seconds}{idle}.")

    def as_dict(self):
        return asdict(self)


def _seconds(value):
    return round(float(value), 1) if isinstance(value, (int, float)) and not isinstance(value, bool) and value >= 0 else None


def from_dict(data):
    """Build a TurnUsage from a socket dict, ignoring unknown keys so versions stay compatible."""
    if not isinstance(data, dict):
        return None
    known = {field.name for field in fields(TurnUsage)}
    cleaned = {key: (_seconds(value) if key.endswith("_seconds") else _number(value))
               for key, value in data.items() if key in known}
    return TurnUsage(**cleaned)


def _number(value):
    """A token count as an int, or None for anything that is not a count."""
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None


def claude_shape(input_tokens=None, cache_read=None, cache_write=None, output_tokens=None, context=None):
    """The usage dict a harness puts on its result, in Claude Code's own keys, with only the counts it knows."""
    shaped = {"input_tokens": _number(input_tokens), "cache_read_input_tokens": _number(cache_read),
              "cache_creation_input_tokens": _number(cache_write), "output_tokens": _number(output_tokens),
              "context_tokens": _number(context) or None}
    return {key: value for key, value in shaped.items() if value is not None}


def from_acp(usage, context=None):
    """Antigravity: the prompt result's usage, in ACP's keys, and the context size from its last usage_update.
    inputTokens is the input the cache did not cover, as the harness's cache-cold line reads it."""
    usage = usage if isinstance(usage, dict) else {}
    return claude_shape(usage.get("inputTokens"), usage.get("cachedReadTokens"), usage.get("cachedWriteTokens"),
                        usage.get("outputTokens"), context)


def from_codex(token_usage, before=None, context=None):
    """Codex: thread/tokenUsage/updated's running total, less the total at the end of the turn before (before), so a
    turn of many model calls counts them all. Its inputTokens counts the cached input too, so the cached part is taken
    out, as Claude Code counts it. OpenAI's cache has no write count. A turn with no new counts gives {}."""
    total = (token_usage or {}).get("total") if isinstance(token_usage, dict) else None
    if not isinstance(total, dict) or total == before:
        return {}
    before = before if isinstance(before, dict) else {}

    def spent(key):
        now, was = _number(total.get(key)), _number(before.get(key)) or 0
        return now - was if now is not None and now >= was else now
    given, cached = spent("inputTokens"), spent("cachedInputTokens")
    fresh = given - (cached or 0) if given is not None and given >= (cached or 0) else given
    last = token_usage.get("last") if isinstance(token_usage.get("last"), dict) else {}
    return claude_shape(fresh, cached, None, spent("outputTokens"), context or last.get("totalTokens"))


def from_pi(steps):
    """Pi: the usage of each assistant message of the turn, in pi-ai's keys, summed. The last message's total is the
    context size."""
    steps = [step for step in steps or () if isinstance(step, dict)]
    if not steps:
        return {}

    def total(key):
        counts = [_number(step.get(key)) for step in steps]
        return sum(c for c in counts if c is not None) if any(c is not None for c in counts) else None
    return claude_shape(total("input"), total("cacheRead"), total("cacheWrite"), total("output"),
                        steps[-1].get("totalTokens"))


def step_context(message):
    """The context size an assistant message of Claude Code shows: what its call read and wrote, or None."""
    usage = ((message or {}).get("message") or {}).get("usage") if isinstance(message, dict) else None
    if not isinstance(usage, dict):
        return None
    counts = [_number(usage.get(key)) for key in ("input_tokens", "cache_read_input_tokens",
                                                  "cache_creation_input_tokens", "output_tokens")]
    return sum(c for c in counts if c is not None) if any(c is not None for c in counts) else None


def turn_usage(result, context=None, idle_seconds=None, first_output_seconds=None):
    """The TurnUsage of a result message: its usage dict, a context size from the stream when the result has none,
    and Rook's own two times."""
    usage = (result or {}).get("usage") if isinstance(result, dict) else None
    usage = usage if isinstance(usage, dict) else {}
    return TurnUsage(_number(usage.get("input_tokens")), _number(usage.get("cache_read_input_tokens")),
                     _number(usage.get("cache_creation_input_tokens")), _number(usage.get("output_tokens")),
                     _number(usage.get("context_tokens")) or context,
                     None if idle_seconds is None else round(idle_seconds, 1),
                     None if first_output_seconds is None else round(first_output_seconds, 1))
