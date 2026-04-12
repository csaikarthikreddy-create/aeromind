"""LangGraph checkpoint saver for human-in-the-loop (interrupt/resume)."""

from __future__ import annotations

import warnings

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.memory import InMemorySaver

from aeromind.config import settings

# One saver per process so HTTP run + resume hit the same store (`thread_id` = workflow_id).
_memory_saver: InMemorySaver | None = None


def get_checkpointer() -> BaseCheckpointSaver:
    """Checkpointer for `graph.compile(checkpointer=...)`.

    Uses **in-memory** checkpoints so `ainvoke` works with async graph nodes and
    `interrupt()`. The instance is **process-singleton**: `/v1/workflows/run` and
    `/v1/workflows/{id}/resume` must share the same saver or resume has no checkpoint.

    Sync ``SqliteSaver`` does not implement the async checkpoint API that ``ainvoke``
    requires; durable async SQLite is deferred.

    Set ``AEROMIND_CHECKPOINT_BACKEND=memory`` explicitly; if ``sqlite`` is set, a
    warning is emitted and in-memory checkpoints are used anyway.
    """
    global _memory_saver
    if settings.checkpoint_backend == "sqlite":
        warnings.warn(
            "AEROMIND_CHECKPOINT_BACKEND=sqlite is not supported with async orchestration yet; "
            "using in-memory checkpoints (same process only).",
            UserWarning,
            stacklevel=2,
        )
    if _memory_saver is None:
        _memory_saver = InMemorySaver()
    return _memory_saver
