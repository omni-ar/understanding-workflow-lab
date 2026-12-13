-- Initial schema. Constraints and triggers here are a second line of defence: the
-- workflow code checks the same rules first and returns a clearer error.

PRAGMA application_id = 1162757958; -- 'ENGF', lets tooling recognise its own files

-- Identity and access ------------------------------------------------------------

CREATE TABLE users (
    id               TEXT PRIMARY KEY,
    display_name     TEXT NOT NULL,
    active           INTEGER NOT NULL DEFAULT 1 CHECK (active IN (0, 1)),
    credential_salt  BLOB NOT NULL,
    credential_hash  BLOB NOT NULL
) STRICT;

CREATE TABLE projects (
    id    TEXT PRIMARY KEY,
    name  TEXT NOT NULL
) STRICT;

-- granted_by is NULL only for memberships created by the seed fixture.
CREATE TABLE project_memberships (
    user_id     TEXT NOT NULL REFERENCES users (id),
    project_id  TEXT NOT NULL REFERENCES projects (id),
    role        TEXT NOT NULL
                CHECK (role IN ('viewer', 'engineer', 'approver', 'publisher', 'administrator')),
    granted_by  TEXT REFERENCES users (id),
    granted_at  TEXT NOT NULL,
    PRIMARY KEY (user_id, project_id, role),
    CHECK (granted_by IS NULL OR granted_by <> user_id)
) STRICT;

-- Only a SHA-256 of the session token is stored, never the token.
CREATE TABLE sessions (
    id          TEXT PRIMARY KEY,
    user_id     TEXT NOT NULL REFERENCES users (id),
    token_hash  TEXT NOT NULL UNIQUE,
    created_at  TEXT NOT NULL,
    expires_at  TEXT NOT NULL,
    revoked_at  TEXT
) STRICT;

-- Product structure --------------------------------------------------------------

CREATE TABLE parts (
    id          TEXT PRIMARY KEY,
    project_id  TEXT NOT NULL REFERENCES projects (id),
    name        TEXT NOT NULL,
    kind        TEXT NOT NULL CHECK (kind IN ('assembly', 'component'))
) STRICT;

CREATE TABLE part_revisions (
    id               TEXT PRIMARY KEY,
    part_id          TEXT NOT NULL REFERENCES parts (id),
    revision         TEXT NOT NULL,
    lifecycle_state  TEXT NOT NULL
                     CHECK (lifecycle_state IN
                            ('in_work', 'in_review', 'released', 'superseded', 'obsolete')),
    version          INTEGER NOT NULL DEFAULT 1 CHECK (version >= 1),
    created_at       TEXT NOT NULL,
    updated_at       TEXT NOT NULL,
    UNIQUE (part_id, revision)
) STRICT;

CREATE UNIQUE INDEX one_released_revision_per_part
    ON part_revisions (part_id) WHERE lifecycle_state = 'released';

CREATE TABLE bom_edges (
    parent_revision_id  TEXT NOT NULL REFERENCES part_revisions (id),
    child_revision_id   TEXT NOT NULL REFERENCES part_revisions (id),
    quantity            INTEGER NOT NULL CHECK (quantity > 0),
    PRIMARY KEY (parent_revision_id, child_revision_id),
    CHECK (parent_revision_id <> child_revision_id)
) STRICT;

CREATE INDEX bom_edges_by_child ON bom_edges (child_revision_id);

CREATE TRIGGER bom_insert_only_while_in_work BEFORE INSERT ON bom_edges
WHEN (SELECT lifecycle_state FROM part_revisions WHERE id = NEW.parent_revision_id) <> 'in_work'
BEGIN SELECT RAISE(ABORT, 'bom of a revision that is not in_work is frozen'); END;

CREATE TRIGGER bom_no_update BEFORE UPDATE ON bom_edges
BEGIN SELECT RAISE(ABORT, 'bom edges are not updated in place'); END;

CREATE TRIGGER bom_delete_only_while_in_work BEFORE DELETE ON bom_edges
WHEN (SELECT lifecycle_state FROM part_revisions WHERE id = OLD.parent_revision_id) <> 'in_work'
BEGIN SELECT RAISE(ABORT, 'bom of a revision that is not in_work is frozen'); END;

