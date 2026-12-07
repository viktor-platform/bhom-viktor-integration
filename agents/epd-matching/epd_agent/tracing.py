"""Optional Langfuse tracing of every agent request: LLM calls (with reasoning), tool calls with their
arguments and outputs, rounds and timings.

On when LANGFUSE_PUBLIC_KEY and LANGFUSE_SECRET_KEY are set: in the app's ``.env`` for local development, or as
app variables when published. LANGFUSE_BASE_URL picks the region (default https://cloud.langfuse.com, EU;
US is https://us.cloud.langfuse.com). Off otherwise, and the app behaves the same.

The OpenInference instrumentor replaces the Agents SDK's default trace exporter, so traces go only to Langfuse.
"""

from __future__ import annotations

import contextlib
import logging
import os
from collections.abc import Iterator
from pathlib import Path
from typing import Any

logger = logging.getLogger("epd_agent")
APP_DIR = Path(__file__).resolve().parent.parent
_state: dict[str, Any] = {"ready": False, "client": None}


def client() -> Any | None:
    """The Langfuse client, set up once per process; None when tracing is off or fails to start."""
    if _state["ready"]:
        return _state["client"]
    try:
        from dotenv import load_dotenv

        load_dotenv(APP_DIR / ".env", override=False)
    except ImportError:
        pass
    if not (os.getenv("LANGFUSE_PUBLIC_KEY") and os.getenv("LANGFUSE_SECRET_KEY")):
        return None  # checked again on the next request, so keys added to .env apply without a restart
    _state["ready"] = True
    try:
        from langfuse import get_client
        from openinference.instrumentation.openai_agents import OpenAIAgentsInstrumentor

        OpenAIAgentsInstrumentor().instrument()
        _state["client"] = get_client()
        logger.info("Langfuse tracing on (%s)", os.getenv("LANGFUSE_BASE_URL", "https://cloud.langfuse.com"))
    except Exception as error:  # tracing must never stop the agent
        logger.warning("Langfuse tracing off: %s", error)
        _state["client"] = None
    return _state["client"]


@contextlib.contextmanager
def request_trace(*, name: str, session_id: str, user_message: str, metadata: dict[str, Any],
                  tags: list[str]) -> Iterator[Any]:
    """One Langfuse trace per chat request. Yields the root observation (or None when tracing is off)."""
    langfuse = client()
    if langfuse is None:
        yield None
        return
    from langfuse import propagate_attributes

    try:
        with langfuse.start_as_current_observation(as_type="agent", name=name, input=user_message,
                                                   metadata=metadata) as root:
            with propagate_attributes(session_id=session_id, tags=tags, trace_name=name, metadata={
                    k: str(v)[:200] for k, v in metadata.items()}):
                yield root
    finally:
        try:
            langfuse.flush()
        except Exception as error:
            logger.warning("Langfuse flush failed: %s", error)


def trace_url(root: Any) -> str | None:
    langfuse = client()
    if langfuse is None or root is None:
        return None
    try:
        return langfuse.get_trace_url(trace_id=root.trace_id)
    except Exception:
        return None
