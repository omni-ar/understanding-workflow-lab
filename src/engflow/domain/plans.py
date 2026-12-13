"""Immutable results and proposals, and the hash that binds an approval to its content."""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass


def sha256_text(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def canonical_json(value: object) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


@dataclass(frozen=True)
class AffectedAssembly:
    revision_id: str
    name: str
    lifecycle_state: str
    version: int
    depth: int
    path: tuple[str, ...]  # from the replaced revision up to this assembly
    quantity_of_child: int  # of the previous revision in `path`
    action: str


@dataclass(frozen=True)
class AffectedDocument:
    document_revision_id: str
    title: str
    status: str
    version: int
    linked_to: tuple[str, ...]


@dataclass(frozen=True)
class RevisionRef:
    revision_id: str
    name: str
    lifecycle_state: str
    version: int


@dataclass(frozen=True)
class ImpactReport:
    replaced: RevisionRef
    replacement: RevisionRef
    assemblies: tuple[AffectedAssembly, ...]
    documents: tuple[AffectedDocument, ...]
    replacement_documents: tuple[AffectedDocument, ...]
    open_changes: tuple[str, ...]
    warnings: tuple[str, ...]
    restricted_results_omitted: bool
    truncated: bool

    @property
    def complete(self) -> bool:
        return not (self.restricted_results_omitted or self.truncated)


@dataclass(frozen=True)
class PlannedChild:
    revision_id: str
    project_id: str
    lifecycle_state: str
    version: int
    quantity: int


@dataclass(frozen=True)
class PlannedPart:
    revision_id: str
    name: str
    lifecycle_state: str
    version: int
    children: tuple[PlannedChild, ...]


@dataclass(frozen=True)
class PublicationPlan:
    """Everything the approver is approving, including the hash of the exact output."""

    project_id: str
    change_id: str
    change_status: str
    change_version: int
    document_id: str
    document_revision_id: str
    document_version: int
    document_sha256: str
    parts: tuple[PlannedPart, ...]
    artifact_sha256: str

    def to_json(self) -> str:
        return canonical_json(asdict(self))

    @property
    def plan_hash(self) -> str:
        return sha256_text(self.to_json())


def render_artifact(
    *,
    title: str,
    document_revision_id: str,
    body: str,
    change_id: str,
    parts: tuple[PlannedPart, ...],
) -> str:
    """Render the snapshot. No clock or random input, so preview and output are identical."""
    lines = [
        "NORTHSTAR INSTRUMENTS (fictional) - engineering document snapshot",
        f"Document: {document_revision_id} - {title}",
        f"Basis: change {change_id}",
        "",
        "Configuration",
    ]
    for part in parts:
        lines.append(f"- {part.revision_id} {part.name} (version {part.version})")
        lines.extend(f"    {child.quantity} x {child.revision_id}" for child in part.children)
    lines += ["", f"Content (sha256 {sha256_text(body)})", body]
    return "\n".join(lines) + "\n"
