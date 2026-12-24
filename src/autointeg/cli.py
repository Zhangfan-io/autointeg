# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Zhangfan
from __future__ import annotations

import argparse
import sys
from typing import Any, Optional

from . import __version__
from .diagnostics import Diagnostic, DiagSink
from .project import initialize_project
from .service import (
    build_project,
    check_project,
    compare_projects,
    counts as _counts,
    diag_lines,
    export_ipxact,
    has_errors as _has_errors,
    sorted_diags as _sorted_diags,
    verify_ipxact,
)

# ---------------------------------------------------------------------------
# Diagnostics presentation helper (formatting lives in service.diag_lines)
# ---------------------------------------------------------------------------

def _print_diags_grouped(diags: list[Diagnostic], out=None, error_limit: int = 30, warning_limit: int = 3) -> None:
    if out is None:
        out = sys.stdout
    for line in diag_lines(diags, error_limit=error_limit, warning_limit=warning_limit):
        print(line, file=out)


def _format_diff(diff: Any, limit: int = 140) -> str:
    def short(v: Any) -> str:
        s = "undriven" if v is None else str(v)
        return s if len(s) <= limit else s[:limit - 1] + "…"

    msg = f"[{diff.kind}] {diff.message}"
    if diff.old is not None or diff.new is not None:
        msg += f" | old={short(diff.old)} -> new={short(diff.new)}"
    return msg


# ---------------------------------------------------------------------------
# lift
# ---------------------------------------------------------------------------

def cmd_lift(args: argparse.Namespace) -> int:
    try:
        result = initialize_project(args.rtl_folder, args.output)
    except Exception as exc:
        print(f"autointeg lift failed: {exc}", file=sys.stderr)
        return 1
    print(f"autointeg lift ok -> {result['project_dir']}")
    print(f"  rtl.f: {result['rtl_f']}")
    print(f"  tops: {', '.join(result['tops'])}")
    print(f"  design files: {len(result['design_files'])}")
    for f in result["design_files"]:
        print(f"    {f}")
    return 0


# ---------------------------------------------------------------------------
# check
# ---------------------------------------------------------------------------

def cmd_check(args: argparse.Namespace) -> int:
    sink = DiagSink()
    design, units, comparisons = check_project(
        args.config, sink, baseline_ref=args.baseline, need_flat=True)
    diags = _sorted_diags(sink.items)
    counts = _counts(diags)
    ok = not _has_errors(diags) and design is not None and bool(units)
    mismatch = any(not c["equivalent"] for c in comparisons.values())
    print(f"autointeg check {args.config}")
    if design is not None:
        print(f"  project: {design.project_name} ({len(design.design_files)} cfg file(s), "
              f"{len(design.rtl_files)} rtl.f file(s))")
        if design.tops:
            print(f"  top module(s): {', '.join(design.tops)}")
    print(f"  diagnostics: {counts['error']} error(s), {counts['warning']} warning(s)")
    if diags:
        _print_diags_grouped(diags)
    for top in sorted(comparisons):
        c = comparisons[top]
        print(f"  baseline[{top}]: {'EQUIVALENT' if c['equivalent'] else 'DIFFERENT'} "
              f"({c['compared_points']} endpoint bits, {c['compared_instances']} IP instances)")
        if not c["equivalent"]:
            for diff in c["differences"][:30]:
                print(f"    {_format_diff(diff)}")
            if len(c["differences"]) > 30:
                print(f"    ... ({len(c['differences']) - 30} more differences)")
    if not ok:
        return 1
    if mismatch:
        return 1
    return 0


# ---------------------------------------------------------------------------
# build (delegates to the shared core service used by the UI as well)
# ---------------------------------------------------------------------------

def cmd_build(args: argparse.Namespace) -> int:
    result = build_project(args.config, args.output)
    if result.get("stdout"):
        sys.stdout.write(result["stdout"])
    if result.get("stderr"):
        sys.stderr.write(result["stderr"])
    return int(result.get("exit_code", 1))


# ---------------------------------------------------------------------------
# compare: connection relations between two project folders
# ---------------------------------------------------------------------------

