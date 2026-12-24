"""Row access. Parameterized SQL only, and no authorization: callers in workflows do that."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass

from engflow.errors import StaleVersionError


@dataclass(frozen=True)
class Part:
    id: str
    project_id: str
    name: str
    kind: str


@dataclass(frozen=True)
class PartRevision:
    id: str
    part_id: str
    project_id: str
    name: str
    kind: str
    revision: str
    lifecycle_state: str
    version: int


@dataclass(frozen=True)
class DocumentRevision:
    id: str
    document_id: str
    project_id: str
    title: str
    revision: str
    status: str
    version: int
    body: str
    content_sha256: str


@dataclass(frozen=True)
class ChangeItem:
    part_id: str
    from_revision_id: str | None
    to_revision_id: str
    pinned_from_version: int | None
    pinned_to_version: int | None


@dataclass(frozen=True)
class Change:
    id: str
    project_id: str
    title: str
    status: str
    version: int
    requested_by: str
    items: tuple[ChangeItem, ...]


@dataclass(frozen=True)
class Publication:
    id: str
    project_id: str
    change_id: str
    document_revision_id: str
    status: str
    version: int
    plan_json: str
    plan_hash: str
    failure_reason: str | None
    requested_by: str


@dataclass(frozen=True)
class Decision:
    id: str
    decision: str
    decided_by: str
    reviewed_hash: str
    reason: str


@dataclass(frozen=True)
class Artifact:
    id: str
    publication_id: str
    document_id: str
    snapshot_version: int
    content: str
    content_sha256: str
    published_by: str
    published_at: str


_PART = "SELECT id, project_id, name, kind FROM parts"
_REVISION = (
    "SELECT r.id, r.part_id, p.project_id, p.name, p.kind, r.revision, r.lifecycle_state, "
    "r.version FROM part_revisions AS r JOIN parts AS p ON p.id = r.part_id"
)
_DOCUMENT = (
    "SELECT r.id, r.document_id, d.project_id, d.title, r.revision, r.status, r.version, "
    "r.body, r.content_sha256 "
    "FROM document_revisions AS r JOIN documents AS d ON d.id = r.document_id"
)


def part(conn: sqlite3.Connection, part_id: str) -> Part | None:
    row = conn.execute(f"{_PART} WHERE id = ?", (part_id,)).fetchone()
    return Part(*row) if row else None


def parts_matching(conn: sqlite3.Connection, text: str) -> list[Part]:
    """Parts whose id equals, or whose name contains, the text (case-insensitive)."""
    rows = conn.execute(
        f"{_PART} WHERE lower(id) = lower(?1) OR instr(lower(name), lower(?1)) > 0 ORDER BY id",
        (text,),
    )
    return [Part(*row) for row in rows]


def all_parts(conn: sqlite3.Connection) -> list[Part]:
    """Every part. Fine for this small catalogue; a large one would use SQLite FTS5."""
    return [Part(*row) for row in conn.execute(f"{_PART} ORDER BY id")]


def open_changes_for_part(
    conn: sqlite3.Connection, part_id: str
) -> list[tuple[str, str, str | None, str]]:
    """(change id, status, from revision, to revision) for unfinished changes to a part."""
    rows = conn.execute(
        "SELECT c.id, c.status, i.from_revision_id, i.to_revision_id "
        "FROM change_items AS i JOIN change_requests AS c ON c.id = i.change_id "
        "WHERE i.part_id = ? AND c.status IN ('draft', 'submitted', 'approved') ORDER BY c.id",
        (part_id,),
    )
    return [(r[0], r[1], r[2], r[3]) for r in rows]


def revisions_of(conn: sqlite3.Connection, part_id: str) -> list[PartRevision]:
    rows = conn.execute(f"{_REVISION} WHERE r.part_id = ? ORDER BY r.revision", (part_id,))
    return [PartRevision(*row) for row in rows]


def revision(conn: sqlite3.Connection, revision_id: str) -> PartRevision | None:
    row = conn.execute(f"{_REVISION} WHERE r.id = ?", (revision_id,)).fetchone()
    return PartRevision(*row) if row else None


def children(conn: sqlite3.Connection, revision_id: str) -> list[tuple[PartRevision, int]]:
    rows = conn.execute(
        "SELECT child_revision_id, quantity FROM bom_edges "
        "WHERE parent_revision_id = ? ORDER BY child_revision_id",
        (revision_id,),
    ).fetchall()
    return [(_required_revision(conn, row[0]), row[1]) for row in rows]


def parents(conn: sqlite3.Connection, revision_id: str) -> list[tuple[PartRevision, int]]:
    rows = conn.execute(
        "SELECT parent_revision_id, quantity FROM bom_edges "
        "WHERE child_revision_id = ? ORDER BY parent_revision_id",
        (revision_id,),
    ).fetchall()
    return [(_required_revision(conn, row[0]), row[1]) for row in rows]


def _required_revision(conn: sqlite3.Connection, revision_id: str) -> PartRevision:
    found = revision(conn, revision_id)
    if found is None:  # foreign keys make this unreachable unless the file was tampered with
        raise sqlite3.IntegrityError(f"dangling part revision {revision_id}")
    return found


def document_revision(conn: sqlite3.Connection, revision_id: str) -> DocumentRevision | None:
    row = conn.execute(f"{_DOCUMENT} WHERE r.id = ?", (revision_id,)).fetchone()
    return DocumentRevision(*row) if row else None


def documents_for_part_revision(
    conn: sqlite3.Connection, part_revision_id: str
) -> list[DocumentRevision]:
    rows = conn.execute(
        f"{_DOCUMENT} JOIN document_part_links AS l ON l.document_revision_id = r.id "
        "WHERE l.part_revision_id = ? ORDER BY r.id",
        (part_revision_id,),
    )
    return [DocumentRevision(*row) for row in rows]


def change(conn: sqlite3.Connection, change_id: str) -> Change | None:
    row = conn.execute(
        "SELECT id, project_id, title, status, version, requested_by "
        "FROM change_requests WHERE id = ?",
        (change_id,),
    ).fetchone()
    if row is None:
        return None
    items = conn.execute(
        "SELECT part_id, from_revision_id, to_revision_id, pinned_from_version, "
        "pinned_to_version FROM change_items WHERE change_id = ? ORDER BY part_id",
        (change_id,),
    )
    return Change(
        id=row["id"],
        project_id=row["project_id"],
        title=row["title"],
        status=row["status"],
        version=row["version"],
        requested_by=row["requested_by"],
        items=tuple(ChangeItem(*item) for item in items),
    )


def open_changes_touching(
    conn: sqlite3.Connection, revision_ids: tuple[str, str]
) -> list[tuple[str, str]]:
    """(change id, project id) for unfinished changes that mention either revision."""
    first, second = revision_ids
    rows = conn.execute(
        "SELECT DISTINCT c.id, c.project_id FROM change_requests AS c "
        "JOIN change_items AS i ON i.change_id = c.id "
        "WHERE c.status IN ('draft', 'submitted', 'approved') "
        "AND (i.from_revision_id IN (?1, ?2) OR i.to_revision_id IN (?1, ?2)) ORDER BY c.id",
        (first, second),
    )
    return [(row[0], row[1]) for row in rows]


def open_change_proposing(conn: sqlite3.Connection, revision_id: str) -> str | None:
    row = conn.execute(
        "SELECT c.id FROM change_items AS i JOIN change_requests AS c ON c.id = i.change_id "
        "WHERE i.to_revision_id = ? AND c.status IN ('draft', 'submitted', 'approved')",
        (revision_id,),
    ).fetchone()
    return row[0] if row else None


def publication(conn: sqlite3.Connection, publication_id: str) -> Publication | None:
    row = conn.execute(
        "SELECT id, project_id, change_id, document_revision_id, status, version, plan_json, "
        "plan_hash, failure_reason, requested_by FROM publication_requests WHERE id = ?",
        (publication_id,),
    ).fetchone()
    return Publication(*row) if row else None


def live_publication_for(
    conn: sqlite3.Connection, change_id: str, document_revision_id: str
) -> str | None:
    row = conn.execute(
        "SELECT id FROM publication_requests WHERE change_id = ? AND document_revision_id = ? "
        "AND status IN ('draft', 'submitted', 'approved', 'published')",
        (change_id, document_revision_id),
    ).fetchone()
    return row[0] if row else None


def publication_decision(conn: sqlite3.Connection, publication_id: str) -> Decision | None:
    row = conn.execute(
        "SELECT id, decision, decided_by, reviewed_hash, reason FROM approval_decisions "
        "WHERE publication_id = ?",
        (publication_id,),
    ).fetchone()
    return Decision(*row) if row else None


def artifact_for(conn: sqlite3.Connection, publication_id: str) -> Artifact | None:
    row = conn.execute(
        "SELECT id, publication_id, document_id, snapshot_version, content, content_sha256, "
        "published_by, published_at FROM publication_artifacts WHERE publication_id = ?",
        (publication_id,),
    ).fetchone()
    return Artifact(*row) if row else None


def next_snapshot_version(conn: sqlite3.Connection, document_id: str) -> int:
    row = conn.execute(
        "SELECT COALESCE(MAX(snapshot_version), 0) + 1 FROM publication_artifacts "
        "WHERE document_id = ?",
        (document_id,),
    ).fetchone()
    return int(row[0])


def _expect_one(cursor: sqlite3.Cursor, what: str, expected_version: int) -> None:
    if cursor.rowcount != 1:
        raise StaleVersionError(f"{what} is no longer at version {expected_version}; reload it")


def set_revision_state(
    conn: sqlite3.Connection, revision_id: str, state: str, *, expected_version: int, now: str
) -> None:
    cursor = conn.execute(
        "UPDATE part_revisions SET lifecycle_state = ?, version = version + 1, updated_at = ? "
        "WHERE id = ? AND version = ?",
        (state, now, revision_id, expected_version),
    )
    _expect_one(cursor, revision_id, expected_version)


def touch_revision(
    conn: sqlite3.Connection, revision_id: str, *, expected_version: int, now: str
) -> None:
    """Advance the version after an edit to the revision's bill of materials."""
    cursor = conn.execute(
        "UPDATE part_revisions SET version = version + 1, updated_at = ? "
        "WHERE id = ? AND version = ?",
        (now, revision_id, expected_version),
    )
    _expect_one(cursor, revision_id, expected_version)


def set_change_status(
    conn: sqlite3.Connection, change_id: str, status: str, *, expected_version: int, now: str
) -> None:
    cursor = conn.execute(
        "UPDATE change_requests SET status = ?, version = version + 1, updated_at = ? "
        "WHERE id = ? AND version = ?",
        (status, now, change_id, expected_version),
    )
    _expect_one(cursor, change_id, expected_version)


def set_publication_status(
    conn: sqlite3.Connection,
    publication_id: str,
    status: str,
    *,
    expected_version: int,
    now: str,
    failure_reason: str | None = None,
) -> None:
    cursor = conn.execute(
        "UPDATE publication_requests SET status = ?, version = version + 1, updated_at = ?, "
        "failure_reason = ? WHERE id = ? AND version = ?",
        (status, now, failure_reason, publication_id, expected_version),
    )
    _expect_one(cursor, publication_id, expected_version)


def insert_artifact(conn: sqlite3.Connection, artifact: Artifact) -> None:
    conn.execute(
        "INSERT INTO publication_artifacts VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (
            artifact.id,
            artifact.publication_id,
            artifact.document_id,
            artifact.snapshot_version,
            artifact.content,
            artifact.content_sha256,
            artifact.published_by,
            artifact.published_at,
        ),
    )
