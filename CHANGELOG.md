# Changelog

本项目的显著变更记录在此文件中。格式参考 [Keep a Changelog](https://keepachangelog.com/)，
版本号遵循 [Semantic Versioning](https://semver.org/)。

## [2.2.0] - 2026-12-24

### Added

- 新增 regtools ↔ autointeg 端到端闭环回归（`tests/test_regtools_closure.py` + `tests/fixtures/regtools_ip/`）：固定 regtools main（v1.1.0，commit 4373988）由 `examples/access_kinds.ir.json --bus apb` 生成的 RTL（`access_kinds_apb_rf.v`）、IP-XACT 2014/2022 component（VLNV `zhangfan.io/autointeg/access_kinds_apb_rf/1.0`，含 22 个 model ports、`DW`/`AW` 参数、fileSets 与 memoryMap）及最小 autointeg 工程 `reg_top.u_reg`；验证 2014/2022 导出 Design 的 `componentRef` VLNV 与 regtools XML 一致、wrapper/leaf 端口与参数口径一致，并用 autointeg 导出 wrapper + regtools 原始 component XML 运行 `verify-ipxact` 得到 0 error / 0 warning、`access_kinds_apb_rf` OK；fixture 再生成命令见 `docs/TESTING.md` 与 README。
- IP-XACT 2014/2022 导出与校验：`export-ipxact` 新增 `--ipxact-version 2014|2022`（默认 `2014`，2014 输出与历史版本逐字节一致；同时作用于 Component 与 `--design` Design；2022 输出遵循 IEEE 1685-2022 命名空间与结构，例如 Design 的 `internalPortReference` 使用 `componentInstanceRef` 属性）；`verify-ipxact` 自动识别并接受 2014 与 2022 component XML，目录可混放两种版本；新增 `tests/test_ipxact_2022.py`（7 个测试）。
- Release 流程新增 Python **sdist + wheel** 构建（安装 `build` 并运行 `python -m build`），纳入 GitHub Release 资产、`SHA256SUMS` 与 Gitee 同步列表；wheel 内置 `autointeg/ui/static/*` 静态资源，可直接 `pip install`；`release` job 设置 `timeout-minutes: 360`。

### Changed

- `verify-ipxact` 解析 IP-XACT component 的 vector `left`/`right` 时支持引用本 component 的字面量参数（例如 regtools XML 的 `<left>DW</left>` / `<left>AW</left>`），按参数值解析后再与 RTL 端口范围/位宽比较；未知引用或非字面量参数值仍报 `E_IPXACT_PARSE`。
- Gitee Release 资产自动同步加固：`scripts/sync_gitee_release.py` 单文件上传超时延长到 `7200` 秒、失败最多重试 3 次，上传前后输出 UTC 时间戳/已耗时/文件大小（不打印 token），保持同名资产幂等跳过；`release-build.yml` 先同步 `SHA256SUMS` + wheel + sdist 小文件，再同步大体积 zip / linux tar.gz；User-Agent 更新为 `autointeg-gitee-release-sync/2.2`。
- README 与发布文档更新：Gitee 镜像链接修正为 `https://gitee.com/asouthpark/autointeg`（`sync-gitee.yml` 默认 Gitee 仓库与用户名同步更新为 `asouthpark`）；下载链接/版本示例统一为 `2.2.0`；补充 IP-XACT 2014/2022、wheel/sdist 安装、限制说明（无 busInterfaces/memoryMaps/地址映射、Design 仅顶层、通用端口位宽等）以及基于 `tests/fixtures/regtools_ip` 的闭环示例命令。
- 开源后的 CI/依赖维护：CI 在 Python 3.11 / 3.13 运行完整 `pytest`、CLI `--version/--help` 冒烟并构建 wheel；Dependabot 每周检查 pip 与 GitHub Actions 依赖更新；公开测试套件 140 项全部通过。
- 版本统一升级至 `2.2.0`（`pyproject.toml`、`autointeg.__version__`、README 下载链接与示例、`docs/RELEASE_NOTES.md`、`SECURITY.md` 2.2.x、Issue 模板版本示例）。

## [2.1.0] - 2026-12-24

### Added

- 以 **Apache License 2.0** 开源：新增 `LICENSE`、`NOTICE`、`THIRD_PARTY_NOTICES.md`、`CONTRIBUTING.md`
  （DCO，无 CLA）、`SECURITY.md`、Issue/PR 模板、Dependabot 配置与 `docs/RELEASE_NOTES.md`。
- 新增 IP-XACT 2014 **Component 导出**：`autointeg export-ipxact <project> [-o OUT] [--vendor] [--library] [--ip-version]`
  为生成的 wrapper 与唯一叶子 IP 生成 `<component>.xml`（端口方向/向量、默认常量参数、fileSets），
  默认写到 `<project>/out/ipxact/`；不改默认 `build` 输出、baseline、manifest 与报告；失败零写入。
- 新增 IP-XACT 2014 **Design 导出**：`export-ipxact --design` 为每个顶层生成 `<top>.design.xml`
  （`componentInstances` 与生成的顶层 wrapper 一致，`adHocConnections` 由顶层 wrapper 网表逐 bit 推导，
  支持端口/网线、常量 bit select/slice/`+:`/`-:` part-select 对应的 `partSelect` 与 `1'b0`/`1'b1` 的
  `tiedValue`）；任何不可无损表达的 cfg 连接表达式报告 `E_IPXACT_UNSUPPORTED_EXPR` 并默认 exit 1 零写入；
  `--allow-partial` 可跳过不支持项并在 stdout/结果中列出 skipped。
- 新增 IP-XACT 2014 **Component 一致性校验**：`autointeg verify-ipxact <project> <ipxact_dir_or_xml> [--strict]`
  按 component name 比较外部 IP-XACT 2014 component 与 RTL 派生组件（wrapper + 唯一叶子 IP）的端口
  （名称/方向/位宽/left/right，忽略顺序）与参数（仅字面量）；缺失组件报 `W_IPXACT_MISSING_COMPONENT`，
  端口差异报 `E_IPXACT_MISMATCH`，参数缺失/不一致报 `W_IPXACT_PARAM_MISMATCH`（`--strict` 将两类警告升为
  error）；损坏 XML/结构错误报 `E_IPXACT_PARSE`；design XML 跳过并给 `I_IPXACT_SKIPPED_DESIGN` info；
  只读、零写入。
- 新增 `sync-gitee.yml` 工作流：`main` / tag 推送时同步到 Gitee 镜像（未配置凭据时自动跳过）。
- 新增 Gitee Release 资产自动同步：`release-build.yml` 在创建/更新 GitHub Release 后，配置了 `GITEE_TOKEN` 即通过
  `scripts/sync_gitee_release.py`（纯 Python 标准库，Gitee OpenAPI v5）将 `autointeg-*.zip`、`autointeg-*.tar.gz`
  与 `SHA256SUMS` 幂等上传到 Gitee Release（同名资产跳过，输出文件名/大小/下载 URL，不打印 token；
  默认仓库 `asouthpark/autointeg`，可用 `GITEE_REPO` 覆盖；未配置 token 时自动跳过）。
- `release-build.yml` 支持 `v*` tag 触发，构建 Windows/Linux 可执行包并创建/更新 GitHub Release，
  上传 zip/tar.gz 与 `SHA256SUMS`。
- 源文件统一添加 SPDX 许可头。

### Changed

- README 合并公开仓库与源码仓库内容，补充源码安装、许可、贡献、生成物归属、CI/Release 说明。
- 移除内部工程路径与内部文档，新增面向公开的 `docs/RELEASE_NOTES.md`。
- 测试夹具统一更名为 `legacy_demo`。
- CLI 命令扩展为 6 个：`lift` / `check` / `build` / `compare` / `export-ipxact` / `verify-ipxact`。

## [2.0.4] - 2026

### Added

- 工作台导航新增独立 **连接比较** 页（四页：模块工作台 / 连接总表 / 项目与检查 / 连接比较）：
  - 只比较两个工程目录：目录 A（旧版本/源工程，留空 = 当前工程源目录）与目录 B（新版本/目标工程，相对路径按当前工程解析）。
  - 统一结果表格：类型 / 顶层 / 端点 / 旧值（A）/ 新值（B）/ 说明；支持关键字搜索、按变化类型/顶层筛选、每页 100 条分页。
  - 支持导出完整结果：CSV（UTF-8 BOM）与单文件离线 HTML（无脚本、无外链）。
- “查看改动”专注当前草稿 ↔ 磁盘源目录的保存预览，内含“配置文本改动 / 连接关系变化”两个页签；草稿连接差异复用相同表格格式、筛选分页与导出。
- 统一只读接口：`POST /api/compare-folder`、`POST /api/compare-draft`、`POST /api/compare-export`。

## [2.0.3] - 2026

### Added

- 工作台新增独立的 **连接比较** 入口，始终可用。
- 支持比较 **当前草稿 ↔ 磁盘源目录** 以及 **两个工程目录**（目录 A / 目录 B）。
- 只读接口 `POST /api/compare-folder`；“查看改动”恢复为纯文本 diff 与保存预览。

## [2.0.2] - 2026

### Added

- 工作台“查看改动”弹窗新增 **连接关系变化** 页签（草稿 vs 磁盘源目录）。
- 复用 `compare_snapshots` / `snapshot_from_flat`，与 CLI `compare` 和 `check --baseline` 口径一致。
- 新增 HTTP `POST /api/compare-draft`（token + loopback Host 校验）。

## [2.0.1] - 2026

### Added

- `autointeg compare <目录A> <目录B>`：直接比较两个工程目录的连接关系（端点 bit 驱动表达式 + inout 并接组）。
- 表达式支持标准 Verilog 一元归约运算 `& ~& | ~| ^ ~^ ^~`，共享符号 bit 折叠实现。
- 报告检查页新增按 code 汇总表与跳转锚点；构建日志输出 cfg/RTL 数量、产物变更统计与分组诊断。

### Changed

- 移除内置版本历史（`.autointeg/versions`）与旧版本/时间线比较；`check --baseline` 仅接受 baseline 文件路径。
- 报告聚焦连接关系与错误/warning，`summary.md` 精简为产物与诊断摘要。

## [2.0.0] - 2026

### Added

- 文件夹驱动的路径式项目模型：`rtl.f` + 平铺分散的 `design/**/*.cfg`。
- `autointeg lift / check / build / compare` 命令行与 `autointeg-ui` 本地工作台。
- 按需 pyslang RTL 解析、顶层端口自动推导、output 负载自动推导与 canonical 写回。
- 生成结构化 Verilog-2001 wrapper、`filelist.f`、语义 baseline 与离线静态报告。
- 可执行发布包：Windows x64 / Linux x64 onedir bundle 与脱敏演示工程。
