# autointeg

面向结构化 Verilog RTL 集成的本地工具：从 `rtl.f` 与分散的路径式 `.cfg` 出发，生成结构 wrapper、`filelist.f`、语义 baseline 和离线报告，并提供本地 Web 工作台。

![version](https://img.shields.io/badge/version-2.0.0-0F766E?style=flat-square)
![python](https://img.shields.io/badge/Python-3.11%2B-1F2937?style=flat-square&logo=python&logoColor=white)
![platform](https://img.shields.io/badge/platform-Linux%20%7C%20Windows-475569?style=flat-square)
![source](https://img.shields.io/badge/source-private-B91C1C?style=flat-square)

> 当前仅公开项目介绍与演示，工具源码未公开。

![autointeg 工作台演示](assets/demo.gif)

## 它解决什么问题

人工维护结构 wrapper 时，常见的问题不是“不会写 Verilog”，而是连接关系分散在脚本、Excel 和大段 wrapper 里：改一个端口要同步多处，output 连接容易和实际负载不一致，生成结果难以复核，也没有可靠的版本对比。

`autointeg` 的做法是把输入收敛成两类文件：

```text
project/
  rtl.f                 # RTL 文件清单，支持 -f / +incdir+ / +define+
  design/               # 路径式 cfg，平铺分散
    top.cfg             # 顶层端口、顶层 wire、顶层边界连接
    uart_ctrl.cfg       # 按 IP module 组织的实例与连接
    ...
  out/                  # wrapper、filelist、baseline、报告
```

工具负责推导层级、校验连接并生成产物，集成工程师只维护配置和顶层边界。结构校验通过不等于功能正确，最终仍由仿真和形式验证把关。

## 主要特性

- **平铺分散 cfg**：`design/` 下按 IP module 分文件，不建层级子目录；不存在 `project.cfg`。
- **路径即层级**：实例路径 `soc_top.u_subsys.u_core.u_sys.u_bus.u_apb_sel_decoder` 自动推导中间 Hierarchy 节点和顶层。
- **块内局部 LHS**：`ip` 块里的 `connect` 左侧只写局部端口名，例如 `connect hsel_ahb1 = ...;`。
- **output 自动推导**：叶子 IP 的 output 不写真实连接，由消费方 RHS 引用或顶层输出映射推导；canonical cfg 中以注释列出推导出的负载。
- **按需解析 RTL**：`ip ... from "rtl/xxx.v"` 显式指定来源，只解析被引用的 RTL 文件，不建立全工程模块目录，不写解析缓存。
- **确定性输出**：wrapper、filelist、baseline 和报告在内存中生成并校验后原子写入；失败构建不改写输出目录。
- **版本与比较**：`check --baseline` 做结构语义门禁；每次构建记录去重版本；`compare` 支持单顶层和多顶层。
- **本地工作台**：三页界面，支持层级树、端口表、行内编辑、output 负载关系、添加实例、封装/展开层级和删除实例/子树；保存前有 diff 与摘要确认，写入前备份。
- **离线报告**：生成概览、检查、层级与模块、信号与连接搜索等纯静态 HTML 页面，除搜索页的本地脚本外无脚本、无外部资源。

## 配置写法

一个实例对应一个 `ip` 块。完整路径写在 `ip` 行和 RHS 引用里，块内 LHS 使用局部端口名：

```cfg
// design/uart_ctrl.cfg（节选）
ip soc_top.u_subsys.u_core.u_sys.u_periph.u_apb_2.u_uart_1 : uart_ctrl
    from "rtl/uart_ctrl.v" {
    connect PCLK = soc_top.u_subsys.u_core.u_sys.u_clk.u_clk.pclk_uart1; // input
    connect PRESETn = soc_top.u_subsys.u_core.u_sys.u_clk.u_clk.presetn_uart1; // input
    connect PADDR = soc_top.u_subsys.u_core.u_sys.u_periph.u_apb_2.u_apb_periph_protect_2.paddr_m7[11:2]; // input [11:2]
    connect nUARTCTS = 1'b0; // input
    connect UARTRXD = soc_top.u_subsys.u_core.u_iomux.u_pinmux.ind_uart1_rxd; // input
    // output UARTINTR -> soc_top.u_subsys.u_core.u_sys.u_irq.u_irq_mux.uart8_int
    // output UARTTXD -> soc_top.u_subsys.u_core.u_iomux.u_pinmux.do_uart8_txd
}
```

约定：

- `connect` 支持位选、切片、拼接、复制和常见的一元/二元运算；方向、位宽、inout 并接在 elaborate 阶段统一检查。
- 顶层端口默认从连接推导：只作源为 input，被驱动为 output，直接并接 inout 端口为 inout。无法判断或存在歧义时，在 `top.cfg` 用 `port` / `wire` 显式声明。
- `from` 中的文件必须位于 `rtl.f` 展开后的文件集合中；只读取指定文件中的指定 module。
- canonical 写回由工作台保存触发，块内方向/位宽与 output 负载注释按当前连接重新生成；解析器忽略注释。

## 使用流程

命令行保持 4 个命令、2 个选项名（`-o` / `--baseline`）：

```bash
autointeg lift    <RTL文件夹> [-o <项目目录>]           # 纯 RTL 文件夹一次性初始化
autointeg check   <项目目录> [--baseline <快照或版本>]  # 结构校验，可选 baseline 门禁
autointeg build   <项目目录> [-o <out>]                # 生成 RTL、filelist、baseline、报告
autointeg compare <项目目录> [from [to]] [-o <dir>]     # 版本或版本与当前工作区比较
autointeg-ui      <项目目录> [--port N] [--no-open]     # 本地配置工作台
```

工作进程只依赖 Python 3.11+ 与 `pyslang`。命令输出保持确定：给定相同输入，`out/` 下的 wrapper、`filelist.f`、`baseline.json` 和报告逐字节一致。

`build` 的典型输出：

```text
out/
  <top>.v                    # 顶层 wrapper
  <top>__h_<path>.v          # 隐式中间层级 wrapper
  filelist.f
  baseline.json
  report.html
  report/                    # 离线静态报告
  .autointeg-manifest.json
```

多顶层项目会在同一个 `out/` 下生成全部 wrapper 和合并 `filelist.f`，根 `report.html` 为总览，各顶层详细报告在 `out/tops/<top>/`。

## 工作台

`autointeg-ui` 仅监听 `127.0.0.1`，带随机 token、Host 校验和 CSP。页面分为三部分：

- **模块工作台**：左侧层级树选择顶层、封装层级或 IP 实例；右侧按 RTL 声明顺序显示端口与位宽。Input 表达式双击后原地变为输入框，顶部提供固定位置的信号引用搜索条。
- **连接总表**：列出全部 `cfg` 连接语句，可直接修改 LHS / RHS；停止输入后自动校验。
- **项目与检查**：查看项目信息、诊断汇总、报告状态与版本信息。

编辑操作（添加 IP 实例、封装新层级、unwrap、删除实例/子树）都写入对应 `design/*.cfg`；写入前备份到 `.autointeg/backups/`，写后重新加载完整项目校验，失败恢复原文件。多顶层共用的 cfg 在保存时保留块格式。

## 演示工程（脱敏）

演示基于一个实际集成工程脱敏生成：顶层、模块名、实例名、端口名和路径均已替换，RTL 替换为等端口 stub，仅保留结构与连接规模。

| 项目 | 数值 |
|---|---:|
| IP 实例 | 123 |
| 中间 Hierarchy 层级 | 20 |
| 生成 wrapper/顶层模块 | 21 |
| 顶层端口 | 136 |
| 端口位总数 | 55,804 bit |
| 规范网络组 | 5,761 |
| cfg 连接语句 | 7,130 |
| check 结果 | 0 errors / 1,210 warnings（均为 `W_UNUSED_OUTPUT`） |

演示工程中保留了多层总线、外设子系统、时钟/复位、DMA、引脚复用等结构特征，以及实际工程常见的未使用 output 告警。

## 适用范围

- 目标输出为 Verilog-2001 结构 wrapper；不执行行为仿真、形式等价、时序、CDC 或功耗检查。
- `autointeg` 处理结构集成正确性和版本一致性；功能正确性仍由仿真与形式验证工具判定。
- 运行时无网络依赖、无数据库、无持久化模块解析缓存。
- 当前源码未公开；本仓库仅包含介绍页面与演示资源，问题和使用反馈可以通过 Issues 提交。
