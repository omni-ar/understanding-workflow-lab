"""The trusted side of the MCP boundary: launch a server for one user and talk to it.

The launcher runs on the user's behalf. It reads that user's saved session token and passes
it to a new server process through the environment. The token never appears in a protocol
message, so neither an MCP client's model nor anything reading the message trace sees it.
"""

from __future__ import annotations

import os
import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path
from types import TracebackType
from typing import Any, TextIO

from mcp import Client, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.shared.message import SessionMessage

from engflow.domain import validation
from engflow.errors import AuthenticationError
from engflow.security import identity
from engflow.store import db


def token_file(home: Path, user_id: str) -> Path:
    return home / "sessions" / f"{validation.identifier(user_id, 'user id')}.token"


def check_session(home: Path, user_id: str) -> None:
    """Fail with a clear message before starting a server that would only reject the token."""
    path = token_file(home, user_id)
    if not path.is_file():
        raise AuthenticationError(f"no saved session; run 'engflow login {user_id}'")
    conn = db.connect(home / "engflow.db")
    try:
        identity.authenticate(conn, path.read_text(encoding="utf-8").strip())
    except AuthenticationError as error:
        raise AuthenticationError(
            f"the saved session for {user_id} has expired or was revoked (sessions last "
            f"{identity.SESSION_LIFETIME}); run 'engflow login {user_id}'"
        ) from error
    finally:
        conn.close()


def server_parameters(home: Path, user_id: str) -> StdioServerParameters:
    """Command line and environment for a server acting as `user_id`.

    Do not print or log the returned object: its environment holds the session token.
    """
    path = token_file(home, user_id)
    if not path.is_file():
        raise AuthenticationError(f"no saved session; run 'engflow login {user_id}'")
    env = {
        "ENGFLOW_HOME": str(home),
        "ENGFLOW_SESSION_TOKEN": path.read_text(encoding="utf-8").strip(),
        "PYTHONIOENCODING": "utf-8",
    }
    # The SDK passes the child only an allow-list of variables. Forward PYTHONPATH so the
    # server runs the same engflow code as this launcher, not some other installed copy.
    if "PYTHONPATH" in os.environ:
        env["PYTHONPATH"] = os.environ["PYTHONPATH"]
    return StdioServerParameters(
        command=sys.executable, args=["-m", "engflow.tools.server"], env=env
    )


@dataclass
class Trace:
    """Every JSON-RPC message crossing the boundary, in order, as plain JSON."""

    messages: list[dict[str, Any]] = field(default_factory=list)

    def record(self, direction: str, item: SessionMessage | Exception) -> None:
        if isinstance(item, Exception):
            self.messages.append({"direction": direction, "transport_error": type(item).__name__})
        else:
            body = item.message.model_dump(mode="json", by_alias=True, exclude_none=True)
            self.messages.append({"direction": direction, "message": body})


class _TapRead:
    def __init__(self, inner: Any, trace: Trace) -> None:
        self._inner, self._trace = inner, trace

    async def receive(self) -> SessionMessage | Exception:
        item: SessionMessage | Exception = await self._inner.receive()
        self._trace.record("server->client", item)
        return item

    async def aclose(self) -> None:
        await self._inner.aclose()

    def __aiter__(self) -> _TapRead:
        return self

    async def __anext__(self) -> SessionMessage | Exception:
        item: SessionMessage | Exception = await self._inner.__anext__()
        self._trace.record("server->client", item)
        return item

    async def __aenter__(self) -> _TapRead:
        await self._inner.__aenter__()
        return self

    async def __aexit__(
        self,
        kind: type[BaseException] | None,
        error: BaseException | None,
        tb: TracebackType | None,
    ) -> bool | None:
        result: bool | None = await self._inner.__aexit__(kind, error, tb)
        return result


class _TapWrite:
    def __init__(self, inner: Any, trace: Trace) -> None:
        self._inner, self._trace = inner, trace

    async def send(self, item: SessionMessage, /) -> None:
        self._trace.record("client->server", item)
        await self._inner.send(item)

    async def aclose(self) -> None:
        await self._inner.aclose()

    async def __aenter__(self) -> _TapWrite:
        await self._inner.__aenter__()
        return self

    async def __aexit__(
        self,
        kind: type[BaseException] | None,
        error: BaseException | None,
        tb: TracebackType | None,
    ) -> bool | None:
        result: bool | None = await self._inner.__aexit__(kind, error, tb)
        return result


@asynccontextmanager
async def _traced_stdio(
    parameters: StdioServerParameters, trace: Trace, errlog: TextIO
) -> AsyncIterator[tuple[Any, Any]]:
    async with stdio_client(parameters, errlog=errlog) as (read, write):
        yield _TapRead(read, trace), _TapWrite(write, trace)


@asynccontextmanager
async def connect(
    home: Path,
    user_id: str,
    *,
    trace: Trace | None = None,
    errlog: TextIO = sys.stderr,
    timeout_seconds: float = 30.0,
) -> AsyncIterator[Client]:
    """Start a server process for one user and yield a connected MCP client."""
    check_session(home, user_id)
    parameters = server_parameters(home, user_id)
    transport = _traced_stdio(parameters, trace or Trace(), errlog)
    async with Client(transport, read_timeout_seconds=timeout_seconds) as client:
        yield client
