# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Zhangfan
"""Path helpers shared by project modules."""
from __future__ import annotations

import os
from pathlib import Path


def rel_posix(path: Path, base: Path) -> str:
    try:
        return Path(os.path.relpath(path.resolve(), base.resolve())).as_posix()
    except (ValueError, OSError):
        return Path(path).resolve().as_posix()
