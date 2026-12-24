# AGENTS.md — autointeg (2.0)

## What this tool is

`autointeg` converts a **folder-driven, path-based integration project** (`rtl.f` + flat distributed `design/*.cfg`) into deterministic structural RTL implementations, `filelist.f`, semantic baseline, offline static report, and compares connection relations between two project folders. Public CLI surface is six commands (`lift`, `check`, `build`, `compare`, `export-ipxact`, `verify-ipxact`); the first four keep the original option surface (`-o`, `--baseline`), `export-ipxact` adds `--vendor`, `--library`, `--ip-version`, `--design`, `--allow-partial` (plus `-o`), and `verify-ipxact` adds `--strict`.

Only one source format exists. There is NO legacy flat cfg compatibility, NO `project.cfg`, NO old `unit "path"` module cfg format, NO legacy wrapper lift/scan anymore, and NO persistent module catalog/cache.

## Project model rules (2.0)

- Project folder:
  - `rtl.f` is mandatory. Missing `rtl.f` is a hard error; never scan a directory as fallback.
  - `design/*.cfg` are path-scoped fragments merged in deterministic file order (flat: one cfg per IP module type + `top.cfg`; multi-top uses `<top>__<module>.cfg` / `<top>__top.cfg`; no hierarchy subdirectories by default).
  - No `project.cfg`; no cache under `.autointeg` other than build-state/backups; no automatic version history.
- Terminology: **IP 模块** (RTL module from `rtl.f`), **Hierarchy 节点** (implicit path prefixes such as `top.u_subsys`) and **顶层** (first path segment).
- `rtl.f` syntax: relative paths, nested `-f`, `+incdir+`, `+define+`; duplicate paths deduplicated. Only parse filelist text initially.
- Lazy RTL resolution:
  - `ip <full.path> : <module> [(params)] from "<rtl-file>" { ... }` or `;`
  - `from` file must be in expanded `rtl.f`; only that file is parsed with pyslang and only the named IP module is extracted; parsed once per in-process project, never persisted.
  - Unreferenced RTL files listed in `rtl.f` are never opened (they may even contain syntax errors).
  - Same module name from two different referenced files is `E_DUP_IP_MODULE`.
- cfg grammar:
  - `ip <full.path> : <module> [(params)] from "<rtl-file>" { connect <local_port> = <expr>; ... }`
  - **Inside an ip block, `connect` LHS is only the local port name/select** (`connect hclk = ...;`, `connect pstrb[3:0] = ...;`). Writing a hierarchy prefix on the local LHS is `E_CFG_SYNTAX`.
  - RHS is an explicit top-rooted expression: `top.signal`, `top.wrap.u1.port`, constants/operators.
  - Top-level `connect <top.signal> = <expr>;` is only for top boundary sink mappings (top outputs / top wires / direct inout aliases); top-level LHS stays full `top.signal`.
  - Optional `port <top.signal> input|output|inout [msb:lsb];` and `wire <top.signal> [msb:lsb];`.
  - Top signals default-inferred from connections: source-only -> input, sink-only -> output, direct inout alias -> inout. Mixed/ambiguous/width unresolved -> `E_TOP_SIGNAL_AMBIGUOUS`.
  - **Leaf IP outputs are not written as connections.** They are derived from RHS references in consumer inputs or top sink lines; unused outputs emit `W_UNUSED_OUTPUT`. Canonical writer emits the output ports and derived loads as `// output <port> [range] -> <target>` comments inside the ip block.
  - Connected input/inout lines canonically carry a trailing direction/width comment (`// input`, `// input [7:0]`, `// inout [7:0]`); comments are ignored by the parser.
  - `naming full|shortest;` global generation naming policy in cfg fragments; baselines ignore wrapper-local naming.
  - Expression support is a structural subset of Verilog: path refs, bit index/constant slice/constant indexed part-select (`+:`/`-:`), concatenation/replication with constant count, literals, `~`, `!`, unary reductions `& ~& | ~| ^ ~^ ^~`, bitwise `& | ^ ~^ ^~`, constant arithmetic/comparison/shift and constant-condition ternary. Dynamic arithmetic/comparison (`a + b`, `a == b` on nets), dynamic part-select, dynamic shift amount and dynamic replication count are rejected with `E_UNSUPPORTED_EXPR` / `E_WIDTH_UNRESOLVED`. No HDL parameter propagation: cfg expressions are authoritative and port widths come from RTL/cfg declarations.
  - Symbolic bit terms and unary reductions use the shared helpers in `analysis/bit_terms.py`; new operators must be added there / `ir/expr.py` once, not duplicated as separate if/else evaluators.
- No intermediate Hierarchy cfg files are generated; hierarchy tree is derived from full instance paths.
- Compilation to internal flat `ConfigModel` is an engine detail only; never write/serialize flat cfg to disk or expose it as an accepted source format.

