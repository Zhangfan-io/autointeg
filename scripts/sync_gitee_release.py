#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Zhangfan
"""Attach release assets to a Gitee release (Gitee OpenAPI v5, stdlib only).

Usage:
    python scripts/sync_gitee_release.py --repo OWNER/REPO --tag TAG \
        --name NAME --token TOKEN [--body TEXT] [--prerelease] FILE [FILE...]

Behaviour:
    * Looks up an existing release with ``tag_name == TAG``; creates it
      (target_commitish=main) when missing.
    * Skips files whose asset name already exists on the release, so re-runs
      are idempotent.
    * Uploads the remaining files as ``multipart/form-data`` to
      ``/repos/{repo}/releases/{release_id}/attach_files`` and prints the
      uploaded file name, size and download URL.

Only the Python standard library is used.  The access token is never printed;
error messages are redacted.
"""
from __future__ import annotations

import argparse
import json
import mimetypes
import os
import secrets
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Optional

API_BASE = os.environ.get("GITEE_API_BASE", "https://gitee.com/api/v5").rstrip("/")
USER_AGENT = "autointeg-gitee-release-sync/2.1"
DEFAULT_TIMEOUT = 120
UPLOAD_TIMEOUT = 7200  # up to 2 hours per file (large bundles over slow links)
UPLOAD_ATTEMPTS = 3


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _fmt_duration(seconds: float) -> str:
    seconds = max(0.0, float(seconds))
    if seconds < 60:
        return f"{seconds:.1f}s"
    minutes, sec = divmod(int(round(seconds)), 60)
    if minutes < 60:
        return f"{minutes}m{sec:02d}s"
    hours, minutes = divmod(minutes, 60)
    return f"{hours}h{minutes:02d}m{sec:02d}s"


class ApiError(Exception):
    """Gitee API or transport error (message never contains the token)."""


def _redact(text: str, token: str) -> str:
    if token:
        text = text.replace(token, "***")
        text = text.replace(urllib.parse.quote(token, safe=""), "***")
    return text


def _repo_path(repo: str) -> str:
    return urllib.parse.quote(repo.strip("/"), safe="/")


def _error_message_from_body(raw: bytes) -> str:
    if not raw:
        return ""
    text = raw.decode("utf-8", errors="replace").strip()
    try:
        data = json.loads(text)
    except Exception:
        return text[:500]
    if isinstance(data, dict):
        for key in ("message", "msg", "error_description"):
            value = data.get(key)
            if isinstance(value, str) and value:
                return value
        err = data.get("error")
        if isinstance(err, str) and err:
            return err
        if isinstance(err, dict):
            for key in ("message", "msg", "error_description"):
                value = err.get(key)
                if isinstance(value, str) and value:
                    return value
        return json.dumps(data, ensure_ascii=False)[:500]
    return str(data)[:500]


def _read_response(resp: Any, method: str, path: str) -> Any:
    try:
        raw = resp.read()
    except OSError as exc:
        raise ApiError(f"failed reading response for {method} {path}: {exc}") from None
    if not raw:
        return None
    try:
        return json.loads(raw.decode("utf-8"))
    except Exception:
        snippet = raw.decode("utf-8", errors="replace")[:200]
        raise ApiError(f"invalid JSON response for {method} {path}: {snippet!r}") from None


def _request_json(
    method: str,
    path: str,
    *,
    query: Optional[list[tuple[str, str]]] = None,
    form: Optional[dict[str, str]] = None,
    timeout: float = DEFAULT_TIMEOUT,
) -> Any:
    url = f"{API_BASE}{path}"
    if query:
        url += "?" + urllib.parse.urlencode(query)
    data: Optional[bytes] = None
    headers = {"Accept": "application/json", "User-Agent": USER_AGENT}
    if form is not None:
        data = urllib.parse.urlencode(form).encode("utf-8")
        headers["Content-Type"] = "application/x-www-form-urlencoded"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return _read_response(resp, method, path)
    except urllib.error.HTTPError as exc:
        raw = b""
        try:
            raw = exc.read()
        except Exception:
            pass
        message = _error_message_from_body(raw) or str(exc.reason or "")
        raise ApiError(f"HTTP {exc.code} on {method} {path}: {message}") from None
    except urllib.error.URLError as exc:
        raise ApiError(f"request failed for {method} {path}: {exc.reason}") from None
    except OSError as exc:
        raise ApiError(f"request failed for {method} {path}: {exc}") from None