def cmd_compare(args: argparse.Namespace) -> int:
    result = compare_projects(args.project_a, args.project_b)
    print(f"autointeg compare {args.project_a} {args.project_b}")
    if not result["ok"]:
        for side, label in (("a", "A"), ("b", "B")):
            diags = result["diagnostics"][side]
            counts = _counts(diags)
            print(f"  {label} diagnostics: {counts['error']} error(s), {counts['warning']} warning(s)")
            if diags:
                _print_diags_grouped(diags)
        print("  result: INVALID (fix project errors first)")
        return 1
    all_tops = sorted(set(result["tops_a"]) | set(result["tops_b"]))
    print(f"  top module(s): {', '.join(all_tops)}")
    print(f"  compared: {result['compared_points']} endpoint bits, "
          f"{result['compared_instances']} IP instances")
    for top in sorted(result["comparisons"]):
        c = result["comparisons"][top]
        status = c["status"]
        if status == "equivalent":
            print(f"  connections[{top}]: EQUIVALENT ({c['compared_points']} endpoint bits, "
                  f"{c['compared_instances']} IP instances)")
            continue
        if status == "different":
            diffs = c["differences"]
            print(f"  connections[{top}]: DIFFERENT ({len(diffs)} change(s), "
                  f"{c['compared_points']} endpoint bits compared)")
            for diff in diffs[:50]:
                print(f"    {_format_diff(diff)}")
            if len(diffs) > 50:
                print(f"    ... ({len(diffs) - 50} more differences)")
        elif status in ("only_in_a", "only_in_b"):
            print(f"  top[{top}]: only present in {'A' if status == 'only_in_a' else 'B'}")
    if result["equivalent"]:
        print("  result: connection relations EQUIVALENT")
        return 0
    print("  result: connection relations DIFFERENT")
    return 1


# ---------------------------------------------------------------------------
# export-ipxact: IP-XACT 2014/2022 components (+ optional top-level designs)
# ---------------------------------------------------------------------------

def cmd_export_ipxact(args: argparse.Namespace) -> int:
    include_design = bool(getattr(args, "design", False))
    allow_partial = bool(getattr(args, "allow_partial", False))
    if allow_partial and not include_design:
        print("autointeg export-ipxact: --allow-partial requires --design", file=sys.stderr)
        return 2
    result = export_ipxact(
        args.project, args.output,
        vendor=args.vendor, library=args.library, ip_version=args.ip_version,
        include_design=include_design, allow_partial=allow_partial,
        ipxact_version=getattr(args, "ipxact_version", "2014"),
    )
    print(f"autointeg export-ipxact {args.project}")
    if result["ok"]:
        print(f"  components: {len(result['components'])}")
        if include_design:
            print(f"  designs: {len(result['designs'])}")
            print(f"  component refs: {result['component_refs']}")
            print(f"  connections: {result['connections']}")
            print(f"  skipped: {len(result['skipped'])}")
            for item in result["skipped"]:
                loc = ""
                if item.get("file"):
                    loc = f"{item['file']}:{item.get('line', '?')}: "
                print(f"    {loc}{item.get('endpoint', '')} = {item.get('expression', '')} "
                      f"({item.get('reason', '')})")
        print(f"  out dir: {result['out_dir']}")
        return 0
    diags = result["diagnostics"]
    c = _counts(diags)
    print(f"  diagnostics: {c['error']} error(s), {c['warning']} warning(s)")
    if diags:
        _print_diags_grouped(diags)
    return int(result.get("exit_code", 1))


# ---------------------------------------------------------------------------
# verify-ipxact: IP-XACT 2014/2022 component coherency check (read-only)
# ---------------------------------------------------------------------------

def cmd_verify_ipxact(args: argparse.Namespace) -> int:
    result = verify_ipxact(args.project, args.ipxact_dir, strict=bool(getattr(args, "strict", False)))
    print(f"autointeg verify-ipxact {args.project} {args.ipxact_dir}")
    print(f"  checked: {result['checked']} component(s)")
    labels = {"ok": "OK", "mismatch": "MISMATCH", "missing": "MISSING"}
    for item in result["details"]:
        label = labels.get(item["status"], item["status"].upper())
        suffix = f"  ({item['file']})" if item.get("file") else ""
        print(f"  {label:<8} {item['name']}{suffix}")
    print(f"  mismatch: {result['mismatch_count']} error(s), "
          f"warning: {result['warning_count']} warning(s)")
    if result["diagnostics"]:
        _print_diags_grouped(result["diagnostics"])
    print("  result: OK" if result["ok"] else "  result: MISMATCH")
    return 0 if result["ok"] else int(result.get("exit_code", 1))


