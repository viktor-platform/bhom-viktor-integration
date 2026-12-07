import asyncio
import json
import queue
import threading
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any, cast

import viktor as vkt
from agents import (
    Agent,
    ItemHelpers,
    MaxTurnsExceeded,
    ModelSettings,
    RunConfig,
    Runner,
    set_default_openai_client,
    set_tracing_disabled,
)
from agents.exceptions import ModelBehaviorError
from agents.items import MessageOutputItem, TResponseInputItem
from agents.run import CallModelData, ModelInputData
from openai import APIConnectionError, APITimeoutError, AsyncOpenAI
from openai.types.responses import ResponseTextDeltaEvent
from openai.types.shared import Reasoning

from agent.tools import TOOL_DISPLAY_NAMES, get_tools
from agent.types import AgentContext

PROMPT_PATH = Path(__file__).resolve().parent / "system_prompt.md"
MAX_AGENT_TURNS = 40
# gpt-oss: low | medium | high, or None to send no reasoning setting.
REASONING_EFFORT: str | None = "medium"
MAX_STREAM_ATTEMPTS = 3  # first try + resumes after a dropped LLM stream
RESUME_DELAYS_S = (3, 10)  # short wait before each resume
FAILED_INPUT_PATH = Path(__file__).resolve().parent.parent / ".last_failed_llm_input.json"


viktor_llm_client = AsyncOpenAI(
    base_url=vkt.ViktorOpenAI.get_base_url(version="v1"),
    api_key=vkt.ViktorOpenAI.get_api_key(),
)

set_default_openai_client(viktor_llm_client, use_for_tracing=False)
set_tracing_disabled(True)


def _is_assistant_text(item: Any) -> bool:
    return isinstance(item, dict) and item.get("role") == "assistant" and item.get("type", "message") == "message"


def _drop_interim_narration(data: CallModelData[Any]) -> ModelInputData:
    """Remove the agent's progress text that sits between its tool calls before the next model call.

    The VIKTOR gpt-oss endpoint drops the stream (ModelBehaviorError, event_count=2) when the input holds an
    assistant text message followed by a function call. The user has already seen that text; final answers
    (assistant text with no tool call after it in the same turn) stay, so follow-up questions keep their context.
    """
    items = list(data.model_data.input)
    kept = []
    for index, item in enumerate(items):
        if _is_assistant_text(item):
            later = items[index + 1:]
            next_user = next((i for i, x in enumerate(later) if isinstance(x, dict) and x.get("role") == "user"),
                             len(later))
            if any(isinstance(x, dict) and x.get("type") == "function_call" for x in later[:next_user]):
                continue
        kept.append(item)
    return ModelInputData(input=kept, instructions=data.model_data.instructions)


RUN_CONFIG = RunConfig(call_model_input_filter=_drop_interim_narration)


