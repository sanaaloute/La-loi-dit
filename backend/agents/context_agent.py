"""Context Agent.

Assembles the conversation window so context survives long conversations,
server restarts and workflow interruptions.  Uses the ``load_conversation_buffer``
tool (a thin wrapper around the memory store).
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

from backend.agents.agent import Agent
from backend.agents.tools import TOOL_REGISTRY, ToolCall, execute_tool_calls
from backend.agents.tools.base import tool
from backend.agents.tools.registry import register_tool
from backend.core.config import get_settings
from backend.core.context import AppContext
from backend.core.state import GraphState


class LoadConversationBufferArgs(BaseModel):
    session_id: str
    # Default window size comes from settings (context_buffer_limit); the
    # context agent always passes its own limit explicitly.
    limit: int = Field(default_factory=lambda: get_settings().context_buffer_limit)


@tool("load_conversation_buffer", "Load the recent conversation window for a session.")
async def load_conversation_buffer(ctx: Any, state: Any, args: LoadConversationBufferArgs) -> list[dict[str, Any]]:
    from backend.core.models import plain_message_content

    max_chars = ctx.settings.context_message_max_chars
    # Past assistant answers get a much tighter cap than user turns: they are
    # orientation context, not a template to parrot. Full-length prior answers
    # in the prompt caused in-session answer contamination.
    assistant_max = getattr(ctx.settings, "context_assistant_max_chars", 400)
    buffer: list[dict[str, Any]] = []
    if ctx.memory is not None and args.session_id:
        messages = await ctx.memory.load_buffer(args.session_id, limit=args.limit)
        buffer = [
            {
                "role": m.role,
                "content": plain_message_content(m.content)[
                    : max_chars if m.role == "user" else assistant_max
                ],
            }
            for m in messages
        ]
    return buffer


register_tool(load_conversation_buffer)


def format_memory_sections(state: Any, *, max_entry_chars: int) -> str:
    """Render the conversation window and recalled memories as prompt sections.

    Consumed by the reasoning, reflection and response prompts so loaded
    short-term context and long-term memories actually shape the answer.
    Returns an empty string when both are empty.
    """
    sections: list[str] = []
    conversation = [
        m for m in state.get("conversation_context", []) if m.get("content", "").strip()
    ]
    if conversation:
        lines = [
            f"[{'utilisateur' if m.get('role') == 'user' else 'assistant'}] "
            f"{m['content'][:max_entry_chars]}"
            for m in conversation
        ]
        sections.append("Conversation précédente:\n" + "\n".join(lines))
    memories = [m for m in state.get("memories", []) if m.get("content", "").strip()]
    semantic = [m for m in memories if m.get("kind") == "semantic"]
    summaries = [m for m in memories if m.get("kind") != "semantic"]
    if semantic:
        lines = [f"- {m['content'][:max_entry_chars]}" for m in semantic]
        sections.append(
            "Souvenirs pertinents (mémoire long terme — éléments déjà déclarés par l'utilisateur, "
            "à ne pas présenter comme prouvés par une pièce):\n" + "\n".join(lines)
        )
    if summaries:
        lines = [f"- {m['content'][:max_entry_chars]}" for m in summaries]
        sections.append("Souvenirs pertinents (résumés de conversations antérieures — orientation):\n" + "\n".join(lines))
    return "\n\n".join(sections)


class ContextAgent(Agent):
    """Loads conversation context for the current session."""

    name = "context_agent"
    system_prompt = (
        "You are the context agent. Load the recent conversation history so that "
        "subsequent agents can produce coherent, multi-turn answers."
    )

    async def run(self, state: GraphState, ctx: AppContext) -> dict[str, Any]:
        session_id = state.get("session_id", "")
        call = ToolCall(
            name="load_conversation_buffer",
            arguments={"session_id": session_id, "limit": ctx.settings.context_max_turns},
        )
        results = await execute_tool_calls(TOOL_REGISTRY, [call], ctx, state)
        result = results[0]
        buffer = result.output if result.error is None else []
        return {
            "conversation_context": buffer,
            "trace": [*state.get("trace", []), f"context_agent: {len(buffer)} messages in window"],
            "errors": [*state.get("errors", []), f"context_agent: {result.error}"] if result.error else [],
        }


context_agent_node = ContextAgent().run