## Canonical writer / UI save rules

- `ProjectSession` keeps authoritative cfg files; UI draft is a flat-style projection only for the active top.
- Canonical rendering groups connections by LHS IP instance into blocks, strips hierarchy from LHS, writes RHS top-rooted full paths, and emits output comments from all active-top connections.
- Default flat distribution: `design/top.cfg` + one cfg per IP module; preserve existing owner-file placement on save/edit operations. Never create hierarchy subdirectories; prune files when empty.
- UI `+ 添加实例` appends a new ip block (with output comments) into that module's flat cfg; `encapsulate`/`unwrap` rewrite paths/references and flatten output back to blocks; `delete` removes real IP declarations/connections and empty cfg files (never leaves an orphan cfg as a top).
- Save digest gate, backups under `.autointeg/backups/`, external-change 409, failed-write rollback unchanged.

## Build/check/compare output rules

- Internal wrapper module names for intermediate implicit hierarchy nodes are deterministic (`<top>__h_<segments>`), top wrapper is `<top>`; collisions with IP modules or other wrappers are errors.
- Single top: `out/<wrappers>.v`, `filelist.f`, `baseline.json`, `report.html`, `report/*`, `.autointeg-manifest.json`.
- Multi-top: all wrappers in `out/`, combined `filelist.f`, baseline bundle schema `autointeg.multitop-baseline/1`, root overview `out/report.html` + per-top reports under `out/tops/<top>/`. Per-top wrapper `.v` links point `../../../../<wrapper>.v`.
- `filelist.f` includes all RTL files from `rtl.f` plus generated wrapper files.
- Baseline/check/compare are connection-relation based: per sink endpoint (leaf input / top output bit) driver expression plus inout groups; module names, params, hierarchy grouping and cfg/wrapper text are ignored. `--baseline` accepts a baseline JSON file path only. `autointeg compare <dir_a> <dir_b>` compares two project folders directly (exit 0 EQUIVALENT, exit 1 DIFFERENT or invalid project). No version IDs/history directory; hierarchy additions appear naturally as changed connection endpoints (no separate hierarchy-diff model).
- Build is transactional in memory then atomic write-if-changed; failed build leaves `out/` and `.autointeg/build-state.json` untouched; tracked-file manifest cleanup only removes previously tracked outputs. Build stdout reports cfg/RTL counts, generated wrappers, file change counts, and grouped diagnostics; report focuses on connection relations plus errors/warnings (`report/checks.html` has a code summary; `summary.md` is a concise lookup summary, not AI/CI instructions).
- `project_content_sha256(project_dir)` hashes `rtl.f` + all `design/**/*.cfg`; `service.report_status` compares this + manifest hash + report hash against build-state (never mtime).
- `project_fingerprint` covers configs, `rtl.f`, RTL files, filelists, defines, incdirs (diagnostic/tooling aid).

## CLI / launcher

```
autointeg lift          <rtl_folder> [-o <project_dir>]
autointeg check         <project_dir> [--baseline <ref>]
autointeg build         <project_dir> [-o <out>]
autointeg compare       <project_a> <project_b>
autointeg export-ipxact <project_dir> [-o <out_dir>] [--vendor V] [--library L] [--ip-version V] [--ipxact-version 2014|2022] [--design] [--allow-partial]
autointeg verify-ipxact <project_dir> <ipxact_dir_or_xml> [--strict]
autointeg-ui <project_dir-or-pure-rtl-folder> [--port N] [--no-open]
```

- `export-ipxact`: IP-XACT 2014 Component export for every generated wrapper plus unique leaf IP modules; writes `<project>/out/ipxact/<component>.xml` or `-o <out_dir>`; no impact on build outputs/baseline/manifest/report; errors (including `E_IPXACT_WIDTH_UNRESOLVED`) write nothing.
- `export-ipxact --ipxact-version 2014|2022` selects the schema namespace (default `2014`, whose output is byte-identical to the pre-2022 baseline); `2022` emits IEEE 1685-2022 XML for both components and designs (design `internalPortReference` uses `componentInstanceRef`); invalid CLI values exit 2 via argparse (`E_IPXACT_VERSION` from the service API).
- `export-ipxact --design` additionally writes `<top>.design.xml` per top: `componentInstances` are the direct children of the generated top wrapper (leaf or hierarchy-wrapper component refs), and `adHocConnections` are derived bit-accurately from the top wrapper netlist (port/wire + constant bit-select/slice/part-select + 1'b0/1'b1 `tiedValue`). Any other cfg connection expression is `E_IPXACT_UNSUPPORTED_EXPR` (fail-fast, zero writes); `--allow-partial` (requires `--design`) skips unsupported connections and reports them as `skipped`. Direct-child non-default parameter overrides are `E_IPXACT_UNSUPPORTED_PARAM`. Nested wrapper internals are not exported as separate designs.
- `verify-ipxact` (read-only): loads `collect_components` (wrappers + unique leaf IPs) and compares against external IP-XACT 2014/2022 component XML (auto-detected by namespace; directories may mix both versions; design XML skipped with `I_IPXACT_SKIPPED_DESIGN`) from a file or recursively scanned directory. Matches by component name, ports by name (order ignored), parameters by literal value (non-literal IP-XACT values skipped). Codes: `E_IPXACT_PARSE` (malformed XML/component), `W_IPXACT_MISSING_COMPONENT` (missing RTL component; `--strict` promotes to error), `E_IPXACT_MISMATCH` (missing/extra port, direction, width/left/right), `W_IPXACT_PARAM_MISMATCH` (missing/value mismatch; `--strict` promotes to error; code unchanged). Exit 0 no errors / 1 errors or invalid project / 2 usage; never writes files.