-- Documents ----------------------------------------------------------------------

CREATE TABLE documents (
    id          TEXT PRIMARY KEY,
    project_id  TEXT NOT NULL REFERENCES projects (id),
    title       TEXT NOT NULL
) STRICT;

CREATE TABLE document_revisions (
    id              TEXT PRIMARY KEY,
    document_id     TEXT NOT NULL REFERENCES documents (id),
    revision        TEXT NOT NULL,
    status          TEXT NOT NULL CHECK (status IN ('in_work', 'approved', 'superseded')),
    version         INTEGER NOT NULL DEFAULT 1 CHECK (version >= 1),
    body            TEXT NOT NULL,
    content_sha256  TEXT NOT NULL,
    created_at      TEXT NOT NULL,
    UNIQUE (document_id, revision)
) STRICT;

CREATE TRIGGER document_body_frozen BEFORE UPDATE OF body, content_sha256 ON document_revisions
WHEN OLD.status <> 'in_work'
BEGIN SELECT RAISE(ABORT, 'document content is frozen once it leaves in_work'); END;

CREATE TABLE document_part_links (
    document_revision_id  TEXT NOT NULL REFERENCES document_revisions (id),
    part_revision_id      TEXT NOT NULL REFERENCES part_revisions (id),
    PRIMARY KEY (document_revision_id, part_revision_id)
) STRICT;

CREATE INDEX document_links_by_part ON document_part_links (part_revision_id);

-- Change control -----------------------------------------------------------------

CREATE TABLE change_requests (
    id            TEXT PRIMARY KEY,
    project_id    TEXT NOT NULL REFERENCES projects (id),
    title         TEXT NOT NULL,
    status        TEXT NOT NULL
                  CHECK (status IN ('draft', 'submitted', 'approved', 'rejected', 'applied')),
    version       INTEGER NOT NULL DEFAULT 1 CHECK (version >= 1),
    requested_by  TEXT NOT NULL REFERENCES users (id),
    created_at    TEXT NOT NULL,
    updated_at    TEXT NOT NULL
) STRICT;

-- The pinned versions are written at submission, so an approval is bound to the exact
-- content that was reviewed rather than to whatever the revision holds later.
CREATE TABLE change_items (
    change_id            TEXT NOT NULL REFERENCES change_requests (id),
    part_id              TEXT NOT NULL REFERENCES parts (id),
    from_revision_id     TEXT REFERENCES part_revisions (id),
    to_revision_id       TEXT NOT NULL REFERENCES part_revisions (id),
    pinned_from_version  INTEGER,
    pinned_to_version    INTEGER,
    PRIMARY KEY (change_id, part_id),
    CHECK (from_revision_id IS NULL OR from_revision_id <> to_revision_id)
) STRICT;

-- Publication --------------------------------------------------------------------

CREATE TABLE publication_requests (
    id                    TEXT PRIMARY KEY,
    project_id            TEXT NOT NULL REFERENCES projects (id),
    change_id             TEXT NOT NULL REFERENCES change_requests (id),
    document_revision_id  TEXT NOT NULL REFERENCES document_revisions (id),
    status                TEXT NOT NULL
                          CHECK (status IN ('draft', 'submitted', 'approved', 'rejected',
                                            'published', 'stale')),
    version               INTEGER NOT NULL DEFAULT 1 CHECK (version >= 1),
    plan_json             TEXT NOT NULL,
    plan_hash             TEXT NOT NULL,
    failure_reason        TEXT,
    requested_by          TEXT NOT NULL REFERENCES users (id),
    created_at            TEXT NOT NULL,
    updated_at            TEXT NOT NULL
) STRICT;

-- A second request for the same output is a duplicate even under a new idempotency key.
CREATE UNIQUE INDEX one_live_publication_per_change_and_document
    ON publication_requests (change_id, document_revision_id)
    WHERE status IN ('draft', 'submitted', 'approved', 'published');

