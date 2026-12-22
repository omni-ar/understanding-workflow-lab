"""Command line for the deterministic engine. Results are JSON on stdout.

`--as NAME` chooses which saved session token to present. It is not a claim of identity:
without a token that `login` obtained using that user's passcode, the command is refused.
"""

from __future__ import annotations

import argparse
import getpass
import json
import os
import sqlite3
import sys
from collections.abc import Callable, Sequence
from dataclasses import asdict, is_dataclass
from pathlib import Path
from typing import Any

from engflow import seed as seeding
from engflow.context import Context
from engflow.domain import validation
from engflow.errors import (
    AccessDeniedError,
    AmbiguousReferenceError,
    AuthenticationError,
    EngflowError,
    InvalidInputError,
    NotReadyError,
    StoreError,
)
from engflow.security import identity
from engflow.store import db
from engflow.workflows import changes, impact, membership, publication, queries, structure

EXIT_OK, EXIT_FAILED, EXIT_USAGE, EXIT_DENIED, EXIT_REFUSED = 0, 1, 2, 3, 4

Handler = Callable[[Context, argparse.Namespace], object]


def home() -> Path:
    return Path(os.environ.get("ENGFLOW_HOME", "var")).resolve()


def _database() -> Path:
    return home() / "engflow.db"


def _token_file(user_id: str) -> Path:
    return home() / "sessions" / f"{validation.identifier(user_id, 'user id')}.token"


def _open() -> sqlite3.Connection:
    if not _database().is_file():
        raise StoreError("no database yet; run 'engflow seed'")
    conn = db.connect(_database())
    db.migrate(conn)
    return conn


def _context(conn: sqlite3.Connection, user_id: str) -> Context:
    path = _token_file(user_id)
    if not path.is_file():
        raise AuthenticationError(f"no saved session; run 'engflow login {user_id}'")
    return Context(conn, identity.authenticate(conn, path.read_text(encoding="utf-8").strip()))


def _emit(value: object) -> None:
    plain: Any = value
    if is_dataclass(value) and not isinstance(value, type):
        plain = asdict(value)
    elif isinstance(value, tuple):
        plain = [asdict(item) for item in value]
    # ASCII output also neutralises terminal control characters inside record text.
    print(json.dumps(plain, indent=2, ensure_ascii=True))


def _seed(args: argparse.Namespace) -> object:
    path = _database()
    if path.exists():
        if not args.reset:
            raise StoreError(f"{path} exists; pass --reset to delete and recreate it")
        if not db.is_engflow_database(path):
            raise StoreError(f"{path} was not created by engflow; not deleting it")
        for suffix in ("", "-wal", "-shm"):
            path.with_name(path.name + suffix).unlink(missing_ok=True)
        for token in (home() / "sessions").glob("*.token"):
            token.unlink()
    path.parent.mkdir(parents=True, exist_ok=True)
    fixture = seeding.load_fixture()
    conn = db.connect(path)
    try:
        db.migrate(conn)
        passcodes = seeding.seed(conn, fixture)
    finally:
        conn.close()
    credentials = home() / "demo_credentials.json"
    credentials.write_text(json.dumps(passcodes, indent=2), encoding="utf-8")
    return {
        "database": str(path),
        "demo_credentials": str(credentials),
        "parts": len(fixture["parts"]),
        "users": sorted(passcodes),
    }


def _login(args: argparse.Namespace) -> object:
    path = _token_file(args.user)
    if args.passcode_stdin:
        # Windows PowerShell puts a byte-order mark in front of piped text.
        passcode = sys.stdin.buffer.readline().decode("utf-8-sig").rstrip("\r\n")
    else:
        passcode = getpass.getpass(f"Demo passcode for {args.user}: ")
    conn = _open()
    try:
        token = identity.login(conn, args.user, passcode)
    finally:
        conn.close()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(token, encoding="utf-8")
    return {"logged_in": args.user, "note": "demo authentication, not production SSO"}


def _logout(ctx: Context, args: argparse.Namespace) -> object:
    identity.logout(ctx.conn, ctx.actor)
    _token_file(args.actor).unlink(missing_ok=True)
    return {"logged_out": ctx.actor.user_id}


