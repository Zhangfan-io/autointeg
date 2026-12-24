# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Zhangfan
"""PyInstaller entry point for the packaged autointeg CLI and workbench.

The same built bootloader is copied to ``autointeg-ui(.exe)``; the executable
name selects the UI launcher, every other name runs the CLI.
"""
from __future__ import annotations

import sys
from pathlib import Path


def _is_ui() -> bool:
    stem = Path(sys.argv[0]).stem.lower().replace("_", "-")
    return stem == "autointeg-ui" or stem.startswith("autointeg-ui-")


def main() -> int:
    if _is_ui():
        from autointeg.ui.__main__ import main as ui_main

        return ui_main()
    from autointeg.cli import main as cli_main

    return cli_main()


if __name__ == "__main__":
    raise SystemExit(main())
