# 发布说明（Release Notes）

本文件汇总公开版本的发布信息与下载方式。完整历史变更见 `CHANGELOG.md`。

## 最新版本：2.2.0

发布页：<https://github.com/Zhangfan-io/autointeg/releases/latest>

| 平台 | 文件 | 说明 |
|---|---|---|
| Windows x64 | `autointeg-2.2.0-win-x64.zip` | 解压即用 |
| Linux x64 | `autointeg-2.2.0-linux-x64.tar.gz` | `tar -xzf` 解压 |
| Python 包 | `autointeg-2.2.0.tar.gz`（sdist） / `autointeg-2.2.0-py3-none-any.whl`（wheel） | `pip install autointeg-2.2.0-py3-none-any.whl`（或 `pip install autointeg-2.2.0.tar.gz`）；wheel 内置工作台 `autointeg/ui/static/*` 静态资源 |
| 演示工程（脱敏） | `soc_demo.zip` | 示例项目，供快速试用 |

每个平台的 Release 资产同时提供 `SHA256SUMS` 校验文件（覆盖 zip / tar.gz / wheel / sdist）；下载后可校验归档完整性：

```bash
sha256sum -c SHA256SUMS
```

可执行程序压缩包内包含 `autointeg-ui`（本地工作台）与 `autointeg`（命令行），二者共用同目录下的
`_internal/`，移动时保持相对位置不变。解压后可直接运行：

```bash
autointeg-ui.exe soc_demo      # Windows
./autointeg-ui soc_demo        # Linux
```

## 2.2.0 要点

- **IP-XACT 2014/2022 导出与校验**：`export-ipxact` 新增 `--ipxact-version 2014|2022`（默认 2014，输出与历史版本逐字节一致；同时作用于 Component 与 `--design` Design；2022 使用 IEEE 1685-2022 命名空间，Design 的 `internalPortReference` 使用 `componentInstanceRef` 属性）；`verify-ipxact` 自动识别并接受 2014 与 2022 component XML，目录可混放两种版本；支持 regtools 风格的字面量参数向量范围（如 `<left>DW</left>` / `<left>AW</left>`，按 component `<parameters>` 解析后比较）。端口位宽按任意 `[left:right]` 通用处理，不假设 32-bit；当前只校验 component 端口/参数，不生成或校验 busInterfaces、memoryMaps/addressBlock/register 或地址映射，Design 仅导出顶层自身。
- **regtools 端到端闭环**：新增 `tests/test_regtools_closure.py` 与 `tests/fixtures/regtools_ip/`（固定 regtools main v1.1.0 / commit 4373988 的 32-bit APB 寄存器文件生成物：`access_kinds_apb_rf` RTL、2014/2022 component XML、最小 `reg_top` 工程）；验证 2014/2022 导出 Design 的 `componentRef` VLNV 与端口/参数口径一致，以及 autointeg wrapper + regtools 原始 component XML 的 `verify-ipxact` 闭环为 0 error / 0 warning（`access_kinds_apb_rf` OK）。fixture 再生成命令见 `docs/TESTING.md`，README 提供基于该 fixture 的简短闭环示例。
- **Gitee Release 大文件同步加固**：单文件上传超时延长到 2 小时、失败最多重试 3 次并输出 UTC 时间戳/耗时/文件大小；Release 同时构建 Python sdist + wheel 并纳入 GitHub Release、`SHA256SUMS` 与 Gitee 同步；Gitee 同步先传 `SHA256SUMS` + wheel + sdist，再传体积较大的 zip / linux tar.gz；已存在的同名资产自动跳过（幂等）。
- **文档与发布准备**：版本统一为 `2.2.0`（下载文件名 `autointeg-2.2.0-win-x64.zip` / `autointeg-2.2.0-linux-x64.tar.gz` / `autointeg-2.2.0.tar.gz` / `autointeg-2.2.0-py3-none-any.whl`）；README 中的 Gitee 镜像链接更新为 <https://gitee.com/asouthpark/autointeg>；开源后 CI（Python 3.11 / 3.13）与 Dependabot 依赖更新保持启用；完整测试 140 passed。

## 2.1.0 要点（历史版本）

- **开源**：项目以 **Apache License 2.0** 发布，新增 `LICENSE`、`NOTICE`、`THIRD_PARTY_NOTICES.md`、
  `CONTRIBUTING.md`（DCO，无 CLA）、`SECURITY.md` 与 `CHANGELOG.md`。
