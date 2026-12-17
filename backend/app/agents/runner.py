"""Runs one agent invocation with hard limits.

A ``ModelRunner`` takes a system prompt, a user prompt, plain Python tools and a
Pydantic output type, and returns a validated output plus a record of every tool
call. ``StrandsRunner`` does this with a real Strands agent; tests substitute a
fake runner. Limits: Strands turn limit and structured-output attempt limit, a
wall-clock timeout (the agent is cancelled when it fires) and an external
cancel signal.
"""
from __future__ import annotations

import functools
import inspect
import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from dataclasses import dataclass, field
from typing import Any, Callable, Protocol

from pydantic import BaseModel

from app.config import Settings


class AgentTimeout(RuntimeError):
    pass


class AgentCancelled(RuntimeError):
    pass


class AgentLimitReached(RuntimeError):
    pass


class ToolBudgetExceeded(RuntimeError):
    pass


@dataclass
class ToolCall:
    name: str
    args: dict
    output: str
    duration_ms: float
    error: str | None = None


@dataclass
class RunnerResult:
    output: BaseModel
    tool_calls: list[ToolCall]
    duration_ms: float
    usage: dict = field(default_factory=dict)
    stop_reason: str | None = None
    text: str = ""


class ModelRunner(Protocol):
    provider: str
    model: str | None

    def run(self, *, system: str, prompt: str, tools: list[Callable[..., str]], output_type: type[BaseModel],
            timeout_s: float, max_turns: int, max_tool_calls: int,
            cancel: threading.Event | None) -> RunnerResult: ...


def recorded(fn: Callable[..., str], calls: list[ToolCall], budget: int, cancel: threading.Event | None):
    """Wrap a tool so each call is timed, recorded, bounded and cancellable."""

    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        if cancel is not None and cancel.is_set():
            raise AgentCancelled("cancelled before tool call")
        if len(calls) >= budget:
            raise ToolBudgetExceeded(f"tool-call budget of {budget} reached")
        t0 = time.perf_counter()
        try:
            out = fn(*args, **kwargs)
            calls.append(ToolCall(fn.__name__, _args(fn, args, kwargs), _clip(out), (time.perf_counter() - t0) * 1000))
            return out
        except Exception as exc:
            calls.append(ToolCall(fn.__name__, _args(fn, args, kwargs), "", (time.perf_counter() - t0) * 1000,
                                  f"{type(exc).__name__}: {exc}"[:300]))
            raise

    wrapper.__signature__ = inspect.signature(fn)  # type: ignore[attr-defined]
    return wrapper


def _args(fn, args, kwargs) -> dict:
    try:
        return dict(inspect.signature(fn).bind(*args, **kwargs).arguments)
    except TypeError:
        return {"args": list(args), **kwargs}


def _clip(out: Any, n: int = 2000) -> str:
    s = out if isinstance(out, str) else json.dumps(out, default=str)
    return s if len(s) <= n else s[:n] + "…"


class StrandsRunner:
    """Real model execution through Strands Agents on the configured provider."""

    def __init__(self, settings: Settings):
        from app.agents.providers import ProviderUnavailable, build_model, provider_status

        st = provider_status(settings)
        if settings.active_provider == "deterministic" or not st.available:
            raise ProviderUnavailable(st.reason or "provider unavailable")
        self.settings = settings
        self.provider = settings.active_provider
        self.model = settings.active_model
        self._build = lambda: build_model(settings)

    def run(self, *, system, prompt, tools, output_type, timeout_s, max_turns, max_tool_calls, cancel):
        from strands import Agent, tool

        from app.agents.providers import clean_output, system_prompt

        calls: list[ToolCall] = []
        stop = threading.Event()
        wrapped = [tool(recorded(t, calls, max_tool_calls, stop)) for t in tools]
        agent = Agent(model=self._build(), system_prompt=system_prompt(self.settings, system), tools=wrapped,
                      callback_handler=None)
        t0 = time.perf_counter()

        def invoke():
            return agent(prompt, structured_output_model=output_type, cancel_signal=stop,
                         limits={"turns": max_turns, "structured_output_attempts": 2})

        watcher_done = threading.Event()

        def watch_cancel():
            while not watcher_done.wait(0.2):
                if cancel is not None and cancel.is_set():
                    stop.set()
                    return

        threading.Thread(target=watch_cancel, daemon=True).start()
        pool = ThreadPoolExecutor(max_workers=1)
        fut = pool.submit(invoke)
        try:
            result = fut.result(timeout=timeout_s)
        except FutureTimeout as exc:
            stop.set()  # ask Strands to stop; the HTTP client timeout bounds the rest
            raise AgentTimeout(f"no answer within {timeout_s:.0f} s") from exc
        finally:
            watcher_done.set()
            pool.shutdown(wait=False, cancel_futures=True)
        if cancel is not None and cancel.is_set():
            raise AgentCancelled("cancelled by coordinator")
        stop_reason = str(getattr(result, "stop_reason", "") or "")
        if stop_reason.startswith("limit_"):
            raise AgentLimitReached(stop_reason)
        out = getattr(result, "structured_output", None)
        if not isinstance(out, output_type):
            raise ValueError(f"model did not return a valid {output_type.__name__}")
        usage = dict(getattr(result.metrics, "accumulated_usage", {}) or {})
        return RunnerResult(output=out, tool_calls=calls, duration_ms=(time.perf_counter() - t0) * 1000,
                            usage=usage, stop_reason=stop_reason, text=clean_output(str(result))[:1500])
