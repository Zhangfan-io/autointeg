# 安全策略（Security Policy）

## 支持的版本

安全修复只针对最新发布版本（当前为 2.0.x）提供。

## 报告漏洞

如果你发现安全问题，**请不要在公开 Issue 中披露细节**。请通过以下任一方式私下报告：

1. 使用 GitHub 仓库的 **Security → Report a vulnerability**（私密漏洞报告 / Security Advisory）：
   <https://github.com/Zhangfan-io/autointeg/security/advisories/new>
2. 如果无法使用 GitHub 私密报告，请通过仓库主页公开的联系方式联系维护者，并在标题中注明 `SECURITY`。

请在报告中尽量包含：

- 受影响的版本或 commit；
- 复现步骤或最小示例工程；
- 影响范围（例如任意文件写、路径穿越、本地 HTTP 服务暴露等）；
- 你的联系方式（可选）。

## 响应流程

- 维护者会在收到报告后尽快确认并评估影响。
- 修复版本发布前，请对漏洞细节保密。
- 修复发布后，会在 Release Notes / 安全公告中致谢报告者（如你同意）。

## 范围说明

`autointeg` 是本地离线工具：工作台只监听 `127.0.0.1`，使用随机 token、loopback Host 校验与 CSP；运行时除本地文件读写外不访问网络。安全报告重点关注但不限于：

- 工作台本地 HTTP 服务的认证/校验绕过、CSRF、任意文件读写；
- 工程配置/RTL 解析导致的路径穿越或越界写入；
- 报告/导出内容注入（HTML/脚本注入）；
- 依赖组件（`pyslang` 等）的上游漏洞。