def _asset_names(release: dict[str, Any]) -> set[str]:
    names: set[str] = set()
    for key in ("assets", "release_files", "files", "attachments"):
        value = release.get(key)
        if not isinstance(value, list):
            continue
        for item in value:
            if isinstance(item, dict):
                name = item.get("name") or item.get("filename")
                if name:
                    names.add(str(name))
            elif isinstance(item, str) and item:
                names.add(item)
    return names


def find_release(repo: str, tag: str, token: str) -> Optional[dict[str, Any]]:
    """Find the release whose tag_name equals ``tag`` (paginated, 100 per page)."""
    path = f"/repos/{_repo_path(repo)}/releases"
    page = 1
    while True:
        query = [("access_token", token), ("per_page", "100")]
        if page > 1:
            query.append(("page", str(page)))
        data = _request_json("GET", path, query=query)
        if not isinstance(data, list):
            message = _error_message_from_body(
                json.dumps(data, ensure_ascii=False).encode("utf-8")
            ) if data is not None else ""
            raise ApiError(f"unexpected response while listing releases: {message or data!r}")
        for release in data:
            if isinstance(release, dict) and str(release.get("tag_name", "")) == tag:
                return release
        if len(data) < 100 or page >= 20:
            return None
        page += 1


def create_release(repo: str, *, tag: str, name: str, body: str,
                   prerelease: bool, token: str) -> dict[str, Any]:
    path = f"/repos/{_repo_path(repo)}/releases"
    form = {
        "access_token": token,
        "tag_name": tag,
        "name": name,
        "body": body,
        "prerelease": "true" if prerelease else "false",
        "target_commitish": "main",
    }
    data = _request_json("POST", path, form=form)
    if not isinstance(data, dict) or data.get("id") is None:
        message = _error_message_from_body(
            json.dumps(data, ensure_ascii=False).encode("utf-8")
        ) if data is not None else ""
        raise ApiError(f"unexpected response while creating release: {message or data!r}")
    return data


def _multipart_body(fields: dict[str, str], file_field: str,
                    file_path: Path) -> tuple[bytes, str]:
    boundary = f"----autointegBoundary{secrets.token_hex(16)}"
    chunks: list[bytes] = []
    for name, value in fields.items():
        chunks.append(f"--{boundary}\r\n".encode("ascii"))
        chunks.append(f'Content-Disposition: form-data; name="{name}"\r\n\r\n'.encode("ascii"))
        chunks.append(str(value).encode("utf-8"))
        chunks.append(b"\r\n")
    filename = file_path.name
    safe_name = (filename.replace("\\", "_").replace('"', "_")
                 .replace("\r", "").replace("\n", ""))
    encoded_name = urllib.parse.quote(filename, safe="")
    content_type = mimetypes.guess_type(filename)[0] or "application/octet-stream"
    chunks.append(f"--{boundary}\r\n".encode("ascii"))
    disposition = (f'Content-Disposition: form-data; name="{file_field}"; '
                   f'filename="{safe_name}"; filename*=UTF-8\'\'{encoded_name}\r\n')
    chunks.append(disposition.encode("utf-8"))
    chunks.append(f"Content-Type: {content_type}\r\n\r\n".encode("ascii"))
    chunks.append(file_path.read_bytes())
    chunks.append(f"\r\n--{boundary}--\r\n".encode("ascii"))
    return b"".join(chunks), boundary


def attach_file(repo: str, release_id: Any, token: str, file_path: Path) -> Any:
    """Upload one file via multipart/form-data; returns parsed JSON response."""
    path = f"/repos/{_repo_path(repo)}/releases/{release_id}/attach_files"
    body, boundary = _multipart_body({"access_token": token}, "file", file_path)
    headers = {
        "Accept": "application/json",
        "Content-Type": f"multipart/form-data; boundary={boundary}",
        "Content-Length": str(len(body)),
        "User-Agent": USER_AGENT,
    }
    last_error = ""
    for attempt in range(1, UPLOAD_ATTEMPTS + 1):
        attempt_started = time.monotonic()
        req = urllib.request.Request(f"{API_BASE}{path}", data=body, headers=headers, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=UPLOAD_TIMEOUT) as resp:
                return _read_response(resp, "POST", path)
        except urllib.error.HTTPError as exc:
            raw = b""
            try:
                raw = exc.read()
            except Exception:
                pass
            message = _error_message_from_body(raw) or str(exc.reason or "")
            raise ApiError(f"HTTP {exc.code} on POST {path}: {message}") from None
        except urllib.error.URLError as exc:
            last_error = f"request failed for POST {path}: {exc.reason}"
        except OSError as exc:
            last_error = f"request failed for POST {path}: {exc}"
        if attempt < UPLOAD_ATTEMPTS:
            delay = 5 * attempt
            elapsed = time.monotonic() - attempt_started
            print(f"[{_now()}] Upload attempt {attempt}/{UPLOAD_ATTEMPTS} for "
                  f"{file_path.name} failed after {_fmt_duration(elapsed)}: "
                  f"{_redact(last_error, token)}; retrying in {delay}s", flush=True)
            time.sleep(delay)
    raise ApiError(last_error)