class WorkflowAgentRuntime:
    def __init__(self) -> None:
        self._agent: Agent[AgentContext] | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._loop_thread: threading.Thread | None = None
        self._state_lock = threading.Lock()

    @staticmethod
    def _extract_call_id(raw: Any) -> str | None:
        if isinstance(raw, dict):
            value = raw.get("call_id") or raw.get("id") or raw.get("tool_call_id")
            return str(value) if value else None
        for attr in ("call_id", "id", "tool_call_id"):
            value = getattr(raw, attr, None)
            if value:
                return str(value)
        return None

    @staticmethod
    def _extract_tool_name(raw: Any) -> str:
        if isinstance(raw, dict):
            if raw.get("name"):
                return str(raw["name"])
            fn = raw.get("function")
            if isinstance(fn, dict) and fn.get("name"):
                return str(fn["name"])
            if raw.get("tool_name"):
                return str(raw["tool_name"])
        for attr in ("name", "tool_name", "function_name"):
            value = getattr(raw, attr, None)
            if value:
                return str(value)
        fn = getattr(raw, "function", None)
        if fn is not None and getattr(fn, "name", None):
            return str(fn.name)
        return "tool"

    @staticmethod
    def _usage_note(result: Any) -> str:
        """Token usage of the last run and the size of its input, to diagnose dropped LLM streams."""
        try:
            usage = result.context_wrapper.usage
            size = len(json.dumps(result.to_input_list(), default=str))
            return (f"{usage.requests} LLM requests, {usage.input_tokens} input tokens, "
                    f"{usage.output_tokens} output tokens, conversation {size} characters")
        except Exception as error:
            return f"usage unavailable ({type(error).__name__})"

    @staticmethod
    def _normalize_stream_text(text: str) -> str:
        return " ".join(text.split()).strip()

    def _get_agent(self) -> Agent[AgentContext]:
        with self._state_lock:
            if self._agent is None:
                self._agent = Agent[AgentContext](
                    name="Revit Clash Assistant",
                    model="openai.gpt-oss-120b",
                    model_settings=(ModelSettings(reasoning=Reasoning(effort=REASONING_EFFORT)) if REASONING_EFFORT
                                    else ModelSettings()),
                    instructions=PROMPT_PATH.read_text(encoding="utf-8"),
                    tools=get_tools(),
                )
            return self._agent

    def _ensure_loop(self) -> asyncio.AbstractEventLoop:
        with self._state_lock:
            if self._loop is not None and self._loop.is_running():
                return self._loop

            loop = asyncio.new_event_loop()
            started = threading.Event()

            def run_loop() -> None:
                asyncio.set_event_loop(loop)
                loop.call_soon(started.set)
                loop.run_forever()

            loop_thread = threading.Thread(
                target=run_loop,
                name="agent-loop",
                daemon=True,
            )
            self._loop = loop
            self._loop_thread = loop_thread
            loop_thread.start()
            if not started.wait(timeout=5):
                raise RuntimeError("Agent event loop did not start.")
            return loop

    async def _produce(
        self,
        chat_history: list[TResponseInputItem],
        *,
        context: AgentContext,
        show_tool_progress: bool,
        output_queue: queue.Queue[object],
        sentinel: object,
    ) -> None:
        call_id_to_name: dict[str, str] = {}
        pending_assistant_message: str | None = None
        streamed_text = ""
        answered = False  # did the model write any text after its last tool call?
        run_input = chat_history
        try:
            for attempt in range(1, MAX_STREAM_ATTEMPTS + 1):
                agent = self._get_agent()
                result = Runner.run_streamed(
                    agent,
                    input=run_input,
                    context=context,
                    max_turns=MAX_AGENT_TURNS,
                    run_config=RUN_CONFIG,
                )
                try:
                    async for event in result.stream_events():
                        if event.type == "raw_response_event" and isinstance(event.data, ResponseTextDeltaEvent):
                            if event.data.delta:
                                answered = True
                                streamed_text += event.data.delta
                                output_queue.put(event.data.delta)
                            continue

                        if not show_tool_progress or event.type != "run_item_stream_event":
                            continue

                        item = event.item
                        raw = getattr(item, "raw_item", None)

                        if event.name == "message_output_created" and isinstance(item, MessageOutputItem):
                            text = ItemHelpers.text_message_output(item).strip()
                            if text and self._normalize_stream_text(text) != self._normalize_stream_text(streamed_text):
                                pending_assistant_message = text
                            else:
                                pending_assistant_message = None
                            streamed_text = ""
                            continue

                        if event.name == "tool_called":
                            if pending_assistant_message:
                                output_queue.put(f"\n\n{pending_assistant_message}\n\n")
                                pending_assistant_message = None
                            call_id = self._extract_call_id(raw)
                            tool_name = self._extract_tool_name(raw)
                            if call_id:
                                call_id_to_name[call_id] = tool_name
                            display_name = TOOL_DISPLAY_NAMES.get(tool_name, tool_name)
                            output_queue.put(f"\n\n> Running **{display_name}**\n")
                            answered = False
                            continue

                        if event.name == "tool_output":
                            call_id = self._extract_call_id(raw)
                            tool_name = call_id_to_name.get(call_id or "", "tool")
                            display_name = TOOL_DISPLAY_NAMES.get(tool_name, tool_name)
                            output_queue.put(f"\n> Done **{display_name}**\n\n")
                    break
                except (ModelBehaviorError, APIConnectionError, APITimeoutError) as exc:
                    # The VIKTOR LLM stream sometimes ends before response.completed. Resume from the items this
                    # run already produced (completed tool calls and their outputs) and tell the model what failed.
                    if attempt == MAX_STREAM_ATTEMPTS:
                        raise
                    try:  # keep the input that broke the stream, for diagnosis
                        FAILED_INPUT_PATH.write_text(json.dumps({"error": str(exc), "input": result.to_input_list()},
                                                                default=str, ensure_ascii=False), encoding="utf-8")
                    except Exception:
                        pass
                    run_input = result.to_input_list() + [{
                        "role": "user",
                        "content": (f"[App note, not from the user] Your previous response failed: "
                                    f"{type(exc).__name__}: {str(exc)[:300]}. Continue from the tool results above; "
                                    "do not repeat tool calls that already completed."),
                    }]
                    streamed_text = ""
                    delay = RESUME_DELAYS_S[min(attempt, len(RESUME_DELAYS_S)) - 1]
                    output_queue.put(f"\n\n> *Model stream dropped, resuming in {delay} s...*\n\n")
                    await asyncio.sleep(delay)

        except MaxTurnsExceeded:
            output_queue.put(
                "\n\nThe agent exceeded the allowed number of turns. "
                "Try a smaller request or split the workflow into fewer tool calls.\n"
            )
        except Exception as exc:  # LLM timeouts / connection errors must reach the user, not end the stream silently
            answered = True
            output_queue.put(f"\n\nThe language model call failed ({type(exc).__name__}: {exc}). Results so far "
                             "are in \"Clash results\" and \"Clash 3D\"; ask again to continue.\n")
        finally:
            print("LLM usage:", self._usage_note(locals().get("result")), flush=True)
            if pending_assistant_message:
                output_queue.put(f"\n\n{pending_assistant_message}\n\n")
                answered = True
            if not answered:
                output_queue.put("\n\nThe agent stopped without a written answer. The tool results are saved in "
                                 "\"Clash results\" and \"Clash 3D\"; ask \"summarise the results\" to get it.\n")
            output_queue.put(sentinel)

    @staticmethod
    def _stream_output(
        output_queue: queue.Queue[object],
        sentinel: object,
        on_done: Callable[[], None] | None,
    ) -> Iterator[str]:
        while True:
            item = output_queue.get()
            if item is sentinel:
                break
            yield cast(str, item)
        if on_done:
            on_done()

    def stream(
        self,
        chat_history: list[TResponseInputItem],
        *,
        context: AgentContext | None = None,
        on_done: Callable[[], None] | None = None,
        show_tool_progress: bool = True,
    ) -> Iterator[str]:
        output_queue: queue.Queue[object] = queue.Queue()
        sentinel = object()
        loop = self._ensure_loop()
        asyncio.run_coroutine_threadsafe(
            self._produce(
                chat_history,
                context=context or AgentContext(),
                show_tool_progress=show_tool_progress,
                output_queue=output_queue,
                sentinel=sentinel,
            ),
            loop,
        )
        return self._stream_output(output_queue, sentinel, on_done)

    def close(self) -> None:
        with self._state_lock:
            loop = self._loop
            loop_thread = self._loop_thread
            self._loop = None
            self._loop_thread = None

        if loop is None:
            return
        if loop.is_running():
            loop.call_soon_threadsafe(loop.stop)
        if loop_thread is not None and loop_thread is not threading.current_thread():
            loop_thread.join(timeout=5)
        if not loop.is_running() and not loop.is_closed():
            loop.close()


workflow_agent_runtime = WorkflowAgentRuntime()
