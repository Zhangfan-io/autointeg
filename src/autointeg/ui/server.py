# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Zhangfan
"""Loopback-only HTTP server for the local configuration workspace."""
from __future__ import annotations

import gzip
import hmac
import json
import secrets
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Optional
from urllib.parse import urlsplit

from .session import DraftMismatchError, ProjectSession, SaveConflictError, UIError, UIValidationError
from ..theme import compose_ui_css

STATIC_DIR = Path(__file__).parent / "static"
ALLOWED_STATIC = {
    "app.js": "application/javascript; charset=utf-8",
    "app.css": "text/css; charset=utf-8",
}
MAX_BODY_BYTES = 32 * 1024 * 1024
CSP = (
    "default-src 'self'; img-src 'self' data: blob:; style-src 'self'; script-src 'self'; "
    "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"
)


class WorkspaceHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(self, server_address: tuple[str, int], session: ProjectSession,
                 token: Optional[str] = None, static_dir: Optional[Path] = None):
        self.session = session
        self.token = token or secrets.token_urlsafe(24)
        self.static_dir = Path(static_dir) if static_dir is not None else STATIC_DIR
        self.token = str(self.token)
        super().__init__(server_address, _Handler)

    @property
    def url(self) -> str:
        host, port = self.server_address[:2]
        return f"http://{host}:{port}/"


_ENDPOINT_COLUMNS = ["kind", "ref", "module", "direction", "width", "msb", "lsb", "source_ok", "sink_ok", "group"]


def compact_endpoints(endpoints: list[dict[str, Any]]) -> dict[str, Any]:
    """Compact columnar encoding of the endpoint catalog for HTTP transport."""
    rows = []
    for e in endpoints or []:
        rows.append([
            e.get("kind", ""), e.get("ref", ""), e.get("module", ""), e.get("direction", ""),
            e.get("width", 1), e.get("msb", 0), e.get("lsb", 0),
            1 if e.get("source_ok") else 0, 1 if e.get("sink_ok") else 0, e.get("group", ""),
        ])
    return {"columns": _ENDPOINT_COLUMNS, "rows": rows}


def compact_validation(v: dict[str, Any], *, include_endpoints: bool = False,
                       include_diff: bool = False) -> dict[str, Any]:
    """Trim a validation payload for API transport without changing its semantics."""
    out = dict(v or {})
    out.pop("cfg_text", None)
    if "endpoints" in out:
        if include_endpoints:
            out["endpoints"] = compact_endpoints(out.get("endpoints") or [])
        else:
            out.pop("endpoints", None)
    if not include_diff:
        out["diff"] = ""
    return out


def _host_allowed(host_header: Optional[str]) -> bool:
    if not host_header:
        return False
    try:
        hostname = urlsplit("//" + host_header).hostname
    except Exception:
        return False
    return hostname in ("127.0.0.1", "localhost", "::1")


