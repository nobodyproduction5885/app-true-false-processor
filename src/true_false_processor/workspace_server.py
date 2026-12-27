from __future__ import annotations

import ipaddress
import json
import math
import mimetypes
import threading
import webbrowser
from collections.abc import Callable
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.resources import files
from pathlib import Path, PurePosixPath
from typing import Any
from urllib.parse import parse_qs, urlsplit

from .schema import SchemaError
from .truth_authorization import TruthOwnerAuthorizationError
from .truth_bindings import TruthBindingStore
from .truth_http import TruthApi, TruthHttpRequestError
from .truth_operations import TruthOperationError, TruthPreviewConflict
from .truth_plans import MAX_PLAN_BYTES
from .truth_service import TruthService
from .truth_store import TruthLedgerStore, TruthRevisionConflict
from .workspace_export import render_scorecard_html, render_scorecard_json
from .workspace_follow_through_http import (
    FollowThroughRequestError,
    WorkspaceFollowThroughApi,
    render_follow_through_html,
    render_follow_through_json,
)
from .workspace_follow_through_store import (
    FollowThroughStore,
    WorkspaceFollowThroughService,
)
from .workspace_lifecycle import LifecycleConflictError
from .workspace_lifecycle_http import MAX_TEMPLATE_JSON_BYTES, WorkspaceLifecycleApi
from .workspace_lifecycle_service import WorkspaceLifecycleService
from .workspace_pack_http import WorkspacePackApi
from .workspace_pack_service import WorkspacePackService
from .workspace_packs import MAX_PACK_JSON_BYTES
from .workspace_scoring import build_workspace_scorecard
from .workspace_service import WorkspaceService
from .workspace_snapshots import (
    compare_workspace_snapshot,
    list_workspace_snapshots,
    save_workspace_snapshot,
)
from .workspace_store import RevisionConflict, WorkspaceStore
from .workspace_studio import StudioConflictError, StudioValidationError
from .workspace_studio_http import StudioRequestError, WorkspaceStudioApi
from .workspace_studio_service import WorkspaceStudioService

MAX_JSON_BODY = 64 * 1024
MAX_PACK_REQUEST_BODY = MAX_PACK_JSON_BYTES + MAX_JSON_BODY
_STATIC_FILES = {
    "/": "index.html",
    "/index.html": "index.html",
    "/app.js": "app.js",
    "/errors.js": "errors.js",
    "/lifecycle.js": "lifecycle.js",
    "/lifecycle.css": "lifecycle.css",
    "/follow-through.js": "follow-through.js",
    "/follow-through.css": "follow-through.css",
    "/packs.js": "packs.js",
    "/packs.css": "packs.css",
    "/styles.css": "styles.css",
    "/studio.js": "studio.js",
    "/studio.css": "studio.css",
    "/truth.js": "truth.js",
    "/truth.css": "truth.css",
}
_LOGGABLE_ROUTES = frozenset(
    {
        *_STATIC_FILES,
        "/api/health",
        "/api/follow-through",
        "/api/follow-through/record",
        "/api/follow-through/timeline",
        "/api/follow-through/longitudinal",
        "/api/follow-through/project-matrix",
        "/api/follow-through/export",
        "/api/follow-through/create",
        "/api/follow-through/update",
        "/api/follow-through/activate",
        "/api/follow-through/complete",
        "/api/follow-through/abandon",
        "/api/follow-through/observe",
        "/api/follow-through/link-snapshot",
        "/api/packs",
        "/api/packs/status",
        "/api/search",
        "/api/backup",
        "/api/state",
        "/api/scorecard",
        "/api/review-status",
        "/api/response-history",
        "/api/review-sessions",
        "/api/history",
        "/api/compare-snapshot",
        "/api/export",
        "/api/studio/state",
        "/api/studio/audit",
        "/api/studio/preview",
        "/api/studio/apply",
        "/api/truth/state",
        "/api/truth/resolved",
        "/api/truth/history",
        "/api/truth/proposals",
        "/api/truth/materialization",
        "/api/truth/preview",
        "/api/truth/apply",
        "/api/truth/plan/preview",
        "/api/truth/plan/apply",
        "/api/truth/sync",
        "/api/truth/materialize",
        "/api/truth/materialize/preview",
        "/api/truth/binding/rebind/preview",
        "/api/truth/binding/rebind/apply",
        "/api/truth/binding/exclusion/preview",
        "/api/truth/binding/exclusion/apply",
        "/api/truth/proposal/accept",
        "/api/truth/proposal/preview",
        "/api/truth/proposal/reject",
        "/api/truth/proposal/reject/preview",
        "/api/truth/owner/challenge",
        "/api/truth/owner/confirm",
    }
)
_LOGGABLE_METHODS = frozenset(
    {"GET", "POST", "HEAD", "OPTIONS", "PUT", "PATCH", "DELETE", "TRACE", "CONNECT"}
)
_MISSING = object()


class _SafeClientRequestError(ValueError):
    """A fixed request-parser diagnostic safe to return to a client."""


class _AuthorityRequestError(RuntimeError):
    """A fixed Host/Origin diagnostic safe to return before authority trust."""


def _json_string(
    payload: dict[str, object],
    key: str,
    *,
    default: object = _MISSING,
) -> str:
    if key not in payload:
        if default is _MISSING:
            raise ValueError(f"{key} must be a string")
        value = default
    else:
        value = payload[key]
    if not isinstance(value, str):
        raise ValueError(f"{key} must be a string")
    return value


