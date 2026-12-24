# 贡献指南（Contributing）

感谢你关注并愿意改进 `autointeg`。

## 许可与贡献方式

- 本项目采用 **Apache License 2.0**（见 `LICENSE`、`NOTICE`）。
- **不做 CLA**：你无需签署额外的版权转让协议。
- 提交 Pull Request 即表示你同意你的贡献以 **Apache-2.0** 许可随本项目一同发布，并确认你有权提交这些代码。
- 每个 commit 需要带 **DCO 签署**（Developer Certificate of Origin 1.1，<https://developercertificate.org/>）：

  ```bash
  git commit -s -m "your message"
  ```

  这会在 commit message 末尾追加：

  ```text
  Signed-off-by: Your Name <you@example.com>
  ```

  请使用真实姓名和可联系的邮箱；`git config user.name` / `git config user.email` 需提前配置好。

## 开发环境

- 需要 Python **>= 3.11**。
- 运行时仅依赖 `pyslang`，其余全部为 Python 标准库。
- 安装与运行测试：

  ```bash
  python -m venv .venv
  # Windows: .venv\Scripts\activate
  # Linux/macOS: source .venv/bin/activate
  python -m pip install -e ".[dev]"
  python -m pytest -q
  node --check src/autointeg/ui/static/app.js   # 修改前端脚本时需要
  ```

- 可选：安装 Yosys 用于运行 CI 中的 golden 仿真测试。

## 提交前检查

1. `python -m pytest -q` 全部通过。
2. 如修改前端脚本：`node --check src/autointeg/ui/static/app.js` 通过。
3. 如修改生成逻辑：`examples/demo_soc` 的 `check`/`build` 仍为 0 error / 0 warning，且输出保持确定性（LF、无时间戳/绝对路径）。
4. 新增源文件请带 SPDX 文件头：

   ```text
   # SPDX-License-Identifier: Apache-2.0
   # Copyright (c) 2026 Zhangfan
   ```

5. 遵循现有代码风格与设计边界（见 `AGENTS.md`、`docs/DESIGN.md`），不要提交构建产物（`out/`、`dist/`、`dist-release/` 等已在 `.gitignore` 中忽略）。

## Pull Request 说明

- 请在 PR 描述中说明动机、改动内容和验证方式。
- 涉及行为变更时请同步更新 `README.md`、`docs/` 和相关测试。
- 提交者请确保 commit 已 `-s` 签署；未签署的 PR 会被要求补签后再合并。

## 安全问题

请勿通过公开 Issue 报告安全漏洞，流程见 `SECURITY.md`。