class _Handler(BaseHTTPRequestHandler):
    server_version = "autointeg-ui/2.0"
    protocol_version = "HTTP/1.1"

    # keep terminal clean; errors are returned as JSON
    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        return

    @property
    def app(self) -> WorkspaceHTTPServer:
        return self.server  # type: ignore[return-value]

    def _discard_body(self) -> None:
        # Drain an unread request body before returning an error so clients that
        # send POST bodies do not hit a connection reset on Windows.
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except Exception:
            return
        if 0 < length <= MAX_BODY_BYTES:
            try:
                self.rfile.read(length)
            except Exception:
                pass

    def _host_ok(self) -> bool:
        if _host_allowed(self.headers.get("Host")):
            return True
        self._discard_body()
        self._send_json(403, {"error": "forbidden host"})
        return False

    def _token_ok(self) -> bool:
        supplied = self.headers.get("x-autointeg-token") or ""
        if hmac.compare_digest(supplied, self.app.token):
            return True
        self._discard_body()
        self._send_json(403, {"error": "forbidden"})
        return False

    def _common_headers(self, ctype: str, length: int, cache: str = "no-store") -> dict[str, str]:
        return {
            "Content-Type": ctype,
            "Content-Length": str(length),
            "Cache-Control": cache,
            "X-Content-Type-Options": "nosniff",
            "X-Frame-Options": "DENY",
            "Referrer-Policy": "no-referrer",
            "Content-Security-Policy": CSP,
        }

    def _send_bytes(self, status: int, body: bytes, ctype: str) -> None:
        use_gzip = len(body) >= 512 and "gzip" in (self.headers.get("Accept-Encoding") or "").lower()
        if use_gzip:
            body = gzip.compress(body, compresslevel=6)
        self.send_response(status)
        for k, v in self._common_headers(ctype, len(body)).items():
            self.send_header(k, v)
        if use_gzip:
            self.send_header("Content-Encoding", "gzip")
            self.send_header("Vary", "Accept-Encoding")
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _send_json(self, status: int, obj: Any) -> None:
        body = json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        self._send_bytes(status, body, "application/json; charset=utf-8")

    def _read_json(self) -> Optional[dict[str, Any]]:
        raw_len = self.headers.get("Content-Length")
        try:
            length = int(raw_len) if raw_len is not None else -1
        except ValueError:
            length = -1
        if length < 0:
            self._send_json(400, {"error": "missing Content-Length"})
            return None
        if length > MAX_BODY_BYTES:
            self._send_json(413, {"error": "request body too large"})
            return None
        raw = self.rfile.read(length)
        try:
            data = json.loads(raw.decode("utf-8"))
        except Exception:
            self._send_json(400, {"error": "invalid JSON body"})
            return None
        if not isinstance(data, dict):
            self._send_json(400, {"error": "JSON body must be an object"})
            return None
        return data

    def do_GET(self) -> None:  # noqa: N802
        if not self._host_ok():
            return
        path = urlsplit(self.path).path
        if path == "/favicon.ico":
            self.send_response(204)
            for k, v in self._common_headers("image/x-icon", 0).items():
                self.send_header(k, v)
            self.end_headers()
            return
        if path in ("/", "/index.html"):
            try:
                html = (self.app.static_dir / "index.html").read_text(encoding="utf-8")
            except OSError:
                self._send_json(500, {"error": "static index.html missing"})
                return
            body = html.replace("__AUTOINTEG_TOKEN__", self.app.token).encode("utf-8")
            self._send_bytes(200, body, "text/html; charset=utf-8")
            return
        if path.startswith("/static/"):
            name = path[len("/static/"):]
            if name not in ALLOWED_STATIC:
                self._send_json(404, {"error": "not found"})
                return
            try:
                if name == "app.css":
                    text = (self.app.static_dir / name).read_text(encoding="utf-8")
                    body = compose_ui_css(text).encode("utf-8")
                else:
                    body = (self.app.static_dir / name).read_bytes()
            except OSError:
                self._send_json(404, {"error": "not found"})
                return
            self._send_bytes(200, body, ALLOWED_STATIC[name])
            return
        if path == "/api/project":
            if not self._token_ok():
                return
            try:
                payload = dict(self.app.session.project_payload())
                payload["validation"] = compact_validation(payload.get("validation") or {})
            except UIError as exc:
                self._send_json(400, {"error": str(exc)})
                return
            except Exception as exc:  # defensive
                self._send_json(500, {"error": f"internal error: {exc}"})
                return
            self._send_json(200, payload)
            return
        if path == "/api/endpoints":
            if not self._token_ok():
                return
            try:
                eps = self.app.session.endpoints_payload()
            except UIError as exc:
                self._send_json(400, {"error": str(exc)})
                return
            except Exception as exc:  # defensive
                self._send_json(500, {"error": f"internal error: {exc}"})
                return
            self._send_json(200, {"endpoints": compact_endpoints(eps)})
            return
        if path == "/api/modules":
            if not self._token_ok():
                return
            fn = getattr(self.app.session, "available_modules", None)
            if fn is None:
                self._send_json(200, {"rtl": [], "units": [], "current": ""})
                return
            try:
                self._send_json(200, fn())
            except UIError as exc:
                self._send_json(400, {"error": str(exc)})
                return
            except Exception as exc:  # defensive
                self._send_json(500, {"error": f"internal error: {exc}"})
                return
            return
        self._send_json(404, {"error": "not found"})

    def do_POST(self) -> None:  # noqa: N802
        if not self._host_ok():
            return
        path = urlsplit(self.path).path
        if path not in ("/api/validate", "/api/compare-draft", "/api/compare-folder", "/api/compare-export",
                        "/api/save", "/api/build", "/api/open-report", "/api/add-instance", "/api/open-module",
                        "/api/hierarchy-op"):
            self._discard_body()
            self._send_json(404, {"error": "not found"})
            return
        if not self._token_ok():
            return
        data = self._read_json()
        if data is None:
            return
        session = self.app.session
        if path == "/api/open-report":
            if data:
                self._send_json(400, {"error": "open-report accepts no parameters"})
                return
            try:
                result = session.open_report()
            except UIError as exc:
                self._send_json(404, {"ok": False, "error": str(exc)})
                return
            except Exception as exc:  # defensive
                self._send_json(500, {"ok": False, "error": f"internal error: {exc}"})
                return
            self._send_json(200, result)
            return
        if path == "/api/open-module":
            fn = getattr(session, "open_module", None)
            if fn is None:
                self._send_json(400, {"ok": False, "error": "当前项目是单文件扁平 cfg，不支持切换模块 cfg"})
                return
            try:
                result = fn(data.get("cfg"))
            except SaveConflictError as exc:
                self._send_json(409, {"ok": False, "conflict": True, "error": str(exc)})
                return
            except UIError as exc:
                self._send_json(400, {"ok": False, "error": str(exc)})
                return
            except Exception as exc:  # defensive
                self._send_json(500, {"ok": False, "error": f"internal error: {exc}"})
                return
            self._send_json(200, result)
            return
        if path == "/api/hierarchy-op":
            fn = getattr(session, "hierarchy_op", None)
            if fn is None:
                self._send_json(400, {"ok": False, "error": "当前会话不支持层级操作"})
                return
            try:
                result = fn(data)
            except SaveConflictError as exc:
                self._send_json(409, {"ok": False, "conflict": True, "error": str(exc)})
                return
            except UIError as exc:
                self._send_json(400, {"ok": False, "error": str(exc)})
                return
            except Exception as exc:
                self._send_json(500, {"ok": False, "error": f"internal error: {exc}"})
                return
            self._send_json(200, result)
            return
        if path == "/api/add-instance":
            fn = getattr(session, "add_instance", None)
            if fn is None:
                self._send_json(400, {"ok": False, "error": "当前项目是单文件扁平 cfg，添加实例仅支持分模块 cfg 项目"})
                return
            try:
                result = fn(data)
            except SaveConflictError as exc:
                self._send_json(409, {"ok": False, "conflict": True, "error": str(exc)})
                return
            except UIError as exc:
                self._send_json(400, {"ok": False, "error": str(exc)})
                return
            except Exception as exc:  # defensive
                self._send_json(500, {"ok": False, "error": f"internal error: {exc}"})
                return
            self._send_json(200, result)
            return
        if path == "/api/build":
            try:
                result = session.build_output()
            except SaveConflictError as exc:
                self._send_json(409, {"ok": False, "conflict": True, "error": str(exc)})
                return
            except UIError as exc:
                self._send_json(400, {"ok": False, "error": str(exc)})
                return
            except Exception as exc:  # defensive
                self._send_json(500, {"ok": False, "error": f"internal error: {exc}"})
                return
            self._send_json(200 if result.get("ok") else 409, result)
            return
        if path == "/api/compare-draft":
            if "draft" not in data:
                self._send_json(400, {"ok": False, "error": "missing 'draft' in request body"})
                return
            try:
                result = session.draft_connection_diff(data.get("draft"))
            except SaveConflictError as exc:
                self._send_json(409, {"ok": False, "conflict": True, "error": str(exc)})
                return
            except UIError as exc:
                self._send_json(400, {"ok": False, "error": str(exc)})
                return
            except Exception as exc:  # defensive
                self._send_json(500, {"ok": False, "error": f"internal error: {exc}"})
                return
            self._send_json(200, result)
            return
        if path == "/api/compare-folder":
            try:
                result = session.compare_external_dirs(data.get("dir_a"), data.get("dir_b"))
            except UIError as exc:
                self._send_json(400, {"ok": False, "status": "invalid", "error": str(exc), "message": str(exc)})
                return
            except Exception as exc:  # defensive
                self._send_json(500, {"ok": False, "status": "invalid", "error": f"internal error: {exc}"})
                return
            self._send_json(200, result)
            return
        if path == "/api/compare-export":
            try:
                result = session.export_connection_diff(data)
            except UIError as exc:
                self._send_json(400, {"ok": False, "error": str(exc)})
                return
            except Exception as exc:  # defensive
                self._send_json(500, {"ok": False, "error": f"internal error: {exc}"})
                return
            self._send_json(200, result)
            return
        if "draft" not in data:
            self._send_json(400, {"error": "missing 'draft' in request body"})
            return
        draft = data.get("draft")
        try:
            if path == "/api/validate":
                include_endpoints = bool(data.get("include_endpoints"))
                include_diff = bool(data.get("include_diff"))
                result = session.validate(draft, include_diff=include_diff)
                self._send_json(200, compact_validation(
                    result, include_endpoints=include_endpoints, include_diff=include_diff))
            else:  # /api/save: draft_digest is mandatory; the server revalidates everything
                raw_digest = data.get("draft_digest")
                if not isinstance(raw_digest, str) or not raw_digest:
                    self._send_json(400, {"saved": False, "error": "missing 'draft_digest' in request body"})
                    return
                try:
                    result = session.save(draft, expected_digest=raw_digest)
                except DraftMismatchError as exc:
                    self._send_json(409, {"saved": False, "stale": True, "error": str(exc),
                                          "validation": compact_validation(exc.validation)})
                    return
                except UIValidationError as exc:
                    self._send_json(409, {"saved": False, "error": str(exc),
                                          "validation": compact_validation(exc.validation)})
                    return
                except SaveConflictError as exc:
                    self._send_json(409, {"saved": False, "conflict": True, "error": str(exc)})
                    return
                out = dict(result)
                if isinstance(out.get("validation"), dict):
                    out["validation"] = compact_validation(out["validation"])
                self._send_json(200, out)
        except UIError as exc:
            self._send_json(400, {"error": str(exc)})
        except Exception as exc:  # defensive: never crash the server thread
            self._send_json(500, {"error": f"internal error: {exc}"})


def create_server(cfg_path: str | Path, *, port: int = 0, token: Optional[str] = None,
                  session: Optional[ProjectSession] = None,
                  static_dir: Optional[Path] = None) -> WorkspaceHTTPServer:
    """Create a loopback-only server bound to 127.0.0.1.

    ``port=0`` asks the OS for a free port.  The session is created (loading the
    cfg and caching leaf RTL) unless one is supplied by tests.
    """
    if session is None:
        sess = ProjectSession(cfg_path)
    else:
        sess = session
    return WorkspaceHTTPServer(("127.0.0.1", int(port)), sess, token=token, static_dir=static_dir)