CREATE TABLE approval_decisions (
    id              TEXT PRIMARY KEY,
    change_id       TEXT UNIQUE REFERENCES change_requests (id),
    publication_id  TEXT UNIQUE REFERENCES publication_requests (id),
    decision        TEXT NOT NULL CHECK (decision IN ('approved', 'rejected')),
    decided_by      TEXT NOT NULL REFERENCES users (id),
    reviewed_hash   TEXT NOT NULL,
    reason          TEXT NOT NULL,
    decided_at      TEXT NOT NULL,
    CHECK ((change_id IS NULL) <> (publication_id IS NULL))
) STRICT;

CREATE TRIGGER no_self_decision BEFORE INSERT ON approval_decisions
WHEN NEW.decided_by = COALESCE(
    (SELECT requested_by FROM change_requests WHERE id = NEW.change_id),
    (SELECT requested_by FROM publication_requests WHERE id = NEW.publication_id))
BEGIN SELECT RAISE(ABORT, 'a requester cannot decide their own request'); END;

CREATE TRIGGER decisions_no_update BEFORE UPDATE ON approval_decisions
BEGIN SELECT RAISE(ABORT, 'decisions are immutable'); END;

CREATE TRIGGER decisions_no_delete BEFORE DELETE ON approval_decisions
BEGIN SELECT RAISE(ABORT, 'decisions are immutable'); END;

CREATE TABLE publication_artifacts (
    id                TEXT PRIMARY KEY,
    publication_id    TEXT NOT NULL UNIQUE REFERENCES publication_requests (id),
    document_id       TEXT NOT NULL REFERENCES documents (id),
    snapshot_version  INTEGER NOT NULL CHECK (snapshot_version >= 1),
    content           TEXT NOT NULL,
    content_sha256    TEXT NOT NULL,
    published_by      TEXT NOT NULL REFERENCES users (id),
    published_at      TEXT NOT NULL,
    UNIQUE (document_id, snapshot_version)
) STRICT;

CREATE TRIGGER artifact_needs_matching_approval BEFORE INSERT ON publication_artifacts
WHEN NOT EXISTS (
    SELECT 1 FROM approval_decisions AS d
    JOIN publication_requests AS p ON p.id = d.publication_id
    WHERE p.id = NEW.publication_id AND p.status = 'approved'
      AND d.decision = 'approved' AND d.reviewed_hash = p.plan_hash)
BEGIN SELECT RAISE(ABORT, 'artifact requires an approval of the same plan'); END;

CREATE TRIGGER artifacts_no_update BEFORE UPDATE ON publication_artifacts
BEGIN SELECT RAISE(ABORT, 'published artifacts are immutable'); END;

CREATE TRIGGER artifacts_no_delete BEFORE DELETE ON publication_artifacts
BEGIN SELECT RAISE(ABORT, 'published artifacts are immutable'); END;

-- Idempotency and audit ----------------------------------------------------------

CREATE TABLE idempotency_keys (
    actor_id      TEXT NOT NULL REFERENCES users (id),
    action        TEXT NOT NULL,
    key           TEXT NOT NULL,
    payload_hash  TEXT NOT NULL,
    result_id     TEXT NOT NULL,
    created_at    TEXT NOT NULL,
    PRIMARY KEY (actor_id, action, key)
) STRICT;

-- actor_id has no foreign key so that a failed login with an unknown name is recordable.
CREATE TABLE audit_events (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    occurred_at     TEXT NOT NULL,
    correlation_id  TEXT NOT NULL,
    actor_id        TEXT,
    action          TEXT NOT NULL,
    target_type     TEXT NOT NULL,
    target_id       TEXT,
    project_id      TEXT,
    outcome         TEXT NOT NULL
                    CHECK (outcome IN ('succeeded', 'replayed', 'denied', 'refused', 'failed')),
    reason_code     TEXT,
    details_json    TEXT NOT NULL
) STRICT;

CREATE TRIGGER audit_no_update BEFORE UPDATE ON audit_events
BEGIN SELECT RAISE(ABORT, 'audit events are append-only'); END;

CREATE TRIGGER audit_no_delete BEFORE DELETE ON audit_events
BEGIN SELECT RAISE(ABORT, 'audit events are append-only'); END;
