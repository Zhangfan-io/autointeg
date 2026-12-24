# Third-Party Notices

`autointeg` itself is licensed under the Apache License, Version 2.0 (see `LICENSE`).
The project depends on and/or bundles the following third-party software. Their
licenses apply to those components, not to the `autointeg` source code. This file
is a summary; the authoritative license texts are distributed with each component
and in its upstream repository.

## Runtime dependencies

### pyslang / slang

- Component: `pyslang` (Python bindings) and the bundled `slang` SystemVerilog
  compiler library.
- Used by: `autointeg` at runtime to parse RTL modules, ports and parameters.
- License: MIT License.
- Copyright: Copyright (c) 2015-2026 Michael Popoloski.
- Upstream: <https://github.com/MikePopoloski/slang>

```
Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in
all copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN
THE SOFTWARE.
```

The prebuilt `pyslang` wheels may statically link additional third-party
libraries used by `slang` (for example `fmt`). See the `slang` repository and
the wheel's license metadata for their notices; those components are likewise
distributed under permissive licenses (MIT/BSD/Apache-2.0 style).

## Standalone release builds (packaging tools and bundled runtime)

The prebuilt Windows/Linux executables published on the Releases page are
produced with PyInstaller. The standalone bundle contains the `autointeg`
Python package, the Python interpreter and `pyslang`.

### Python

- Component: CPython runtime bundled into the standalone executables.
- License: Python Software Foundation License Version 2 (PSF-2.0).
- Copyright: Copyright (c) 2001-2026 Python Software Foundation. All rights reserved.
- Upstream: <https://docs.python.org/3/license.html>

### PyInstaller

- Component: PyInstaller (build-time packaging tool; its bootloader is embedded
  in the standalone executables).
- License: GNU General Public License v2.0 or later with a special exception
  that permits bootloading and distributing bundled applications under any
  license, including proprietary and non-GPL licenses.
- Copyright: Copyright (c) 2010-2026 PyInstaller Development Team.
- Upstream: <https://pyinstaller.org/en/stable/license.html>
- Note: PyInstaller is only used to build the release archives; it is not a
  dependency of the `autointeg` Python package.

PyInstaller's build-time helpers (for example `pyinstaller-hooks-contrib`,
`altgraph`, `pefile`, `pywin32-ctypes`) are used only on the release build
machines and are not part of the `autointeg` source distribution.

## Development-only dependencies

### pytest

- Component: pytest (test runner, optional `dev` extra).
- License: MIT License.
- Copyright: Copyright (c) 2004 Holger Krekel and others.
- Upstream: <https://github.com/pytest-dev/pytest>
- Not distributed with `autointeg`; installed only for running the test suite.

### Yosys (CI only)

- Component: Yosys (used by CI to run an independent golden-simulation oracle
  for generated wrapper tests).
- License: ISC License.
- Upstream: <https://github.com/YosysHQ/yosys>
- Not distributed with `autointeg` and not required at runtime.
