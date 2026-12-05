"""Register daemon state only after Uvicorn has opened its listening socket."""

from __future__ import annotations

import os
import socket
from typing import Any

import uvicorn

from openjarvis.cli.daemon_cmd import clear_server_state, record_server_state


class DaemonServer(uvicorn.Server):
    async def startup(self, sockets: list[socket.socket] | None = None) -> None:
        await super().startup(sockets=sockets)
        if not self.started:
            return
        listener = next(
            sock for server in self.servers for sock in (server.sockets or [])
        )
        host, port = listener.getsockname()[:2]
        try:
            record_server_state(os.getpid(), host, port)
        except Exception as exc:
            # State recording is for local `jarvis start/status` bookkeeping.
            # A failure here (e.g. filesystem permission in a container) must
            # not take down a healthy server that is already listening —
            # Render's health check would then fail and the deploy would be
            # reported as `Exited 128` with no application logs.
            import logging

            logging.getLogger(__name__).warning(
                "Failed to record server state (%s); continuing without it", exc
            )


def run_server(app: Any, *, host: str, port: int, log_level: str = "info") -> None:
    server = DaemonServer(
        uvicorn.Config(app, host=host, port=port, log_level=log_level)
    )
    try:
        server.run()
    finally:
        # Includes startup failure: remove a parent-created pending entry, but
        # never an entry belonging to a different server process.
        clear_server_state(os.getpid())
