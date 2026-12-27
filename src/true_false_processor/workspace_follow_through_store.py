from __future__ import annotations

import json
import re
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from typing import Any
from uuid import uuid4

from .io_utils import atomic_create_text, atomic_write_text
from .models import utc_now
from .schema import SchemaError
from .workspace_follow_through import (
    FollowThroughEvent,
    FollowThroughEventKind,
    FollowThroughOrigin,
    FollowThroughRecord,
    FollowThroughRecordType,
    FollowThroughStatus,
    WorkspaceFollowThrough,
    empty_workspace_follow_through,
    parse_workspace_follow_through,
    snapshot_link_scope_node_ids,
)
from .workspace_snapshots import WorkspaceSnapshot, list_workspace_snapshots
from .workspace_store import (
    RevisionConflict,
    WorkspaceStore,
    _interprocess_path_lock,
    _path_scoped_lock,
)

FOLLOW_THROUGH_FILENAME = "follow-through.json"
_SAFE_ID = re.compile(r"[^a-z0-9_-]+")


class FollowThroughStore:
    """Atomic revision-aware storage for one workspace's follow-through evidence.

    The store owns only ``follow-through.json``. Workspace, responses, and snapshots
    remain separate files and are not represented as one multi-file transaction.
    """

    def __init__(self, workspace_store: WorkspaceStore) -> None:
        self.workspace_store = workspace_store
        self.path = workspace_store.directory / FOLLOW_THROUGH_FILENAME
        self._lock = _path_scoped_lock(self.path)

    @staticmethod
    def _render(document: dict[str, Any]) -> str:
        return json.dumps(document, indent=2, sort_keys=True) + "\n"

    def _context(self) -> tuple[Any, Any, dict[str, WorkspaceSnapshot]]:
        workspace, responses = self.workspace_store.load()
        snapshots = {
            snapshot.snapshot_id: snapshot
            for snapshot, _path in list_workspace_snapshots(
                self.workspace_store,
                workspace=workspace,
                responses=responses,
            )
        }
        return workspace, responses, snapshots

    def _load_reserved(
        self,
        workspace: Any,
        responses: Any,
    ) -> WorkspaceFollowThrough:
        snapshots = {
            snapshot.snapshot_id: snapshot
            for snapshot, _path in list_workspace_snapshots(
                self.workspace_store,
                workspace=workspace,
                responses=responses,
            )
        }
        if not self.path.exists():
            return empty_workspace_follow_through(
                workspace,
                updated_at=workspace.updated_at,
            )
        raw = json.loads(self.path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            raise ValueError(f"{self.path} must contain a JSON object")
        return parse_workspace_follow_through(
            raw,
            workspace,
            responses=responses,
            snapshots_by_id=snapshots,
        )

    def initialize(
        self,
        *,
        force: bool = False,
        updated_at: str | None = None,
    ) -> Path:
        with self._lock:
            with _interprocess_path_lock(self.path):
                with self.workspace_store._mutation_reservation() as (workspace, _responses):
                    if self.path.exists() and not force:
                        raise FileExistsError(
                            f"refusing to overwrite follow-through file: {self.path}"
                        )
                    document = empty_workspace_follow_through(
                        workspace,
                        updated_at=updated_at or utc_now(),
                    )
                    rendered = self._render(document.to_dict())
                    if force:
                        atomic_write_text(self.path, rendered)
                    else:
                        atomic_create_text(self.path, rendered)
                    return self.path

    def load(self) -> WorkspaceFollowThrough:
        return self.load_with_context()[0]

    def load_with_context(self) -> tuple[WorkspaceFollowThrough, Any, Any]:
        """Load follow-through and the exact workspace/response context used to parse it."""

        with self._lock:
            if not self.path.exists():
                # Preserve historical read-only behavior: an absent optional file
                # must not create any hidden IPC lock. If another process publishes
                # the optional document during this ordinary read, re-enter through
                # the canonical F→W→R locked path below.
                workspace, responses = self.workspace_store.load()
                if not self.path.exists():
                    document = empty_workspace_follow_through(
                        workspace,
                        updated_at=workspace.updated_at,
                    )
                    return document, workspace, responses
            with _interprocess_path_lock(self.path):
                with self.workspace_store._mutation_reservation() as (workspace, responses):
                    return self._load_reserved(workspace, responses), workspace, responses

    @contextmanager
    def _read_reservation(self) -> Iterator[tuple[WorkspaceFollowThrough | None, Any, Any]]:
        """Hold follow-through, workspace, and response state through one commit."""

        with self._lock:
            with _interprocess_path_lock(self.path):
                with self.workspace_store._mutation_reservation() as (workspace, responses):
                    document = (
                        self._load_reserved(workspace, responses) if self.path.exists() else None
                    )
                    yield document, workspace, responses

    @staticmethod
    def _validate_append_only_change(
        current: WorkspaceFollowThrough,
        candidate: WorkspaceFollowThrough,
    ) -> None:
        if candidate.event_history_start_revision != current.event_history_start_revision:
            raise SchemaError("follow-through event-history boundary is immutable")
        if len(candidate.events) < len(current.events):
            raise SchemaError("follow-through event history cannot be removed")
        if candidate.events[: len(current.events)] != current.events:
            raise SchemaError("follow-through event history is append-only")

        current_by_id = {record.id: record for record in current.records}
        candidate_by_id = {record.id: record for record in candidate.records}
        missing_records = sorted(set(current_by_id) - set(candidate_by_id))
        if missing_records:
            raise SchemaError(
                "follow-through records cannot be removed: " + ", ".join(missing_records)
            )
        new_records = sorted(set(candidate_by_id) - set(current_by_id))
        appended_events = candidate.events[len(current.events) :]
        if candidate.workspace_revision != current.workspace_revision:
            if candidate.workspace_revision < current.workspace_revision:
                raise SchemaError("follow-through workspace revision cannot move backwards")
            if candidate.records == current.records and candidate.events == current.events:
                return
        if len(appended_events) != 1:
            raise SchemaError("a follow-through mutation must append exactly one event")
        event = appended_events[0]
        if event.follow_through_revision != current.revision + 1:
            raise SchemaError("new follow-through event revision must match the saved revision")

        if event.kind is FollowThroughEventKind.CREATED:
            if new_records != [event.record_id]:
                raise SchemaError("created event must add exactly its identified record")
            if any(
                current_by_id[record_id] != candidate_by_id[record_id]
                for record_id in current_by_id
            ):
                raise SchemaError("created event cannot rewrite existing records")
            return
        if new_records:
            raise SchemaError("only a created event may add a follow-through record")
        if event.record_id not in current_by_id:
            raise SchemaError("follow-through mutation references an unknown existing record")
        changed_record_ids = {
            record_id
            for record_id in current_by_id
            if current_by_id[record_id] != candidate_by_id[record_id]
        }
        if event.kind is FollowThroughEventKind.OBSERVATION_ADDED:
            if changed_record_ids:
                raise SchemaError("observation events cannot rewrite follow-through records")
            return
        if changed_record_ids != {event.record_id}:
            raise SchemaError("event must change exactly its identified record")

        before = current_by_id[event.record_id]
        after = candidate_by_id[event.record_id]
        immutable_fields = ("id", "record_type", "node_id", "created_at")
        if any(getattr(before, name) != getattr(after, name) for name in immutable_fields):
            raise SchemaError("follow-through record identity fields are immutable")
        changed_fields = {
            name
            for name in before.__dataclass_fields__
            if name not in {"updated_at", "linked_review_session_id"}
            and getattr(before, name) != getattr(after, name)
        }
        if event.kind is FollowThroughEventKind.UPDATED:
            if changed_fields != set(event.changed_fields):
                raise SchemaError("updated event changed_fields do not match the record diff")
        elif event.kind is FollowThroughEventKind.SNAPSHOT_LINKED:
            if changed_fields != set(event.changed_fields):
                raise SchemaError("snapshot-linked event does not match the record diff")
            field_name = event.changed_fields[0]
            if getattr(before, field_name) is not None:
                raise SchemaError("follow-through snapshot slots are immutable once linked")
            if getattr(after, field_name) != event.snapshot_id:
                raise SchemaError("snapshot-linked event does not match its snapshot slot")
        elif event.kind in {
            FollowThroughEventKind.ACTIVATED,
            FollowThroughEventKind.COMPLETED,
            FollowThroughEventKind.ABANDONED,
        }:
            expected = {"status"}
            if before.resolution_note != after.resolution_note:
                expected.add("resolution_note")
            if changed_fields != expected:
                raise SchemaError("status event does not match the record diff")
            if (
                event.kind
                in {
                    FollowThroughEventKind.COMPLETED,
                    FollowThroughEventKind.ABANDONED,
                }
                and event.note.strip() != after.resolution_note
            ):
                raise SchemaError("resolution event note does not match the record")

    def save(
        self,
        document: WorkspaceFollowThrough,
        *,
        expected_revision: int,
        updated_at: str | None = None,
    ) -> WorkspaceFollowThrough:
        with self._lock:
            with _interprocess_path_lock(self.path):
                # Follow-through is validated against both workspace definitions and
                # response/session state. Retain those reservations through the
                # follow-through CAS and publication (follow→workspace→responses).
                with self.workspace_store._mutation_reservation() as (workspace, responses):
                    snapshots = {
                        snapshot.snapshot_id: snapshot
                        for snapshot, _path in list_workspace_snapshots(
                            self.workspace_store,
                            workspace=workspace,
                            responses=responses,
                        )
                    }
                    if self.path.exists():
                        raw = json.loads(self.path.read_text(encoding="utf-8"))
                        if not isinstance(raw, dict):
                            raise ValueError(f"{self.path} must contain a JSON object")
                        current = parse_workspace_follow_through(
                            raw,
                            workspace,
                            responses=responses,
                            snapshots_by_id=snapshots,
                        )
                    else:
                        current = empty_workspace_follow_through(
                            workspace,
                            updated_at=workspace.updated_at,
                        )
                    if current.revision != expected_revision:
                        raise RevisionConflict(
                            "follow-through revision conflict: "
                            f"expected {expected_revision}, found {current.revision}"
                        )
                    if document.workspace_id != workspace.id:
                        raise ValueError("follow-through workspace identity cannot change")
                    candidate = replace(
                        document,
                        workspace_id=workspace.id,
                        workspace_revision=workspace.revision,
                        revision=current.revision + 1,
                        updated_at=updated_at or utc_now(),
                    )
                    self._validate_append_only_change(current, candidate)
                    appended_events = candidate.events[len(current.events) :]
                    if (
                        len(appended_events) == 1
                        and appended_events[0].kind is FollowThroughEventKind.SNAPSHOT_LINKED
                    ):
                        event = appended_events[0]
                        snapshot = snapshots.get(event.snapshot_id or "")
                        if snapshot is None:
                            raise SchemaError(f"unknown snapshot: {event.snapshot_id}")
                        record = next(
                            item for item in candidate.records if item.id == event.record_id
                        )
                        expected_scope = snapshot_link_scope_node_ids(
                            workspace,
                            record_node_id=record.node_id,
                            snapshot_node_id=snapshot.node_id,
                        )
                        if event.snapshot_scope_node_ids != expected_scope:
                            raise SchemaError(
                                "new snapshot link scope provenance does not match current ancestry"
                            )
                    validated = parse_workspace_follow_through(
                        candidate.to_dict(),
                        workspace,
                        responses=responses,
                        snapshots_by_id=snapshots,
                    )
                    atomic_write_text(self.path, self._render(validated.to_dict()))
                    return validated

    def align_workspace_revision(self) -> WorkspaceFollowThrough:
        with self._lock:
            workspace, _responses = self.workspace_store.load()
            current = self.load()
            if current.workspace_revision == workspace.revision:
                return current
            return self.save(
                replace(current, workspace_revision=workspace.revision),
                expected_revision=current.revision,
            )

    def validate(self) -> WorkspaceFollowThrough:
        return self.load()


class WorkspaceFollowThroughService:
    """Human-authorized follow-through lifecycle operations."""

    def __init__(self, store: FollowThroughStore) -> None:
        self.store = store

    @staticmethod
    def _new_id(prefix: str, timestamp: str) -> str:
        rendered = _SAFE_ID.sub("_", timestamp.casefold()).strip("_")
        base = f"{prefix}_{rendered}_{uuid4().hex[:8]}"
        return base[:64].rstrip("_")

    @staticmethod
    def _review_session_links(
        singular: str | None,
        plural: tuple[str, ...] | list[str],
    ) -> tuple[str, ...]:
        normalized = tuple(dict.fromkeys(plural))
        if singular is not None:
            if normalized and normalized[0] != singular:
                raise ValueError("singular and plural review-session links must agree")
            if not normalized:
                normalized = (singular,)
        return normalized

    @staticmethod
    def _record_by_id(
        document: WorkspaceFollowThrough,
        record_id: str,
    ) -> FollowThroughRecord:
        for record in document.records:
            if record.id == record_id:
                return record
        raise ValueError(f"unknown follow-through record: {record_id}")

    @staticmethod
    def _replace_record(
        document: WorkspaceFollowThrough,
        replacement: FollowThroughRecord,
    ) -> tuple[FollowThroughRecord, ...]:
        return tuple(
            replacement if record.id == replacement.id else record for record in document.records
        )

    def list_records(
        self,
        *,
        status: FollowThroughStatus | None = None,
        record_type: FollowThroughRecordType | None = None,
        node_id: str | None = None,
    ) -> tuple[FollowThroughRecord, ...]:
        records = self.store.load().records
        return tuple(
            sorted(
                (
                    record
                    for record in records
                    if (status is None or record.status is status)
                    and (record_type is None or record.record_type is record_type)
                    and (node_id is None or record.node_id == node_id)
                ),
                key=lambda item: (item.status.value, item.updated_at, item.id),
            )
        )

    def create(
        self,
        *,
        expected_revision: int,
        record_type: FollowThroughRecordType,
        node_id: str,
        title: str,
        description: str = "",
        target_date: str | None = None,
        linked_attribute_ids: tuple[str, ...] = (),
        linked_question_ids: tuple[str, ...] = (),
        linked_insight_id: str | None = None,
        linked_review_session_id: str | None = None,
        rationale: str = "",
        tags: tuple[str, ...] = (),
        occurred_at: str | None = None,
        origin: FollowThroughOrigin = FollowThroughOrigin.API,
        record_id: str | None = None,
        linked_review_session_ids: tuple[str, ...] = (),
    ) -> tuple[WorkspaceFollowThrough, FollowThroughRecord, FollowThroughEvent]:
        document = self.store.load()
        if document.revision != expected_revision:
            raise RevisionConflict(
                "follow-through revision conflict: "
                f"expected {expected_revision}, found {document.revision}"
            )
        moment = occurred_at or utc_now()
        resolved_id = record_id or self._new_id("follow", moment)
        if any(item.id == resolved_id for item in document.records):
            raise ValueError(f"follow-through record already exists: {resolved_id}")
        normalized_title = title.strip()
        if not normalized_title:
            raise ValueError("follow-through title must not be empty")
        record = FollowThroughRecord(
            id=resolved_id,
            record_type=record_type,
            node_id=node_id,
            title=normalized_title,
            description=description,
            status=FollowThroughStatus.PLANNED,
            created_at=moment,
            updated_at=moment,
            target_date=target_date,
            linked_attribute_ids=tuple(dict.fromkeys(linked_attribute_ids)),
            linked_question_ids=tuple(dict.fromkeys(linked_question_ids)),
            linked_insight_id=linked_insight_id,
            linked_review_session_id=linked_review_session_id,
            rationale=rationale,
            tags=tuple(dict.fromkeys(tag.strip() for tag in tags if tag.strip())),
            linked_review_session_ids=self._review_session_links(
                linked_review_session_id,
                linked_review_session_ids,
            ),
        )
        event = FollowThroughEvent(
            id=self._new_id("follow_evt", moment),
            record_id=record.id,
            kind=FollowThroughEventKind.CREATED,
            occurred_at=moment,
            follow_through_revision=document.revision + 1,
            origin=origin,
            note="Created through an explicit human-authorized operation.",
            previous_status=None,
            current_status=FollowThroughStatus.PLANNED,
        )
        candidate = replace(
            document,
            records=(*document.records, record),
            events=(*document.events, event),
        )
        saved = self.store.save(
            candidate,
            expected_revision=document.revision,
            updated_at=moment,
        )
        return saved, record, event

    def update(
        self,
        record_id: str,
        *,
        expected_revision: int,
        changes: dict[str, Any],
        occurred_at: str | None = None,
        origin: FollowThroughOrigin = FollowThroughOrigin.API,
    ) -> tuple[WorkspaceFollowThrough, FollowThroughRecord, FollowThroughEvent]:
        allowed = {
            "title",
            "description",
            "target_date",
            "linked_attribute_ids",
            "linked_question_ids",
            "linked_insight_id",
            "linked_review_session_id",
            "linked_review_session_ids",
            "rationale",
            "tags",
        }
        unknown = sorted(set(changes) - allowed)
        if unknown:
            raise ValueError("unsupported follow-through fields: " + ", ".join(unknown))

        normalized = dict(changes)
        for field_name in ("title", "description", "rationale"):
            if field_name in normalized and not isinstance(normalized[field_name], str):
                raise ValueError(f"follow-through {field_name} must be a string")
        if "target_date" in normalized and not (
            normalized["target_date"] is None or isinstance(normalized["target_date"], str)
        ):
            raise ValueError("follow-through target_date must be a string or null")
        for field_name in ("linked_insight_id", "linked_review_session_id"):
            if field_name in normalized and not (
                normalized[field_name] is None or isinstance(normalized[field_name], str)
            ):
                raise ValueError(f"follow-through {field_name} must be a string or null")
        for field_name in (
            "linked_attribute_ids",
            "linked_question_ids",
            "linked_review_session_ids",
            "tags",
        ):
            if field_name not in normalized:
                continue
            values = normalized[field_name]
            if not isinstance(values, (list, tuple)):
                raise ValueError(f"follow-through {field_name} must be an array of strings")
            if any(not isinstance(value, str) for value in values):
                raise ValueError(f"follow-through {field_name} must contain only strings")
            if field_name == "tags":
                stripped = tuple(value.strip() for value in values)
                if any(not value for value in stripped):
                    raise ValueError("follow-through tags must not contain blank values")
                normalized[field_name] = tuple(dict.fromkeys(stripped))
            else:
                normalized[field_name] = tuple(dict.fromkeys(values))
        if "linked_review_session_id" in normalized:
            singular = normalized.pop("linked_review_session_id")
            plural = normalized.get("linked_review_session_ids", ())
            normalized["linked_review_session_ids"] = self._review_session_links(
                singular,
                plural,
            )
        if "title" in normalized:
            normalized["title"] = normalized["title"].strip()
            if not normalized["title"]:
                raise ValueError("follow-through title must not be empty")

        document = self.store.load()
        if document.revision != expected_revision:
            raise RevisionConflict(
                "follow-through revision conflict: "
                f"expected {expected_revision}, found {document.revision}"
            )
        current = self._record_by_id(document, record_id)
        if current.status in {FollowThroughStatus.COMPLETED, FollowThroughStatus.ABANDONED}:
            raise ValueError("closed follow-through records cannot be edited")
        moment = occurred_at or utc_now()
        replacement_values = current.to_dict()
        replacement_values.update(normalized)
        replacement_values["updated_at"] = moment
        replacement = FollowThroughRecord(
            id=str(replacement_values["id"]),
            record_type=FollowThroughRecordType(str(replacement_values["record_type"])),
            node_id=str(replacement_values["node_id"]),
            title=str(replacement_values["title"]),
            description=str(replacement_values["description"]),
            status=FollowThroughStatus(str(replacement_values["status"])),
            created_at=str(replacement_values["created_at"]),
            updated_at=str(replacement_values["updated_at"]),
            target_date=(
                str(replacement_values["target_date"])
                if replacement_values["target_date"] is not None
                else None
            ),
            linked_attribute_ids=tuple(replacement_values["linked_attribute_ids"]),
            linked_question_ids=tuple(replacement_values["linked_question_ids"]),
            linked_insight_id=(
                str(replacement_values["linked_insight_id"])
                if replacement_values["linked_insight_id"] is not None
                else None
            ),
            linked_review_session_ids=tuple(replacement_values["linked_review_session_ids"]),
            baseline_snapshot_id=current.baseline_snapshot_id,
            follow_up_snapshot_id=current.follow_up_snapshot_id,
            rationale=str(replacement_values["rationale"]),
            resolution_note=str(replacement_values["resolution_note"]),
            tags=tuple(replacement_values["tags"]),
        )
        changed_fields = tuple(
            sorted(key for key in normalized if getattr(current, key) != getattr(replacement, key))
        )
        if not changed_fields:
            raise ValueError("follow-through update does not change any field")
        event = FollowThroughEvent(
            id=self._new_id("follow_evt", moment),
            record_id=record_id,
            kind=FollowThroughEventKind.UPDATED,
            occurred_at=moment,
            follow_through_revision=document.revision + 1,
            origin=origin,
            note="Updated through an explicit human-authorized operation.",
            previous_status=current.status,
            current_status=current.status,
            changed_fields=changed_fields,
        )
        saved = self.store.save(
            replace(
                document,
                records=self._replace_record(document, replacement),
                events=(*document.events, event),
            ),
            expected_revision=document.revision,
            updated_at=moment,
        )
        return saved, replacement, event

    def _transition(
        self,
        record_id: str,
        *,
        expected_revision: int,
        destination: FollowThroughStatus,
        kind: FollowThroughEventKind,
        note: str,
        occurred_at: str | None,
        origin: FollowThroughOrigin,
    ) -> tuple[WorkspaceFollowThrough, FollowThroughRecord, FollowThroughEvent]:
        document = self.store.load()
        if document.revision != expected_revision:
            raise RevisionConflict(
                "follow-through revision conflict: "
                f"expected {expected_revision}, found {document.revision}"
            )
        current = self._record_by_id(document, record_id)
        allowed_sources = {
            FollowThroughStatus.ACTIVE: {FollowThroughStatus.PLANNED},
            FollowThroughStatus.COMPLETED: {
                FollowThroughStatus.PLANNED,
                FollowThroughStatus.ACTIVE,
            },
            FollowThroughStatus.ABANDONED: {
                FollowThroughStatus.PLANNED,
                FollowThroughStatus.ACTIVE,
            },
        }
        if current.status not in allowed_sources[destination]:
            raise ValueError(
                f"cannot move follow-through record from {current.status.value} "
                f"to {destination.value}"
            )
        if (
            destination
            in {
                FollowThroughStatus.COMPLETED,
                FollowThroughStatus.ABANDONED,
            }
            and not note.strip()
        ):
            raise ValueError("completed or abandoned follow-through records require a note")
        moment = occurred_at or utc_now()
        resolution_note = (
            note.strip()
            if destination
            in {
                FollowThroughStatus.COMPLETED,
                FollowThroughStatus.ABANDONED,
            }
            else current.resolution_note
        )
        replacement = replace(
            current,
            status=destination,
            updated_at=moment,
            resolution_note=resolution_note,
        )
        event = FollowThroughEvent(
            id=self._new_id("follow_evt", moment),
            record_id=record_id,
            kind=kind,
            occurred_at=moment,
            follow_through_revision=document.revision + 1,
            origin=origin,
            note=note,
            previous_status=current.status,
            current_status=destination,
            changed_fields=(
                ("resolution_note",) if resolution_note != current.resolution_note else ()
            ),
        )
        saved = self.store.save(
            replace(
                document,
                records=self._replace_record(document, replacement),
                events=(*document.events, event),
            ),
            expected_revision=document.revision,
            updated_at=moment,
        )
        return saved, replacement, event

    def activate(
        self,
        record_id: str,
        *,
        expected_revision: int,
        note: str = "",
        occurred_at: str | None = None,
        origin: FollowThroughOrigin = FollowThroughOrigin.API,
    ) -> tuple[WorkspaceFollowThrough, FollowThroughRecord, FollowThroughEvent]:
        return self._transition(
            record_id,
            expected_revision=expected_revision,
            destination=FollowThroughStatus.ACTIVE,
            kind=FollowThroughEventKind.ACTIVATED,
            note=note,
            occurred_at=occurred_at,
            origin=origin,
        )

    def complete(
        self,
        record_id: str,
        *,
        expected_revision: int,
        note: str,
        occurred_at: str | None = None,
        origin: FollowThroughOrigin = FollowThroughOrigin.API,
    ) -> tuple[WorkspaceFollowThrough, FollowThroughRecord, FollowThroughEvent]:
        return self._transition(
            record_id,
            expected_revision=expected_revision,
            destination=FollowThroughStatus.COMPLETED,
            kind=FollowThroughEventKind.COMPLETED,
            note=note,
            occurred_at=occurred_at,
            origin=origin,
        )

    def abandon(
        self,
        record_id: str,
        *,
        expected_revision: int,
        note: str,
        occurred_at: str | None = None,
        origin: FollowThroughOrigin = FollowThroughOrigin.API,
    ) -> tuple[WorkspaceFollowThrough, FollowThroughRecord, FollowThroughEvent]:
        return self._transition(
            record_id,
            expected_revision=expected_revision,
            destination=FollowThroughStatus.ABANDONED,
            kind=FollowThroughEventKind.ABANDONED,
            note=note,
            occurred_at=occurred_at,
            origin=origin,
        )

    def observe(
        self,
        record_id: str,
        *,
        expected_revision: int,
        note: str,
        occurred_at: str | None = None,
        origin: FollowThroughOrigin = FollowThroughOrigin.API,
    ) -> tuple[WorkspaceFollowThrough, FollowThroughEvent]:
        if not note.strip():
            raise ValueError("follow-through observation note must not be empty")
        document = self.store.load()
        if document.revision != expected_revision:
            raise RevisionConflict(
                "follow-through revision conflict: "
                f"expected {expected_revision}, found {document.revision}"
            )
        current = self._record_by_id(document, record_id)
        moment = occurred_at or utc_now()
        event = FollowThroughEvent(
            id=self._new_id("follow_evt", moment),
            record_id=record_id,
            kind=FollowThroughEventKind.OBSERVATION_ADDED,
            occurred_at=moment,
            follow_through_revision=document.revision + 1,
            origin=origin,
            note=note.strip(),
            previous_status=current.status,
            current_status=current.status,
        )
        saved = self.store.save(
            replace(document, events=(*document.events, event)),
            expected_revision=document.revision,
            updated_at=moment,
        )
        return saved, event

    def link_snapshot(
        self,
        record_id: str,
        snapshot_id: str,
        *,
        slot: str,
        expected_revision: int,
        note: str = "",
        occurred_at: str | None = None,
        origin: FollowThroughOrigin = FollowThroughOrigin.API,
    ) -> tuple[WorkspaceFollowThrough, FollowThroughRecord, FollowThroughEvent]:
        if slot not in {"baseline", "follow_up"}:
            raise ValueError("snapshot slot must be baseline or follow_up")
        document = self.store.load()
        if document.revision != expected_revision:
            raise RevisionConflict(
                "follow-through revision conflict: "
                f"expected {expected_revision}, found {document.revision}"
            )
        current = self._record_by_id(document, record_id)
        field_name = "baseline_snapshot_id" if slot == "baseline" else "follow_up_snapshot_id"
        if getattr(current, field_name) is not None:
            raise ValueError(f"follow-through record {slot} snapshot is already linked")
        workspace, _responses, snapshots = self.store._context()
        snapshot = snapshots.get(snapshot_id)
        if snapshot is None:
            raise SchemaError(f"unknown snapshot: {snapshot_id}")
        scope_node_ids = snapshot_link_scope_node_ids(
            workspace,
            record_node_id=current.node_id,
            snapshot_node_id=snapshot.node_id,
        )
        moment = occurred_at or utc_now()
        if slot == "baseline":
            replacement = replace(
                current,
                baseline_snapshot_id=snapshot_id,
                updated_at=moment,
            )
        else:
            replacement = replace(
                current,
                follow_up_snapshot_id=snapshot_id,
                updated_at=moment,
            )
        event = FollowThroughEvent(
            id=self._new_id("follow_evt", moment),
            record_id=record_id,
            kind=FollowThroughEventKind.SNAPSHOT_LINKED,
            occurred_at=moment,
            follow_through_revision=document.revision + 1,
            origin=origin,
            note=note,
            previous_status=current.status,
            current_status=current.status,
            snapshot_id=snapshot_id,
            changed_fields=(field_name,),
            snapshot_scope_node_ids=scope_node_ids,
        )
        saved = self.store.save(
            replace(
                document,
                records=self._replace_record(document, replacement),
                events=(*document.events, event),
            ),
            expected_revision=document.revision,
            updated_at=moment,
        )
        return saved, replacement, event
