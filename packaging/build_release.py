# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Zhangfan
"""Build release bundles for the packaged CLI and local workbench.

Runs PyInstaller with ``packaging/autointeg.spec``, copies the bootloader to
``autointeg-ui`` so both entry points share one ``_internal`` directory, and
writes a versioned archive under ``--out-dir``.
"""
from __future__ import annotations

import argparse
import os
import platform
import re
import shutil
import stat
import sys
import tarfile
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
VERSION_RE = re.compile(r'^version\s*=\s*"([^"]+)"', re.MULTILINE)


def project_version() -> str:
    text = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    match = VERSION_RE.search(text)
    if not match:
        raise SystemExit("cannot determine version from pyproject.toml")
    return match.group(1)


def platform_tag() -> str:
    machine = platform.machine().lower()
    arch = "x64" if machine in {"amd64", "x86_64"} else machine
    if sys.platform == "win32":
        return f"win-{arch}"
    if sys.platform.startswith("linux"):
        return f"linux-{arch}"
    if sys.platform == "darwin":
        return f"macos-{arch}"
    return f"{sys.platform}-{arch}"


def add_executable_bit(path: Path) -> None:
    mode = path.stat().st_mode
    path.chmod(mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


def make_archive(source_dir: Path, archive_path: Path) -> None:
    archive_path.parent.mkdir(parents=True, exist_ok=True)
    if archive_path.suffix == ".zip":
        with zipfile.ZipFile(archive_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
            for path in sorted(source_dir.rglob("*")):
                arcname = path.relative_to(source_dir.parent).as_posix()
                if path.is_dir():
                    zf.writestr(arcname + "/", b"")
                else:
                    zf.write(path, arcname)
    else:
        with tarfile.open(archive_path, "w:gz", compresslevel=9) as tf:
            tf.add(source_dir, arcname=source_dir.name)


def build(out_dir: Path, keep_work: bool = False) -> Path:
    version = project_version()
    tag = platform_tag()
    bundle_name = f"autointeg-{version}-{tag}"
    exe_suffix = ".exe" if sys.platform == "win32" else ""

    out_dir = out_dir.resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(prefix="autointeg-pyi-") as tmp:
        tmp_path = Path(tmp)
        dist_dir = tmp_path / "dist"
        work_dir = tmp_path / "work"
        cmd = [
            sys.executable, "-m", "PyInstaller",
            "--noconfirm", "--clean",
            "--distpath", str(dist_dir),
            "--workpath", str(work_dir),
            str(ROOT / "packaging" / "autointeg.spec"),
        ]
        print("running:", " ".join(cmd), flush=True)
        import subprocess
        subprocess.run(cmd, cwd=str(ROOT), check=True)

        built_dir = dist_dir / "autointeg"
        if not built_dir.is_dir():
            raise SystemExit(f"PyInstaller output missing: {built_dir}")

        cli_exe = built_dir / f"autointeg{exe_suffix}"
        ui_exe = built_dir / f"autointeg-ui{exe_suffix}"
        if not cli_exe.is_file():
            raise SystemExit(f"CLI executable missing: {cli_exe}")
        shutil.copy2(cli_exe, ui_exe)
        if sys.platform != "win32":
            add_executable_bit(cli_exe)
            add_executable_bit(ui_exe)
        (built_dir / "README.txt").write_text(
            f"autointeg {version} ({tag})\n"
            "\n"
            f"Run the workbench:  autointeg-ui{exe_suffix} <project-or-rtl-folder>\n"
            f"Run the CLI:       autointeg{exe_suffix} --help\n"
            "\n"
            "Keep the executable and the _internal directory together.\n",
            encoding="utf-8",
        )

        staged = tmp_path / "stage" / bundle_name
        if staged.exists():
            shutil.rmtree(staged)
        shutil.copytree(built_dir, staged)

        suffix = ".zip" if sys.platform == "win32" else ".tar.gz"
        archive = out_dir / f"{bundle_name}{suffix}"
        if archive.exists():
            archive.unlink()
        make_archive(staged, archive)
        print(f"archive: {archive} ({archive.stat().st_size} bytes)", flush=True)
        if keep_work:
            kept = out_dir / "unpacked" / bundle_name
            if kept.exists():
                shutil.rmtree(kept)
            shutil.copytree(built_dir, kept)
            print(f"unpacked: {kept}", flush=True)
        return archive


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out-dir", default=str(ROOT / "dist-release"))
    parser.add_argument("--keep-work", action="store_true")
    args = parser.parse_args(argv)
    build(Path(args.out_dir), keep_work=args.keep_work)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