- **IP-XACT 2014 Component 导出**：`autointeg export-ipxact <project> [-o OUT] [--vendor] [--library] [--ip-version]`
  为生成的 wrapper 与唯一叶子 IP 生成 `<component>.xml`（端口方向/向量、默认常量参数、fileSets），
  默认输出到 `<project>/out/ipxact/`。
- **IP-XACT 2014 Design 导出**：`export-ipxact --design` 为每个顶层额外生成 `<top>.design.xml`
  （`componentInstances` 与生成的顶层 wrapper 一致，`adHocConnections` 支持端口/网线、常量
  bit select/slice/part-select 的 `partSelect` 与 `1'b0`/`1'b1` 的 `tiedValue`）；不可无损表达的
  cfg 连接表达式默认报 `E_IPXACT_UNSUPPORTED_EXPR` 并 exit 1 零写入，`--allow-partial` 可跳过并在
  stdout/结果中列出 skipped。
- **IP-XACT 2014 Component 一致性校验**：`autointeg verify-ipxact <project> <ipxact_dir_or_xml> [--strict]`
  按 component name 比较外部 IP-XACT 2014 component 与 RTL 派生组件（wrapper + 唯一叶子 IP）的端口
  （名称/方向/位宽/left/right，忽略顺序）与参数（仅字面量）；缺失组件报 `W_IPXACT_MISSING_COMPONENT`，
  端口差异报 `E_IPXACT_MISMATCH`，参数缺失/不一致报 `W_IPXACT_PARAM_MISMATCH`（`--strict` 升为 error），
  损坏 XML/结构错误报 `E_IPXACT_PARSE`，design XML 跳过并给 `I_IPXACT_SKIPPED_DESIGN` info；只读、零写入。
- CLI 共 6 个命令：`lift` / `check` / `build` / `compare` / `export-ipxact` / `verify-ipxact`。

## 2.0.4 要点（历史版本）

- 工作台新增独立“连接比较”页（四页：模块工作台 / 连接总表 / 项目与检查 / 连接比较）：
  - 只比较两个工程目录（目录 A 为旧版本/源工程，留空 = 当前工程源目录；目录 B 为新版本/目标工程）。
  - 统一结果表格（类型 / 顶层 / 端点 / 旧值 / 新值 / 说明），支持搜索、按类型/顶层筛选与分页。
  - 支持导出完整 CSV（UTF-8 BOM）与单文件离线 HTML（无脚本、无外链）。
- “查看改动”专注当前草稿 ↔ 磁盘源目录的保存预览，内含“配置文本改动 / 连接关系变化”两个页签。
- 统一只读接口：`POST /api/compare-folder`、`POST /api/compare-draft`、`POST /api/compare-export`。

## 示例工程

- `soc_demo.zip` 为脱敏后的展示工程：顶层、模块、实例、端口与路径均已替换，RTL 为等端口 stub，仅保留结构层次与连接规模。
- 源码仓库自带合成回归工程 `examples/demo_soc`（6 个 IP 实例、2 个隐式中间层级、28 个顶层端口、40 条连接，`check` 为 0 error / 0 warning），可直接用于本地验证：

  ```bash
  autointeg check examples/demo_soc
  autointeg build examples/demo_soc -o examples/demo_soc/out
  ```

## 发布流程

- 推送形如 `v*` 的 tag 会触发 `.github/workflows/release-build.yml`，在 Windows / Linux 上构建可执行包、
  执行冒烟测试，并在 `release` job（`timeout-minutes: 360`）中运行 `python -m build` 构建 Python sdist + wheel，
  随后创建或更新对应的 GitHub Release，上传 zip / tar.gz / wheel / sdist 与 `SHA256SUMS`。
- 也可以手动触发该工作流（`workflow_dispatch`）仅构建并下载 CI 产物。
- 设定了 Gitee 凭据时，`.github/workflows/sync-gitee.yml` 会在 `main` 和 tag 推送后把仓库同步到 Gitee 镜像。
- 配置 `GITEE_TOKEN` 后，`release-build.yml` 还会通过 `scripts/sync_gitee_release.py` 将 Release 资产同步到 Gitee Release（默认仓库 `asouthpark/autointeg`，可用 `GITEE_REPO` 覆盖）：先上传 `SHA256SUMS`、wheel、sdist 等小文件（秒级），再上传大体积 `autointeg-*.zip` 与 `autointeg-*-linux-x64.tar.gz`（慢链路可能需要 10 分钟以上；单文件超时 2 小时、失败最多重试 3 次并打印时间戳/耗时/文件大小）；已存在的同名资产自动跳过（幂等），可重复运行。
