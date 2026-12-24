# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Zhangfan
"""Launcher: ``python -m autointeg.ui <project-folder>`` or ``autointeg-ui <project-folder>``."""
from __future__ import annotations

import argparse
import sys
import webbrowser
from typing import Optional

import re
from pathlib import Path

from .server import create_server
from .session import ProjectSession, UIError
from ..project import initialize_project


def build_arg_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog="autointeg-ui",
        description="Local browser configuration workspace for a folder-driven autointeg project "
                    "(rtl.f + design/**/*.cfg). A directory containing only RTL .v/.sv files is "
                    "bootstrapped into a starter project. Serves only on 127.0.0.1 and validates "
                    "every draft with the real autointeg core.",
    )
    ap.add_argument("config", help="project folder (rtl.f + design/) or a pure RTL folder to initialize")
    ap.add_argument("--port", type=int, default=0, help="loopback port (default: 0 = pick a free port)")
    ap.add_argument("--no-open", action="store_true", help="do not try to open the default browser")
    return ap


def _bootstrap_folder(folder: Path) -> Path:
    """Resolve a project folder; initialize only a completely uninitialized pure-RTL folder."""
    folder = folder.resolve()
    if not folder.is_dir():
        raise UIError(f"项目文件夹不存在: {folder}")
    has_rtl = (folder / "rtl.f").is_file()
    has_design = (folder / "design").is_dir()
    if has_rtl and has_design:
        return folder
    if has_rtl or has_design:
        missing = "design/" if has_rtl else "rtl.f"
        raise UIError(f"项目不完整：缺少 {missing}（不会扫描目录兜底）")
    try:
        initialize_project(folder)
    except Exception as exc:
        raise UIError(f"无法从文件夹 '{folder}' 初始化项目: {exc}") from exc
    return folder


def main(argv: Optional[list[str]] = None) -> int:
    args = build_arg_parser().parse_args(argv)
    config_arg = Path(args.config)
    try:
        if not config_arg.is_dir():
            raise UIError(f"需要项目文件夹路径（包含 rtl.f 与 design/）: {args.config}")
        config_arg = _bootstrap_folder(config_arg)
        session = ProjectSession(config_arg)
        server = create_server(config_arg, port=args.port, session=session)
    except UIError as exc:
        print(f"autointeg-ui failed to load project:\n{exc}", file=sys.stderr)
        return 1
    except OSError as exc:
        print(f"autointeg-ui failed to start server: {exc}", file=sys.stderr)
        return 1
    host, port = server.server_address[:2]
    url = f"http://{host}:{port}/"
    print(f"autointeg-ui workspace -> {url}", flush=True)
    print(f"  project: {session.project_dir}", flush=True)
    print(f"  tops: {', '.join(session.project.tops)}", flush=True)
    print("  local-only server (127.0.0.1); press Ctrl+C to stop.", flush=True)
    if not args.no_open:
        try:
            webbrowser.open(url)
        except Exception:
            pass
    try:
        server.serve_forever(poll_interval=0.2)
    except KeyboardInterrupt:
        print("\nautointeg-ui stopped.")
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