def _grant(ctx: Context, args: argparse.Namespace) -> object:
    membership.grant_role(ctx, args.project, args.user, args.role)
    return {"granted": args.role, "to": args.user, "in": args.project}


def _change_create(ctx: Context, args: argparse.Namespace) -> object:
    items = []
    for pair in args.replace:
        old, separator, new = pair.partition(":")
        if not separator or not new:
            raise InvalidInputError("--replace must look like OLD_REVISION:NEW_REVISION")
        items.append(changes.Replacement(old or None, new))
    return changes.create_change(ctx, args.project, args.title, items, args.key)


def _verify(ctx: Context, args: argparse.Namespace) -> object:
    result = publication.verify_publication(ctx, args.id)
    return {"publication_id": result.publication_id, "ok": result.ok, "checks": result.checks}


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="engflow", description=__doc__.split("\n")[0])
    top = parser.add_subparsers(dest="command", required=True)

    def command(group: Any, name: str, help_text: str, handler: Handler) -> argparse.ArgumentParser:
        sub: argparse.ArgumentParser = group.add_parser(name, help=help_text)
        sub.add_argument("--as", dest="actor", required=True, metavar="USER_ID")
        sub.set_defaults(handler=handler)
        return sub

    def group(name: str, help_text: str) -> Any:
        return top.add_parser(name, help=help_text).add_subparsers(dest="verb", required=True)

    sub = top.add_parser("seed", help="create the local synthetic database")
    sub.add_argument("--reset", action="store_true", help="delete the existing one first")
    sub.set_defaults(offline=_seed)

    sub = top.add_parser("login", help="start a demo session")
    sub.add_argument("user")
    sub.add_argument("--passcode-stdin", action="store_true")
    sub.set_defaults(offline=_login)

    top.add_parser("demo", help="run the scripted end-to-end demonstration")

    try:
        from engflow.tools import cli_mcp
    except ImportError:  # the MCP SDK is optional; the engine works without it
        pass
    else:
        cli_mcp.add_parser(top)
    try:
        from engflow.agent import cli_agent
    except ImportError:  # Strands is optional too
        pass
    else:
        cli_agent.add_parser(top)
        from engflow.eval import cli_eval

        cli_eval.add_parser(top)

    command(top, "logout", "end a demo session", _logout)

    sub = command(
        top, "part", "look up a part by id or name", lambda c, a: queries.get_part(c, a.ref)
    )
    sub.add_argument("ref")

    sub = command(
        top,
        "impact",
        "preview a revision replacement",
        lambda c, a: impact.analyze_impact(c, a.part, a.old, a.new),
    )
    sub.add_argument("--part", required=True, help="part id or name")
    sub.add_argument("--from", dest="old", required=True, metavar="REV")
    sub.add_argument("--to", dest="new", required=True, metavar="REV")

    sub = command(
        top, "document", "read a document revision", lambda c, a: queries.get_document(c, a.id)
    )
    sub.add_argument("id")

    sub = command(
        top,
        "audit",
        "show recent audit events for a project",
        lambda c, a: queries.list_audit(c, a.project, a.limit),
    )
    sub.add_argument("--project", required=True)
    sub.add_argument("--limit", type=int, default=50)

    sub = command(top, "grant-role", "give another user a role in a project", _grant)
    sub.add_argument("--project", required=True)
    sub.add_argument("--user", required=True)
    sub.add_argument("--role", required=True)

    bom = group("bom", "read or edit a bill of materials")
    sub = command(bom, "show", "list children", lambda c, a: queries.get_bom(c, a.id))
    sub.add_argument("id")
    sub = command(
        bom,
        "add",
        "add a child to an in_work assembly",
        lambda c, a: structure.add_bom_edge(
            c, a.id, a.child, a.quantity, expected_version=a.version
        ),
    )
    sub.add_argument("id")
    sub.add_argument("--child", required=True)
    sub.add_argument("--quantity", type=int, required=True)
    sub.add_argument("--version", type=int, required=True)

    revision = group("revision", "engineer-controlled revision states")
    sub = command(
        revision,
        "move",
        "move a revision to another state",
        lambda c, a: structure.transition_revision(c, a.id, a.state, expected_version=a.version),
    )
    sub.add_argument("id")
    sub.add_argument("--state", required=True)
    sub.add_argument("--version", type=int, required=True)

    change = group("change", "change control")
    sub = command(change, "create", "prepare a draft change", _change_create)
    sub.add_argument("--project", required=True)
    sub.add_argument("--title", required=True)
    sub.add_argument("--replace", action="append", required=True, metavar="OLD:NEW")
    sub.add_argument("--key", required=True, help="idempotency key")
    sub = command(change, "show", "show a change", lambda c, a: changes.get_change(c, a.id))
    sub.add_argument("id")
    sub = command(
        change,
        "submit",
        "submit for approval",
        lambda c, a: changes.submit_change(c, a.id, expected_version=a.version),
    )
    sub.add_argument("id")
    sub.add_argument("--version", type=int, required=True)
    sub = command(
        change,
        "decide",
        "approve or reject",
        lambda c, a: changes.decide_change(
            c, a.id, a.decision, a.reason, expected_version=a.version
        ),
    )
    sub.add_argument("id")
    sub.add_argument("--decision", choices=changes.DECISIONS, required=True)
    sub.add_argument("--reason", required=True)
    sub.add_argument("--version", type=int, required=True)
    sub = command(
        change,
        "apply",
        "release the new revisions",
        lambda c, a: changes.apply_change(c, a.id, expected_version=a.version),
    )
    sub.add_argument("id")
    sub.add_argument("--version", type=int, required=True)

    pub = group("publication", "controlled publication")
    sub = command(
        pub,
        "draft",
        "prepare a publication request",
        lambda c, a: publication.draft_publication(c, a.change, a.key, a.document),
    )
    sub.add_argument("--change", required=True)
    sub.add_argument("--document", help="document revision id; needed only if ambiguous")
    sub.add_argument("--key", required=True, help="idempotency key")
    sub = command(
        pub,
        "show",
        "show status, plan and exact preview",
        lambda c, a: publication.get_publication(c, a.id),
    )
    sub.add_argument("id")
    sub = command(
        pub, "submit", "submit for approval", lambda c, a: publication.submit_publication(c, a.id)
    )
    sub.add_argument("id")
    sub = command(
        pub,
        "decide",
        "approve or reject one exact plan",
        lambda c, a: publication.decide_publication(
            c, a.id, a.decision, a.reason, reviewed_hash=a.plan_hash
        ),
    )
    sub.add_argument("id")
    sub.add_argument("--decision", choices=changes.DECISIONS, required=True)
    sub.add_argument("--reason", required=True)
    sub.add_argument("--plan-hash", required=True, help="the plan_hash you reviewed")
    sub = command(
        pub, "publish", "create the approved artifact", lambda c, a: publication.publish(c, a.id)
    )
    sub.add_argument("id")
    sub = command(pub, "verify", "check stored state after publishing", _verify)
    sub.add_argument("id")
    return parser


