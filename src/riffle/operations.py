"""Local Compose commands. Only the API process owns the database and refresh loop."""

from __future__ import annotations

import asyncio
import json
import os
import sys
from contextlib import asynccontextmanager
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from riffle.refresh import HourlyRefreshLoop


async def _run(loop: HourlyRefreshLoop, command: str) -> dict:
    if command == "export":
        from riffle.store import export_database

        path = await asyncio.to_thread(export_database)
        return {"ok": True, "file": str(path)}
    if command == "status":
        status = loop.status
        return {
            "ok": True,
            "running": status.running,
            "last_started_at": status.last_started_at,
            "last_finished_at": status.last_finished_at,
            "source_errors": len(status.last_errors),
            "last_failed": status.last_failed,
        }
    if command in ("refresh 1d", "refresh 7d", "refresh 30d"):
        if loop.status.running:
            return {"ok": False, "error": "Refresh already in progress"}
        ok = await loop.refresh_once(command.split()[1])
        return {"ok": ok, "source_errors": len(loop.status.last_errors)}
    return {"ok": False, "error": "Unknown operation"}


@asynccontextmanager
async def serve_operations(loop: HourlyRefreshLoop):
    path = os.environ.get("RIFFLE_OPS_SOCKET")
    if not path:
        yield
        return

    import duckdb

    async def handle(
        reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        try:
            command = await asyncio.wait_for(reader.readline(), 5)
            result = await _run(loop, command.decode().strip())
        except (OSError, ValueError, duckdb.Error):
            # Never pass a database error, private feed or token to Job output.
            result = {"ok": False, "error": "Operation failed"}
        writer.write(json.dumps(result, default=str).encode() + b"\n")
        writer.close()

    async with await asyncio.start_unix_server(handle, path, limit=128):
        os.chmod(path, 0o600)
        yield


async def main() -> int:
    reader, writer = await asyncio.open_unix_connection(os.environ["RIFFLE_OPS_SOCKET"])
    writer.write((" ".join(sys.argv[1:]) + "\n").encode())
    reply = await reader.readline()
    writer.close()
    if not reply:
        return 1
    print(reply.decode().strip())
    return 0 if json.loads(reply)["ok"] else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