- `lift` is the explicit one-time initializer for pure RTL folders: scans `.v/.sv`, writes `rtl.f` + example `design/<root>_top.cfg` using ip blocks/local LHS/output comments. It refuses to overwrite existing `rtl.f`/`design/`. Parse-all only occurs here; no index/cache persisted.
- `autointeg-ui` initializes only a completely uninitialized folder (no `rtl.f`, no `design/`); if one exists without the other, hard error (no scanning fallback).
- `check/build/compare` accept only project directories.

## UI / HTTP rules

- Static frontend remains four pages: 模块工作台 / 连接总表 / 项目与检查 / 连接比较; preserve inline editing, sticky signalBar, native copy, output relation modal on dblclick only, diff/save digest gate, report card/pill.
- HTTP allowlist POST: `/api/validate`, `/api/compare-draft`, `/api/compare-folder`, `/api/compare-export`, `/api/save`, `/api/build`, `/api/open-report`, `/api/add-instance`, `/api/hierarchy-op`, `/api/open-module`; GET `/api/project`, `/api/endpoints`, `/api/modules`. All require token+loopback Host; CSP/no-store/nosniff/DENY; static whitelist app.js/app.css/index. No report route; `open-report` opens only fixed `<project>/out/report.html` and accepts no params.
- Connection compare in UI (no duplicate draft-vs-source outside 查看改动):
  - 侧栏第 4 页 `连接比较` (`view-compare`, `data-view="compare"`) 只比较**两个工程目录**：`#compareDirA`/`#compareDirB` (A empty = current source dir, relative paths resolved against current project) → `POST /api/compare-folder` → `ProjectSession.compare_external_dirs` → `service.compare_projects`. Result uses unified normalized shape (`status`, `summary{counts}`, `tops`, `changes[{top,kind,endpoint,message,old,new}]`) rendered as the shared `diff-table` with search/kind/top filters and 100-row pagination. Export buttons download full CSV (`/api/compare-export` scope folder format csv) or standalone offline HTML (format html), generated from the same rows (`limit=None`).
  - `查看改动` (`#btnDiff`) remains draft vs disk source save preview (disabled without changes): two tabs `配置文本改动` (unified text diff) and `连接关系变化` (`POST /api/compare-draft` → `draft_connection_diff`, same normalized result/table format, search/kind/pagination, export CSV/HTML with scope draft). Invalid drafts show diagnostics; disk_changed raises 409; responses stale-guarded by request sequence/revision.
  - `ProjectSession.export_connection_diff` renders CSV (UTF-8 BOM, columns 顶层/变化类型/端点/旧值(A/源目录)/新值(B/当前草稿)/说明) and self-contained offline HTML (inline CSS only, no scripts/external assets) for both scopes. HTTP `/api/compare-export` requires token+loopback Host; invalid format/scope or invalid project → 400. `docs/TESTING.md` updated accordingly.
- UI validation diagnostics map to row targets; save digest mandatory; invalid/mismatch/external-change -> 409/400 zero writes/backups.

## Development constraints

- Runtime dependency only `pyslang`; stdlib otherwise. No git dependency, no server DB, no external network at runtime.
- Keep deterministic outputs (LF, relative POSIX paths, no timestamps/absolute paths in `out/`).
- Do not reintroduce flat cfg compatibility, `project.cfg`, persistent RTL/module caches, auto directory scanning fallback, or old module cfg syntax.
- Static report remains offline/read-only: no forms except signals page search, no scripts except signals page local `search.js`/`search-data.js`, no inline `style=`, no external assets. Multi-top root report links per-top reports only.
- Before finalizing run `python -m pytest -q`, `node --check src/autointeg/ui/static/app.js`, and keep README/docs/TESTING/CHANGELOG aligned.
