# 发布说明（Release Notes）

本文件汇总公开版本的发布信息与下载方式。完整历史变更见 `CHANGELOG.md`。

## 最新版本：2.0.4

发布页：<https://github.com/Zhangfan-io/autointeg/releases/latest>

| 平台 | 文件 | 说明 |
|---|---|---|
| Windows x64 | `autointeg-2.0.4-win-x64.zip` | 解压即用 |
| Linux x64 | `autointeg-2.0.4-linux-x64.tar.gz` | `tar -xzf` 解压 |
| 演示工程（脱敏） | `soc_demo.zip` | 示例项目，供快速试用 |

每个平台的 Release 资产同时提供 `SHA256SUMS` 校验文件；下载后可校验归档完整性：

```bash
sha256sum -c SHA256SUMS
```

可执行程序压缩包内包含 `autointeg-ui`（本地工作台）与 `autointeg`（命令行），二者共用同目录下的
`_internal/`，移动时保持相对位置不变。解压后可直接运行：

```bash
autointeg-ui.exe soc_demo      # Windows
./autointeg-ui soc_demo        # Linux
```

## 2.0.4 要点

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
  执行冒烟测试，并创建或更新对应的 GitHub Release，上传 zip / tar.gz 与 `SHA256SUMS`。
- 也可以手动触发该工作流（`workflow_dispatch`）仅构建并下载 CI 产物。
- 设定了 Gitee 凭据时，`.github/workflows/sync-gitee.yml` 会在 `main` 和 tag 推送后把仓库同步到 Gitee 镜像。
