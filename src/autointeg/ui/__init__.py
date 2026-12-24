# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Zhangfan
"""Local browser configuration workspace for autointeg.

The static review report remains read-only.  This optional package launches a
loopback-only HTTP server that edits a folder-driven path project
(``rtl.f`` + ``design/**/*.cfg``), validates every draft through the same core
parser/elaborator used by the CLI, and writes configuration changes back
atomically on explicit save.
"""