# ---------------------------------------------------------------------------
# argparse: lift / check / build / compare / export-ipxact / verify-ipxact
# ---------------------------------------------------------------------------

def build_arg_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog="autointeg",
        description="Folder-driven path-based RTL integration wrapper generator, validator and connection comparison tool.",
    )
    ap.add_argument("--version", action="version", version=f"autointeg {__version__}")
    sub = ap.add_subparsers(dest="command", required=True)

    p = sub.add_parser("lift", help="initialize a project from a pure RTL folder (rtl.f + example design cfgs)")
    p.add_argument("rtl_folder", help="folder containing RTL .v/.sv files")
    p.add_argument("-o", dest="output", default=None, help="project folder to initialize (default: in-place)")
    p.set_defaults(func=cmd_lift)

    p = sub.add_parser("check", help="validate a project folder and optionally gate against a baseline file")
    p.add_argument("config", help="project folder (containing rtl.f and design/)")
    p.add_argument("--baseline", default=None,
                   help="baseline.json file path; exit 1 if connection relations differ")
    p.set_defaults(func=cmd_check)

    p = sub.add_parser("build", help="validate and generate wrappers, filelist, baseline and static report")
    p.add_argument("config", help="project folder (containing rtl.f and design/)")
    p.add_argument("-o", dest="output", default=None, help="output directory (default: <project>/out)")
    p.set_defaults(func=cmd_build)

    p = sub.add_parser("compare", help="compare connection relations between two project folders")
    p.add_argument("project_a", help="first project folder (containing rtl.f and design/)")
    p.add_argument("project_b", help="second project folder (containing rtl.f and design/)")
    p.set_defaults(func=cmd_compare)

    p = sub.add_parser("export-ipxact",
                       help="export IP-XACT 2014/2022 components (wrappers + unique leaf IPs) and optional top-level designs")
    p.add_argument("project", help="project folder (containing rtl.f and design/)")
    p.add_argument("-o", dest="output", default=None,
                   help="output directory (default: <project>/out/ipxact)")
    p.add_argument("--vendor", default="zhangfan.io", help="IP-XACT vendor (default: zhangfan.io)")
    p.add_argument("--library", default="autointeg", help="IP-XACT library (default: autointeg)")
    p.add_argument("--ip-version", dest="ip_version", default="1.0",
                   help="IP-XACT component/design version (default: 1.0)")
    p.add_argument("--ipxact-version", dest="ipxact_version", default="2014",
                   choices=["2014", "2022"],
                   help="IP-XACT schema version to emit: 2014 (default) or 2022")
    p.add_argument("--design", action="store_true",
                   help="also export one IP-XACT 2014/2022 design per top (<top>.design.xml)")
    p.add_argument("--allow-partial", dest="allow_partial", action="store_true",
                   help="with --design: skip unsupported cfg connection expressions instead of "
                        "failing (skipped connections are listed in the summary)")
    p.set_defaults(func=cmd_export_ipxact)

    p = sub.add_parser("verify-ipxact",
                       help="verify IP-XACT 2014/2022 component XML against RTL-derived components (read-only)")
    p.add_argument("project", help="project folder (containing rtl.f and design/)")
    p.add_argument("ipxact_dir",
                   help="IP-XACT XML file or directory (recursively scanned for *.xml; design files are skipped)")
    p.add_argument("--strict", action="store_true",
                   help="treat missing components and parameter mismatches as errors instead of warnings")
    p.set_defaults(func=cmd_verify_ipxact)
    return ap


def main(argv: Optional[list[str]] = None) -> int:
    parser = build_arg_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except BrokenPipeError:
        return 0
    except KeyboardInterrupt:
        print("interrupted", file=sys.stderr)
        return 130
    except Exception as exc:  # unexpected internal failure => exit code 2
        print(f"autointeg internal error: {exc}", file=sys.stderr)
        return 2