def _optional_json_string(payload: dict[str, object], key: str) -> str | None:
    value = payload.get(key)
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError(f"{key} must be a string or null")
    return value


def _json_number(payload: dict[str, Any], key: str) -> float:
    value = payload.get(key)
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        raise ValueError(f"{key} must be a finite number")
    rendered = float(value)
    if not math.isfinite(rendered):
        raise ValueError(f"{key} must be a finite number")
    return rendered


def _json_revision(payload: dict[str, object]) -> int:
    value = payload.get("expected_revision")
    if not isinstance(value, int) or isinstance(value, bool):
        raise ValueError("expected_revision must be an integer")
    return value


def _reject_non_finite_constant(value: str) -> None:
    raise _SafeClientRequestError("non-finite JSON numbers are not allowed")


def _reject_duplicate_json_keys(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise _SafeClientRequestError("duplicate JSON properties are not allowed")
        result[key] = value
    return result


def _validate_finite_numbers(value: object) -> None:
    if isinstance(value, float) and not math.isfinite(value):
        raise _SafeClientRequestError("non-finite JSON numbers are not allowed")
    if isinstance(value, dict):
        for item in value.values():
            _validate_finite_numbers(item)
    elif isinstance(value, list):
        for item in value:
            _validate_finite_numbers(item)


def is_loopback_host(host: str) -> bool:
    if host.lower() == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _canonical_loopback_authority(authority: str, port: int) -> str | None:
    """Return a canonical loopback authority or reject ambiguous Host syntax."""
    try:
        parsed = urlsplit(f"//{authority}")
        host = parsed.hostname
        parsed_port = parsed.port
    except ValueError:
        return None
    if (
        host is None
        or parsed.username is not None
        or parsed.password is not None
        or parsed.path
        or parsed.query
        or parsed.fragment
        or parsed_port != port
        or not is_loopback_host(host)
    ):
        return None
    if host.casefold() == "localhost":
        normalized_host = "localhost"
    else:
        try:
            address = ipaddress.ip_address(host)
        except ValueError:
            return None
        normalized_host = f"[{address.compressed}]" if address.version == 6 else address.compressed
    canonical = f"{normalized_host}:{port}"
    return canonical if authority == canonical else None


def _snapshot_record(snapshot: Any, path: Any) -> dict[str, Any]:
    return {
        "snapshot_id": snapshot.snapshot_id,
        "label": snapshot.label,
        "created_at": snapshot.created_at,
        "node_id": snapshot.node_id,
        "node_path": list(snapshot.node_path),
        "workspace_revision": snapshot.workspace_revision,
        "responses_revision": snapshot.responses_revision,
        "filename": path.name,
    }


def _snapshot_path_by_id(store: WorkspaceStore, snapshot_id: str) -> Any:
    for snapshot, path in list_workspace_snapshots(store):
        if snapshot.snapshot_id == snapshot_id:
            return path
    raise ValueError(f"unknown workspace snapshot: {snapshot_id}")


def _handler_factory(
    service: WorkspaceService,
    truth_service: TruthService | None = None,
) -> type[BaseHTTPRequestHandler]:
    lifecycle_api = WorkspaceLifecycleApi(WorkspaceLifecycleService(service.store))
    pack_api = WorkspacePackApi(WorkspacePackService(service.store))
    follow_through_api = WorkspaceFollowThroughApi(
        WorkspaceFollowThroughService(FollowThroughStore(service.store))
    )
    studio_api = WorkspaceStudioApi(WorkspaceStudioService(service.store))
    truth_api = TruthApi(truth_service) if truth_service is not None else None

    class WorkspaceHandler(BaseHTTPRequestHandler):
        server_version = "TrueFalseWorkspace/0.8"
        _authority_trusted = False

        def _safe_request_path(self) -> str:
            try:
                return urlsplit(getattr(self, "path", "")).path
            except ValueError:
                return ""

        def log_message(self, _format: str, *_args: object) -> None:
            # Arbitrary stdlib format arguments can contain request targets or
            # exception text. All access logging goes through log_request.
            return

        def log_error(self, _format: str, *_args: object) -> None:
            super().log_message("server error")

        def log_request(self, code: int | str = "-", size: int | str = "-") -> None:
            route = self._safe_request_path()
            safe_route = route if route in _LOGGABLE_ROUTES else "unrecognized"
            method = self.command if self.command in _LOGGABLE_METHODS else "OTHER"
            rendered_code = str(code)
            status = rendered_code if rendered_code.isascii() and rendered_code.isdigit() else "-"
            super().log_message("%s %s %s", method, safe_route, status)

        def send_error(
            self,
            code: int,
            message: str | None = None,
            explain: str | None = None,
        ) -> None:
            del message, explain
            self._authority_trusted = False
            if code == HTTPStatus.NOT_IMPLEMENTED:
                status = HTTPStatus.METHOD_NOT_ALLOWED
                error = "method not allowed"
            else:
                try:
                    status = HTTPStatus(code)
                except ValueError:
                    status = HTTPStatus.INTERNAL_SERVER_ERROR
                error = (
                    "request is invalid"
                    if status.value < HTTPStatus.INTERNAL_SERVER_ERROR
                    else "server request handling failed"
                )
            body = json.dumps({"error": error}, sort_keys=True).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            if status is HTTPStatus.METHOD_NOT_ALLOWED:
                self.send_header("Allow", "GET, POST")
            self._security_headers()
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def _security_headers(self, *, user_data: bool = True) -> None:
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Cross-Origin-Resource-Policy", "same-origin")
            self.send_header(
                "Content-Security-Policy",
                "default-src 'self'; script-src 'self'; style-src 'self'; "
                "img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; "
                "base-uri 'none'; form-action 'self'",
            )
            self.send_header("Cache-Control", "no-store" if user_data else "no-cache")

        def _write_bytes(
            self,
            body: bytes,
            *,
            status: HTTPStatus = HTTPStatus.OK,
            content_type: str = "application/octet-stream",
            user_data: bool = True,
            disposition: str | None = None,
        ) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            if disposition:
                self.send_header("Content-Disposition", disposition)
            self._security_headers(user_data=user_data)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def _write_json(
            self,
            payload: object,
            *,
            status: HTTPStatus = HTTPStatus.OK,
        ) -> None:
            rendered = json.dumps(payload, indent=2, sort_keys=True).encode("utf-8") + b"\n"
            self._write_bytes(
                rendered,
                status=status,
                content_type="application/json; charset=utf-8",
            )

        def _write_error(self, status: HTTPStatus, message: str) -> None:
            payload: dict[str, object] = {"error": message}
            if self._authority_trusted and self._safe_request_path().startswith(
                "/api/follow-through"
            ):
                payload["status"] = status.value
                try:
                    payload["follow_through_revision"] = (
                        follow_through_api.service.store.load().revision
                    )
                except (OSError, ValueError, SchemaError, json.JSONDecodeError):
                    pass
            self._write_json(payload, status=status)

        def _handle_application_error(self, exc: BaseException) -> None:
            follow_route = self._safe_request_path().startswith("/api/follow-through")
            studio_route = self._safe_request_path().startswith("/api/studio")
            truth_route = self._safe_request_path().startswith("/api/truth")
            if isinstance(exc, _AuthorityRequestError):
                self._write_error(HTTPStatus.FORBIDDEN, str(exc))
            elif isinstance(exc, TruthOwnerAuthorizationError):
                self._write_error(HTTPStatus.FORBIDDEN, "owner authorization is invalid")
            elif isinstance(exc, PermissionError):
                self._write_error(HTTPStatus.INTERNAL_SERVER_ERROR, "workspace operation failed")
            elif isinstance(
                exc,
                (
                    RevisionConflict,
                    StudioConflictError,
                    LifecycleConflictError,
                    TruthRevisionConflict,
                    TruthPreviewConflict,
                ),
            ):
                self._write_error(
                    HTTPStatus.CONFLICT,
                    "truth preview conflict"
                    if truth_route
                    else "follow-through revision conflict"
                    if follow_route
                    else "lifecycle preview conflict"
                    if self._safe_request_path().startswith("/api/lifecycle")
                    else "Studio preview conflict"
                    if self._safe_request_path().startswith("/api/studio")
                    else "workspace revision conflict",
                )
            elif isinstance(exc, StudioRequestError):
                self._write_error(HTTPStatus.BAD_REQUEST, str(exc))
            elif isinstance(exc, StudioValidationError):
                self._write_json(exc.to_dict(), status=HTTPStatus.BAD_REQUEST)
            elif studio_route and isinstance(
                exc,
                (SchemaError, ValueError, KeyError, TypeError, json.JSONDecodeError),
            ):
                self._write_error(HTTPStatus.BAD_REQUEST, "Studio request is invalid")
            elif truth_route and isinstance(exc, TruthHttpRequestError):
                self._write_error(HTTPStatus.BAD_REQUEST, str(exc))
            elif truth_route and isinstance(
                exc,
                (SchemaError, TruthOperationError, ValueError, KeyError, TypeError),
            ):
                self._write_error(HTTPStatus.BAD_REQUEST, "truth request is invalid")
            elif follow_route and isinstance(
                exc,
                (FollowThroughRequestError, _SafeClientRequestError),
            ):
                self._write_error(HTTPStatus.BAD_REQUEST, str(exc))
            elif follow_route and isinstance(exc, json.JSONDecodeError):
                self._write_error(HTTPStatus.BAD_REQUEST, "request body must be valid JSON")
            elif follow_route and isinstance(exc, (SchemaError, ValueError)):
                self._write_error(HTTPStatus.BAD_REQUEST, "follow-through request is invalid")
            elif follow_route and isinstance(exc, (KeyError, TypeError)):
                self._write_error(
                    HTTPStatus.INTERNAL_SERVER_ERROR,
                    "follow-through operation failed",
                )
            elif not self._safe_request_path() and isinstance(
                exc,
                (SchemaError, ValueError, KeyError, TypeError, json.JSONDecodeError),
            ):
                self._write_error(HTTPStatus.BAD_REQUEST, "request is invalid")
            elif isinstance(
                exc,
                (SchemaError, ValueError, KeyError, TypeError, json.JSONDecodeError),
            ):
                self._write_error(HTTPStatus.BAD_REQUEST, str(exc))
            elif isinstance(exc, OSError):
                self._write_error(HTTPStatus.INTERNAL_SERVER_ERROR, "workspace operation failed")
            else:
                self.log_error("unhandled application error: %s", type(exc).__name__)
                self._write_error(HTTPStatus.INTERNAL_SERVER_ERROR, "internal server error")

        def _require_allowed_host(self) -> None:
            server_address = self.server.server_address
            if not isinstance(server_address, tuple) or len(server_address) < 2:
                raise _AuthorityRequestError("request Host is not allowed")
            bound_host, bound_port = server_address[0], server_address[1]
            if not is_loopback_host(str(bound_host)):
                return
            authorities = self.headers.get_all("Host", failobj=[])
            if len(authorities) != 1:
                raise _AuthorityRequestError("request Host is not allowed")
            authority = authorities[0]
            if _canonical_loopback_authority(authority, int(bound_port)) is None:
                raise _AuthorityRequestError("request Host is not allowed")

        def _trust_read_authority(self) -> None:
            self._require_allowed_host()
            self._authority_trusted = True

        def _trust_write_authority(self) -> None:
            self._require_allowed_host()
            self._require_same_origin()
            self._authority_trusted = True

        def _require_same_origin(self) -> None:
            origins = self.headers.get_all("Origin", failobj=[])
            if not origins:
                return
            if len(origins) != 1:
                raise _AuthorityRequestError("cross-origin workspace writes are not allowed")
            origin = origins[0]
            host = self.headers.get("Host")
            if not host or origin != f"http://{host}":
                raise _AuthorityRequestError("cross-origin workspace writes are not allowed")

        def _require_browser_owner_origin(self) -> None:
            origins = self.headers.get_all("Origin", failobj=[])
            host = self.headers.get("Host")
            if len(origins) != 1 or not host or origins[0] != f"http://{host}":
                raise _AuthorityRequestError(
                    "owner confirmation requires the local browser workflow"
                )
            if self.headers.get("Sec-Fetch-Site") != "same-origin":
                raise _AuthorityRequestError(
                    "owner confirmation requires the local browser workflow"
                )

        def _read_json(self, *, maximum_bytes: int = MAX_JSON_BODY) -> dict[str, object]:
            content_type = self.headers.get("Content-Type", "")
            media_type = content_type.partition(";")[0].strip().lower()
            if media_type != "application/json":
                length_header = self.headers.get("Content-Length")
                if length_header is not None:
                    try:
                        length = int(length_header)
                    except ValueError:
                        length = 0
                    if 0 <= length <= maximum_bytes:
                        self.rfile.read(length)
                raise _SafeClientRequestError("mutating requests require application/json")
            length_header = self.headers.get("Content-Length")
            if length_header is None:
                raise _SafeClientRequestError("Content-Length is required")
            try:
                length = int(length_header)
            except ValueError:
                raise _SafeClientRequestError("Content-Length must be an integer") from None
            if length < 0 or length > maximum_bytes:
                raise _SafeClientRequestError(f"request body exceeds {maximum_bytes} bytes")
            try:
                decoded = self.rfile.read(length).decode("utf-8")
            except UnicodeDecodeError as exc:
                raise _SafeClientRequestError("request body must be valid UTF-8") from exc
            # Reading a bounded body before rejecting a Host or Origin keeps
            # Windows loopback clients from receiving a connection reset in
            # place of the deliberately structured error response.
            self._trust_write_authority()
            try:
                payload = json.loads(
                    decoded,
                    parse_constant=_reject_non_finite_constant,
                    object_pairs_hook=_reject_duplicate_json_keys,
                )
            except json.JSONDecodeError as exc:
                raise _SafeClientRequestError("request body must be valid JSON") from exc
            _validate_finite_numbers(payload)
            if not isinstance(payload, dict):
                raise _SafeClientRequestError("request body must be a JSON object")
            return payload

        def _query(self) -> dict[str, list[str]]:
            return parse_qs(urlsplit(self.path).query, keep_blank_values=True)

        def _serve_static(self, resource_name: str) -> None:
            if PurePosixPath(resource_name).name != resource_name:
                self._write_error(HTTPStatus.NOT_FOUND, "not found")
                return
            body = files("true_false_processor.web").joinpath(resource_name).read_bytes()
            content_type = mimetypes.guess_type(resource_name)[0] or "application/octet-stream"
            if content_type.startswith("text/") or content_type == "application/javascript":
                content_type += "; charset=utf-8"
            self._write_bytes(body, content_type=content_type, user_data=False)

        def do_GET(self) -> None:
            self._authority_trusted = False
            try:
                self._trust_read_authority()
                parsed = urlsplit(self.path)
                query = self._query()
                if parsed.path in _STATIC_FILES:
                    self._serve_static(_STATIC_FILES[parsed.path])
                    return
                if parsed.path == "/api/health":
                    self._write_json({"status": "ok"})
                    return
                if parsed.path.startswith("/api/truth/"):
                    if truth_api is None:
                        self._write_error(HTTPStatus.NOT_FOUND, "not found")
                        return
                    if parsed.path == "/api/truth/state":
                        if query:
                            raise TruthHttpRequestError("truth state query is invalid")
                        self._write_json(truth_api.state())
                        return
                    if parsed.path == "/api/truth/resolved":
                        if set(query) != {"scope_id"} or len(query["scope_id"]) != 1:
                            raise TruthHttpRequestError("truth resolved query is invalid")
                        self._write_json(truth_api.resolved(query["scope_id"][0]))
                        return
                    if parsed.path == "/api/truth/history":
                        if set(query) - {"truth_id"}:
                            raise TruthHttpRequestError("truth history query is invalid")
                        truth_ids = query.get("truth_id", [])
                        if len(truth_ids) > 1:
                            raise TruthHttpRequestError("truth history query is invalid")
                        self._write_json(truth_api.history(truth_ids[0] if truth_ids else None))
                        return
                    if parsed.path == "/api/truth/proposals":
                        if query:
                            raise TruthHttpRequestError("truth proposals query is invalid")
                        self._write_json(truth_api.proposals())
                        return
                    if parsed.path == "/api/truth/materialization":
                        if query:
                            raise TruthHttpRequestError("truth materialization query is invalid")
                        self._write_json(truth_api.materialization())
                        return
                if parsed.path == "/api/studio/state":
                    if query:
                        raise StudioRequestError("Studio state does not accept query fields")
                    self._write_json(studio_api.state())
                    return
                if parsed.path == "/api/studio/audit":
                    if query:
                        raise StudioRequestError("Studio audit does not accept query fields")
                    self._write_json(studio_api.audit())
                    return
                if parsed.path == "/api/follow-through":
                    self._write_json(follow_through_api.list(query))
                    return
                if parsed.path == "/api/follow-through/record":
                    unknown = sorted(set(query) - {"record_id"})
                    if unknown:
                        raise ValueError("unsupported query fields: " + ", ".join(unknown))
                    record_ids = query.get("record_id", [])
                    if len(record_ids) != 1 or not record_ids[0].strip():
                        raise ValueError("record_id must be supplied exactly once")
                    self._write_json(follow_through_api.show(record_ids[0].strip()))
                    return
                if parsed.path == "/api/follow-through/timeline":
                    self._write_json(follow_through_api.timeline(query))
                    return
                if parsed.path == "/api/follow-through/longitudinal":
                    self._write_json(follow_through_api.longitudinal(query))
                    return
                if parsed.path == "/api/follow-through/project-matrix":
                    self._write_json(follow_through_api.project_matrix(query))
                    return
                if parsed.path == "/api/follow-through/export":
                    formats = query.get("format", ["json"])
                    if len(formats) != 1 or formats[0] not in {"json", "html"}:
                        raise ValueError("format must be json or html")
                    document = follow_through_api.export(query)
                    if formats[0] == "json":
                        self._write_bytes(
                            render_follow_through_json(document).encode("utf-8"),
                            content_type="application/json; charset=utf-8",
                            disposition='attachment; filename="follow-through.json"',
                        )
                    else:
                        self._write_bytes(
                            render_follow_through_html(document).encode("utf-8"),
                            content_type="text/html; charset=utf-8",
                            disposition='attachment; filename="follow-through.html"',
                        )
                    return
                if parsed.path == "/api/packs":
                    self._write_json(pack_api.catalog())
                    return
                if parsed.path == "/api/packs/status":
                    self._write_json(pack_api.status())
                    return
                if parsed.path == "/api/search":
                    self._write_json(lifecycle_api.search(query))
                    return
                if parsed.path == "/api/backup":
                    content, _inspection = lifecycle_api.backup_bytes()
                    self._write_bytes(
                        content,
                        content_type="application/zip",
                        disposition='attachment; filename="workspace.tfp-backup.zip"',
                    )
                    return
                if parsed.path == "/api/state":
                    self._write_json(service.snapshot(node_id=query.get("node_id", [None])[0]))
                    return
                if parsed.path == "/api/scorecard":
                    self._write_json(service.scorecard(node_id=query.get("node_id", [None])[0]))
                    return
                if parsed.path == "/api/review-status":
                    include_inactive = query.get("include_inactive", ["false"])[0].lower() == "true"
                    self._write_json(
                        service.review_status(
                            node_id=query.get("node_id", [None])[0],
                            as_of=query.get("as_of", [None])[0],
                            include_inactive=include_inactive,
                        )
                    )
                    return
                if parsed.path == "/api/response-history":
                    self._write_json(
                        service.response_history(
                            question_id=query.get("question_id", [None])[0],
                            session_id=query.get("session_id", [None])[0],
                        )
                    )
                    return
                if parsed.path == "/api/review-sessions":
                    self._write_json(service.review_sessions())
                    return
                if parsed.path == "/api/history":
                    node_id = query.get("node_id", [None])[0]
                    history = [
                        _snapshot_record(snapshot, path)
                        for snapshot, path in list_workspace_snapshots(
                            service.store,
                            node_id=node_id,
                        )
                    ]
                    self._write_json({"snapshots": history})
                    return
                if parsed.path == "/api/compare-snapshot":
                    snapshot_id = query.get("snapshot_id", [""])[0]
                    path = _snapshot_path_by_id(service.store, snapshot_id)
                    comparison = compare_workspace_snapshot(service.store, path)
                    self._write_json(comparison.to_dict())
                    return
                if parsed.path == "/api/export":
                    node_id = query.get("node_id", [None])[0]
                    format_name = query.get("format", ["json"])[0]
                    workspace, responses = service.store.load()
                    scorecard = build_workspace_scorecard(workspace, responses, node_id=node_id)
                    if format_name == "json":
                        self._write_bytes(
                            render_scorecard_json(scorecard).encode("utf-8"),
                            content_type="application/json; charset=utf-8",
                            disposition='attachment; filename="scorecard.json"',
                        )
                        return
                    if format_name == "html":
                        self._write_bytes(
                            render_scorecard_html(scorecard).encode("utf-8"),
                            content_type="text/html; charset=utf-8",
                            disposition='attachment; filename="scorecard.html"',
                        )
                        return
                    self._write_error(HTTPStatus.BAD_REQUEST, "format must be json or html")
                    return
                self._write_error(HTTPStatus.NOT_FOUND, "not found")
            except (BrokenPipeError, ConnectionAbortedError, ConnectionResetError):
                return
            except BaseException as exc:
                self._handle_application_error(exc)

        def _reject_unsupported_method(self, *, validate_origin: bool) -> None:
            self._authority_trusted = False
            try:
                if validate_origin:
                    self._trust_write_authority()
                else:
                    self._trust_read_authority()
                body = json.dumps({"error": "method not allowed"}, sort_keys=True).encode("utf-8")
                self.send_response(HTTPStatus.METHOD_NOT_ALLOWED)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header(
                    "Content-Length", "0" if self.command == "HEAD" else str(len(body))
                )
                self.send_header("Allow", "GET, POST")
                self._security_headers()
                self.end_headers()
                if self.command != "HEAD":
                    self.wfile.write(body)
            except (BrokenPipeError, ConnectionAbortedError, ConnectionResetError):
                return
            except BaseException as exc:
                self._handle_application_error(exc)

        def do_HEAD(self) -> None:
            self._reject_unsupported_method(validate_origin=False)

        def do_OPTIONS(self) -> None:
            self._reject_unsupported_method(validate_origin=True)

        def do_PUT(self) -> None:
            self._reject_unsupported_method(validate_origin=True)

        def do_PATCH(self) -> None:
            self._reject_unsupported_method(validate_origin=True)

        def do_DELETE(self) -> None:
            self._reject_unsupported_method(validate_origin=True)

        def do_TRACE(self) -> None:
            self._reject_unsupported_method(validate_origin=True)

        def do_CONNECT(self) -> None:
            self._reject_unsupported_method(validate_origin=True)

        @staticmethod
        def _validated_contributions(raw: object) -> list[dict[str, Any]]:
            if not isinstance(raw, list):
                raise ValueError("contributions must be a JSON array")
            if not all(isinstance(item, dict) for item in raw):
                raise ValueError("every contribution must be a JSON object")
            validated: list[dict[str, Any]] = []
            for item in raw:
                contribution = dict(item)
                result: dict[str, Any] = {
                    "attribute_id": _json_string(contribution, "attribute_id"),
                    "true_points": _json_number(contribution, "true_points"),
                    "false_points": _json_number(contribution, "false_points"),
                }
                for key in ("role", "rationale", "true_explanation", "false_explanation"):
                    if key in contribution:
                        result[key] = _json_string(contribution, key)
                validated.append(result)
            return validated

        def do_POST(self) -> None:
            self._authority_trusted = False
            try:
                parsed = urlsplit(self.path)
                maximum_bytes = (
                    MAX_TEMPLATE_JSON_BYTES
                    if parsed.path in {"/api/templates/import-preview", "/api/templates/import"}
                    else (
                        MAX_PACK_REQUEST_BODY
                        if parsed.path
                        in {
                            "/api/packs/inspect",
                            "/api/packs/audit",
                            "/api/packs/preview",
                            "/api/packs/install",
                            "/api/packs/export",
                        }
                        else MAX_JSON_BODY
                    )
                )
                if parsed.path in {
                    "/api/truth/plan/preview",
                    "/api/truth/plan/apply",
                    "/api/truth/owner/challenge",
                }:
                    maximum_bytes = MAX_PLAN_BYTES + MAX_JSON_BODY
                payload = self._read_json(maximum_bytes=maximum_bytes)
                if parsed.path.startswith("/api/truth/"):
                    if truth_api is None:
                        self._write_error(HTTPStatus.NOT_FOUND, "not found")
                        return
                    truth_routes: dict[
                        str, tuple[Callable[[dict[str, Any]], dict[str, Any]], HTTPStatus]
                    ] = {
                        "/api/truth/preview": (truth_api.preview, HTTPStatus.OK),
                        "/api/truth/apply": (truth_api.apply, HTTPStatus.OK),
                        "/api/truth/plan/preview": (truth_api.preview_plan, HTTPStatus.OK),
                        "/api/truth/plan/apply": (truth_api.apply_plan, HTTPStatus.OK),
                        "/api/truth/materialize/preview": (
                            truth_api.preview_materialization,
                            HTTPStatus.OK,
                        ),
                        "/api/truth/materialize": (
                            truth_api.materialize,
                            HTTPStatus.OK,
                        ),
                        "/api/truth/binding/rebind/preview": (
                            truth_api.preview_rebinding,
                            HTTPStatus.OK,
                        ),
                        "/api/truth/binding/rebind/apply": (
                            truth_api.apply_rebinding,
                            HTTPStatus.OK,
                        ),
                        "/api/truth/binding/exclusion/preview": (
                            truth_api.preview_exclusion,
                            HTTPStatus.OK,
                        ),
                        "/api/truth/binding/exclusion/apply": (
                            truth_api.apply_exclusion,
                            HTTPStatus.OK,
                        ),
                        "/api/truth/proposal/accept": (
                            truth_api.accept_proposal,
                            HTTPStatus.OK,
                        ),
                        "/api/truth/proposal/preview": (
                            truth_api.preview_proposal,
                            HTTPStatus.OK,
                        ),
                        "/api/truth/proposal/reject": (
                            truth_api.reject_proposal,
                            HTTPStatus.OK,
                        ),
                        "/api/truth/proposal/reject/preview": (
                            truth_api.preview_proposal_rejection,
                            HTTPStatus.OK,
                        ),
                        "/api/truth/owner/challenge": (
                            truth_api.owner_challenge,
                            HTTPStatus.CREATED,
                        ),
                        "/api/truth/owner/confirm": (
                            truth_api.owner_confirm,
                            HTTPStatus.OK,
                        ),
                    }
                    if parsed.path in {
                        "/api/truth/owner/challenge",
                        "/api/truth/owner/confirm",
                    }:
                        self._require_browser_owner_origin()
                    if parsed.path == "/api/truth/sync":
                        if payload:
                            raise TruthHttpRequestError("truth sync request is invalid")
                        self._write_json(truth_api.sync())
                        return
                    truth_route = truth_routes.get(parsed.path)
                    if truth_route is None:
                        self._write_error(HTTPStatus.NOT_FOUND, "not found")
                        return
                    truth_handler, truth_status = truth_route
                    self._write_json(truth_handler(payload), status=truth_status)
                    return
                studio_routes = {
                    "/api/studio/preview": (studio_api.preview, HTTPStatus.OK),
                    "/api/studio/apply": (studio_api.apply, HTTPStatus.OK),
                }
                studio_route = studio_routes.get(parsed.path)
                if studio_route is not None:
                    handler, status = studio_route
                    self._write_json(handler(payload), status=status)
                    return
                pack_routes = {
                    "/api/packs/inspect": (pack_api.inspect, HTTPStatus.OK),
                    "/api/packs/audit": (pack_api.audit, HTTPStatus.OK),
                    "/api/packs/preview": (pack_api.preview, HTTPStatus.OK),
                    "/api/packs/install": (pack_api.install, HTTPStatus.CREATED),
                    "/api/packs/export": (pack_api.export, HTTPStatus.OK),
                }
                pack_route = pack_routes.get(parsed.path)
                if pack_route is not None:
                    handler, status = pack_route
                    self._write_json(handler(payload), status=status)
                    return
                lifecycle_routes = {
                    "/api/lifecycle/preview": (lifecycle_api.preview, HTTPStatus.OK),
                    "/api/lifecycle/apply": (lifecycle_api.apply, HTTPStatus.OK),
                    "/api/clone": (lifecycle_api.clone, HTTPStatus.CREATED),
                    "/api/templates/export": (lifecycle_api.template_export, HTTPStatus.OK),
                    "/api/templates/import-preview": (
                        lifecycle_api.template_import_preview,
                        HTTPStatus.OK,
                    ),
                    "/api/templates/import": (
                        lifecycle_api.template_import,
                        HTTPStatus.CREATED,
                    ),
                }
                lifecycle_route = lifecycle_routes.get(parsed.path)
                if lifecycle_route is not None:
                    handler, status = lifecycle_route
                    self._write_json(handler(payload), status=status)
                    return
                follow_through_routes: dict[
                    str,
                    tuple[Callable[..., dict[str, Any]], HTTPStatus],
                ] = {
                    "/api/follow-through/create": (
                        follow_through_api.create,
                        HTTPStatus.CREATED,
                    ),
                    "/api/follow-through/update": (
                        follow_through_api.update,
                        HTTPStatus.OK,
                    ),
                    "/api/follow-through/activate": (
                        follow_through_api.activate,
                        HTTPStatus.OK,
                    ),
                    "/api/follow-through/complete": (
                        follow_through_api.complete,
                        HTTPStatus.OK,
                    ),
                    "/api/follow-through/abandon": (
                        follow_through_api.abandon,
                        HTTPStatus.OK,
                    ),
                    "/api/follow-through/observe": (
                        follow_through_api.observe,
                        HTTPStatus.OK,
                    ),
                    "/api/follow-through/link-snapshot": (
                        follow_through_api.link_snapshot,
                        HTTPStatus.OK,
                    ),
                }
                follow_through_route = follow_through_routes.get(parsed.path)
                if follow_through_route is not None:
                    follow_handler, follow_status = follow_through_route
                    result = follow_handler(
                        payload,
                        has_browser_origin=self.headers.get("Origin") is not None,
                    )
                    self._write_json(result, status=follow_status)
                    return
                legacy_routes = {
                    "/api/snapshots",
                    "/api/responses",
                    "/api/reviews/start",
                    "/api/reviews/complete",
                    "/api/reviews/abandon",
                    "/api/nodes",
                    "/api/attributes",
                    "/api/questions",
                    "/api/projects/template",
                }
                if parsed.path not in legacy_routes:
                    self._write_error(HTTPStatus.NOT_FOUND, "not found")
                    return
                if parsed.path == "/api/snapshots":
                    snapshot, path = save_workspace_snapshot(
                        service.store,
                        node_id=_optional_json_string(payload, "node_id") or None,
                        label=_optional_json_string(payload, "label") or None,
                    )
                    self._write_json(_snapshot_record(snapshot, path), status=HTTPStatus.CREATED)
                    return

                expected_revision = _json_revision(payload)
                if parsed.path == "/api/responses":
                    origin = "browser" if self.headers.get("Origin") is not None else "api"
                    saved = service.set_response(
                        question_id=_json_string(payload, "question_id"),
                        value=_json_string(payload, "value"),
                        expected_revision=expected_revision,
                        session_id=_optional_json_string(payload, "session_id"),
                        origin=origin,
                        reviewed_at=_optional_json_string(payload, "reviewed_at"),
                    )
                    response = saved.to_dict()
                    response["event"] = saved.events[-1].to_dict()
                    self._write_json(response)
                    return
                if parsed.path == "/api/reviews/start":
                    session = service.start_review(
                        node_id=_optional_json_string(payload, "node_id"),
                        mode=_json_string(payload, "mode", default="due_or_unanswered"),
                        expected_revision=expected_revision,
                        as_of=_optional_json_string(payload, "as_of"),
                    )
                    self._write_json(session.to_dict(), status=HTTPStatus.CREATED)
                    return
                if parsed.path == "/api/reviews/complete":
                    session = service.complete_review(
                        session_id=_json_string(payload, "session_id"),
                        expected_revision=expected_revision,
                        completed_at=_optional_json_string(payload, "completed_at"),
                    )
                    self._write_json(session.to_dict())
                    return
                if parsed.path == "/api/reviews/abandon":
                    session = service.abandon_review(
                        session_id=_json_string(payload, "session_id"),
                        expected_revision=expected_revision,
                        completed_at=_optional_json_string(payload, "completed_at"),
                    )
                    self._write_json(session.to_dict())
                    return
                if parsed.path == "/api/nodes":
                    node = service.add_node(
                        parent_id=_json_string(payload, "parent_id"),
                        kind=_json_string(payload, "kind"),
                        title=_json_string(payload, "title"),
                        description=_json_string(payload, "description", default=""),
                        expected_revision=expected_revision,
                    )
                    self._write_json(node.to_dict(), status=HTTPStatus.CREATED)
                    return
                if parsed.path == "/api/attributes":
                    attribute = service.add_attribute(
                        title=_json_string(payload, "title"),
                        group=_json_string(payload, "group"),
                        description=_json_string(payload, "description", default=""),
                        concept_id=_json_string(payload, "concept_id", default=""),
                        attribute_class=_optional_json_string(payload, "attribute_class"),
                        subject_scope=_json_string(payload, "subject_scope", default="person"),
                        low_label=_json_string(
                            payload,
                            "low_label",
                            default="lower current signal",
                        ),
                        high_label=_json_string(
                            payload,
                            "high_label",
                            default="higher current signal",
                        ),
                        expected_revision=expected_revision,
                    )
                    self._write_json(attribute.to_dict(), status=HTTPStatus.CREATED)
                    return
                if parsed.path == "/api/questions":
                    cadence = payload.get("review_cadence_days")
                    if cadence is not None and (
                        not isinstance(cadence, int) or isinstance(cadence, bool)
                    ):
                        raise ValueError("review_cadence_days must be an integer or null")
                    question = service.add_question(
                        node_id=_json_string(payload, "node_id"),
                        text=_json_string(payload, "text"),
                        description=_json_string(payload, "description", default=""),
                        contributions=self._validated_contributions(payload.get("contributions")),
                        subject_scope=_optional_json_string(payload, "subject_scope"),
                        temporal_class=_json_string(
                            payload,
                            "temporal_class",
                            default="current_state",
                        ),
                        review_cadence_days=cadence,
                        true_answer_text=_json_string(payload, "true_answer_text", default=""),
                        false_answer_text=_json_string(payload, "false_answer_text", default=""),
                        expected_revision=expected_revision,
                    )
                    self._write_json(question.to_dict(), status=HTTPStatus.CREATED)
                    return
                if parsed.path == "/api/projects/template":
                    project = service.add_project_template(
                        title=_json_string(payload, "title"),
                        parent_id=_json_string(payload, "parent_id", default="projects"),
                        expected_revision=expected_revision,
                    )
                    self._write_json(project.to_dict(), status=HTTPStatus.CREATED)
                    return
                self._write_error(HTTPStatus.NOT_FOUND, "not found")
            except (BrokenPipeError, ConnectionAbortedError, ConnectionResetError):
                return
            except BaseException as exc:
                self._handle_application_error(exc)

    return WorkspaceHandler


class _WorkspaceHTTPServer(ThreadingHTTPServer):
    """Queue parallel browser asset connections until they can be accepted."""

    request_queue_size = 64


def create_workspace_server(
    store: WorkspaceStore,
    *,
    host: str = "127.0.0.1",
    port: int = 8765,
    allow_network: bool = False,
    truth_store: TruthLedgerStore | None = None,
    truth_binding_store: TruthBindingStore | None = None,
) -> ThreadingHTTPServer:
    if not allow_network and not is_loopback_host(host):
        raise ValueError(
            "workspace server only binds to loopback by default; use --allow-network "
            "only after applying your own network and access controls"
        )
    if not 0 <= port <= 65535:
        raise ValueError("port must be between 0 and 65535")
    truth_service = (
        TruthService(truth_store, truth_binding_store) if truth_store is not None else None
    )
    if truth_service is not None:
        truth_service.reconcile_startup(repair_stale=False)
    return _WorkspaceHTTPServer(
        (host, port), _handler_factory(WorkspaceService(store), truth_service)
    )


def serve_workspace(
    store: WorkspaceStore,
    *,
    host: str = "127.0.0.1",
    port: int = 8765,
    open_browser: bool = True,
    allow_network: bool = False,
    truth_directory: str | Path | None = None,
    truth_bindings: str | Path | None = None,
) -> None:
    server = create_workspace_server(
        store,
        host=host,
        port=port,
        allow_network=allow_network,
        truth_store=TruthLedgerStore(truth_directory) if truth_directory is not None else None,
        truth_binding_store=(
            TruthBindingStore(truth_bindings) if truth_bindings is not None else None
        ),
    )
    actual_host, actual_port = server.server_address[:2]
    host_text = actual_host.decode() if isinstance(actual_host, bytes) else actual_host
    display_host = "127.0.0.1" if host_text in {"0.0.0.0", "::"} else host_text
    url = f"http://{display_host}:{actual_port}/"
    if open_browser:
        threading.Timer(0.25, lambda: webbrowser.open(url)).start()
    print(f"Meaning workspace available at {url}")
    print("Press Ctrl+C to stop. Data remains in the selected local directory.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