def _attachment_info(data: Any, fallback: Path) -> dict[str, Any]:
    item: Any = data
    if isinstance(item, list):
        item = item[0] if item else {}
    if not isinstance(item, dict):
        item = {}
    name = item.get("name") or item.get("filename") or fallback.name
    size: Any = item.get("size")
    if isinstance(size, bool) or not isinstance(size, (int, float)):
        try:
            size = int(size)
        except Exception:
            size = fallback.stat().st_size
    url = (item.get("browser_download_url") or item.get("download_url")
           or item.get("url") or "")
    return {"name": str(name), "size": int(size), "url": str(url)}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Sync release assets to a Gitee release (idempotent, Gitee OpenAPI v5, stdlib only).",
    )
    parser.add_argument("--repo", required=True, help="Gitee repository, e.g. OWNER/REPO")
    parser.add_argument("--tag", required=True, help="Release tag_name")
    parser.add_argument("--name", required=True, help="Release display name")
    parser.add_argument("--token", required=True, help="Gitee access token (never printed)")
    parser.add_argument("--body", default="", help="Release description (used when creating a release; defaults to a non-empty synced-from-GitHub note)")
    parser.add_argument("--prerelease", action="store_true",
                        help="Mark a newly created release as prerelease")
    parser.add_argument("files", metavar="FILE", nargs="+", help="Files to attach as release assets")
    return parser


def main(argv: Optional[list[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    token = args.token or ""

    def fail(message: str) -> int:
        print(f"error: {_redact(message, token)}", file=sys.stderr)
        return 1

    if not token.strip():
        return fail("--token must not be empty")
    repo = args.repo.strip().strip("/")
    parts = repo.split("/")
    if len(parts) != 2 or not parts[0] or not parts[1]:
        return fail("--repo must be in OWNER/REPO form")
    if not args.tag.strip():
        return fail("--tag must not be empty")
    if not args.name.strip():
        return fail("--name must not be empty")

    files = [Path(f) for f in args.files]
    for path in files:
        if not path.is_file():
            return fail(f"input file not found or not a regular file: {path}")

    try:
        release = find_release(repo, args.tag, token)
        if release is None:
            created = create_release(
                repo, tag=args.tag, name=args.name, body=args.body or f"Synced from GitHub Release ({args.tag})",
                prerelease=bool(args.prerelease), token=token,
            )
            release_id = created.get("id")
            existing = _asset_names(created)
            print(f"Created Gitee release '{args.tag}' (id {release_id})")
        else:
            release_id = release.get("id")
            existing = _asset_names(release)
            print(f"Found existing Gitee release '{args.tag}' (id {release_id})")
        if release_id is None:
            raise ApiError("Gitee release response does not contain an id")

        print(f"[{_now()}] Sync started for Gitee release '{args.tag}': {len(files)} file(s), "
              f"upload timeout {UPLOAD_TIMEOUT}s, max {UPLOAD_ATTEMPTS} attempts per file", flush=True)
        for path in files:
            if path.name in existing:
                print(f"Skipped existing asset: {path.name}", flush=True)
                continue
            size = path.stat().st_size
            print(f"[{_now()}] Uploading: {path.name} ({size} bytes) ...", flush=True)
            started = time.monotonic()
            data = attach_file(repo, release_id, token, path)
            elapsed = time.monotonic() - started
            info = _attachment_info(data, path)
            existing.add(info["name"])
            existing.add(path.name)
            url = info["url"] or "(no download URL in response)"
            print(f"[{_now()}] Uploaded: {info['name']} ({info['size']} bytes) "
                  f"in {_fmt_duration(elapsed)} -> {url}", flush=True)
        print(f"[{_now()}] Done: Gitee release '{args.tag}' synced with {len(files)} file(s).",
              flush=True)
        return 0
    except ApiError as exc:
        return fail(str(exc))
    except Exception as exc:  # defensive: never print a raw traceback/token
        return fail(f"unexpected error: {type(exc).__name__}: {exc}")


if __name__ == "__main__":
    sys.exit(main())