def _report(error: EngflowError) -> int:
    body: dict[str, object] = {"error": error.code, "message": str(error)}
    if isinstance(error, AmbiguousReferenceError):
        body["candidates"] = error.candidates
    if isinstance(error, NotReadyError):
        body["failures"] = error.failures
    print(json.dumps(body, indent=2, ensure_ascii=True), file=sys.stderr)
    if isinstance(error, (AuthenticationError, AccessDeniedError)):
        return EXIT_DENIED
    return EXIT_FAILED if isinstance(error, StoreError) else EXIT_REFUSED


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        if args.command == "demo":
            from engflow.demo import run_demo

            return run_demo()
        if args.command == "eval":
            from engflow.eval import cli_eval

            return cli_eval.main(args)
        if args.command == "agent":
            from engflow.agent import cli_agent

            return cli_agent.main(args)
        if args.command == "mcp":
            from engflow.tools import cli_mcp

            return cli_mcp.main(args)
        if hasattr(args, "offline"):
            _emit(args.offline(args))
            return EXIT_OK
        conn = _open()
        try:
            _emit(args.handler(_context(conn, args.actor), args))
        finally:
            conn.close()
        return EXIT_OK
    except EngflowError as error:
        return _report(error)


if __name__ == "__main__":
    sys.exit(main())
