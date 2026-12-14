from __future__ import annotations

from asyncio import CancelledError
from pathlib import Path
from threading import Event

from riffle.models import (
    DEFAULT_OWNER_ID,
    GenerationError,
    GenerationResult,
    TimeWindow,
)
from riffle.plugin import PluginManager, default_plugin_manager
from riffle.store import list_changes, list_sources, upsert_changes


def generate_changes(
    window: TimeWindow,
    source_ids: list[int] | None = None,
    limit: int = 100,
    db_path: Path | None = None,
    plugin_manager: PluginManager | None = None,
    *,
    owner_id: str | None = DEFAULT_OWNER_ID,
    cancelled: Event | None = None,
) -> GenerationResult:
    """Use owner_id=None only for internal all-owner refreshes."""
    manager = plugin_manager or default_plugin_manager()
    sources = list_sources(enabled=True, db_path=db_path, owner_id=owner_id)
    if source_ids is not None:
        requested_ids = set(source_ids)
        sources = [source for source in sources if source.id in requested_ids]

    errors: list[GenerationError] = []
    for source in sources:
        if cancelled is not None and cancelled.is_set():
            raise CancelledError
        try:
            plugin = manager.get(source.plugin)
            changes = plugin.fetch(source, window)
            if cancelled is not None and cancelled.is_set():
                raise CancelledError
            upsert_changes(source.id, changes, db_path=db_path, owner_id=source.owner_id)
        except Exception as exc:
            errors.append(
                GenerationError(
                    source_id=source.id,
                    source_name=source.name,
                    plugin=source.plugin,
                    message=str(exc),
                )
            )

    return GenerationResult(
        window=window,
        changes=list_changes(window=window, source_ids=[source.id for source in sources], limit=limit, db_path=db_path, owner_id=owner_id),
        errors=errors,
    )
