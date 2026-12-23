<h1 align="center">autointeg</h1>

<p align="center">
  面向结构化 Verilog RTL 集成的路径式配置、校验与 wrapper 生成工具
</p>

<p align="center">
  <img alt="version" src="https://img.shields.io/badge/version-2.0.0-0F766E?style=flat-square">
  <img alt="Python" src="https://img.shields.io/badge/Python-3.11%2B-1F2937?style=flat-square&logo=python&logoColor=white">
  <img alt="platform" src="https://img.shields.io/badge/platform-Linux%20%7C%20Windows-475569?style=flat-square">
</p>

<p align="center">
  <img src="assets/demo.gif" alt="autointeg 工作台演示：行内编辑、Output 负载、连接总表与封装新层级" width="100%">
</p>

每个 IP 负责人维护自己的 `design/<module>.cfg`，工具读取 `rtl.f` 和这些配置，推导层级、检查连接，生成结构 wrapper、`filelist.f`、语义 baseline 与离线 HTML 报告。

集成不再由一个人把全芯片连接从端口表抄进 wrapper。改动落在对应 IP 的 cfg 里，review 看局部 diff 和报告就够了。

## 为什么拆成多个 cfg

人工维护 wrapper 时，真正麻烦的是改动的定位和同步：IP 改端口，集成侧要在大段 Verilog 里找实例、改连接、同步顶层端口映射；线上的连接又和 wrapper 文本混在一起，review 很难一眼看清这次动了哪个接口。

`autointeg` 把连接拆回 IP 侧：

- `design/` 下按 IP 模块平铺存放 cfg，每个 IP 负责人改自己的文件；
- `ip` 行写完整实例路径，路径前缀自动推导中间层级和顶层，不需要单独的层级 cfg；
- 块内 `connect` 左侧只写局部端口名，RHS 是完整路径或表达式；
- 叶子 IP 的 output 不写连接，由引用它的 RHS 或顶层输出映射反推，canonical cfg 里用注释列出负载，不会和实际连接脱节。

## 谁维护什么

| 角色 | 负责内容 |
|---|---|
| IP 负责人 | 自己的 `design/<module>.cfg`：实例声明、参数、input/inout 连接；只提交本模块改动 |
| 顶层负责人 | `top.cfg`：顶层端口、顶层 wire、边界连接；处理跨模块接口冲突 |
| Reviewer | 单个 IP cfg 的 diff、baseline/compare 结果与离线报告，不需要逐行读生成的 wrapper |

## 配置怎么写

项目只需要 `rtl.f` 和 `design/*.cfg`：

```text
project/
  rtl.f                 # RTL 文件清单，支持 -f / +incdir+ / +define+
  design/
    top.cfg             # 顶层端口、wire、顶层边界连接
    uart_ctrl.cfg       # 一个 IP 模块一个 cfg
    apb_sel_decoder.cfg
    ...
  out/                  # 生成的 wrapper、filelist、baseline、报告
```

以 `uart_ctrl` 为例：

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

几条约定：

- `from` 文件必须出现在 `rtl.f` 展开后的清单中。工具只解析被引用的文件里指定的 module，不扫描未引用的 RTL，也不保存模块缓存。
- 表达式支持位选、切片、拼接、复制和常见的一元/二元运算。
- 顶层端口默认从连接推导；无法确定方向或位宽时，在 `top.cfg` 用 `port` / `wire` 显式声明。
- 解析失败、方向/位宽不匹配、多驱动等会报错；未使用的 output 报 `W_UNUSED_OUTPUT` warning，不阻断生成。

## 改动和 review

- 改一个 IP 的连接只会改写对应的 `design/<module>.cfg`，其他 IP 文件保持不变。
- 工作台保存前先做完整校验，再展示 diff 摘要，确认后写盘；旧文件备份到 `.autointeg/backups/`，如果磁盘内容被外部修改，拒绝覆盖。
- 每次成功 build 生成一个内容去重的版本。`check --baseline` 用于提交前门禁；`compare` 用来比较两个版本，或者一个版本与当前工作区，报告里包含层级/连接变化和 RTL 文件指纹变化。
- 构建输出 write-if-changed 并一次性原子替换；构建失败不会改动已有 `out/` 和构建状态。

## 工作台

`autointeg-ui` 启动本地 Web 工作台，只监听 `127.0.0.1`，带随机 token、Host 校验和 CSP。

**模块工作台**：左侧层级树选择顶层、封装层级或 IP 实例，右侧按 RTL 声明顺序列出端口和位宽。双击表达式直接编辑，顶部信号条搜索并插入源信号。

[![模块工作台](assets/workbench.png)](assets/workbench.png)

**Output 负载**：双击 output 端口打开只读弹窗，列出负载端点、位段和对应连接行。

[![Output 负载](assets/output-loads.png)](assets/output-loads.png)

**封装新层级**：选中直接子节点封装成新的 Hierarchy 层级，路径和连接自动改写，保留原逻辑并做等价校验。

[![封装新层级](assets/encapsulate.png)](assets/encapsulate.png)

另外两页是 **连接总表**（按行修改 LHS 和 RHS，失去焦点后自动校验）和 **项目与检查**（项目与产物状态、诊断、顶层端口、顶层 wire、naming 设置）。层级树还支持添加 IP 实例、unwrap 和删除实例/子树；写入后重新加载完整项目校验，失败回滚。

## 命令

```bash
autointeg lift    <RTL文件夹> [-o <项目目录>]           # 纯 RTL 文件夹一次性初始化
autointeg check   <项目目录> [--baseline <快照或版本>]  # 结构校验 / baseline 门禁
autointeg build   <项目目录> [-o <out>]                # 生成 wrapper、filelist、baseline 与报告
autointeg compare <项目目录> [from [to]] [-o <dir>]     # 两个版本，或版本与当前工作区比较
autointeg-ui      <项目目录> [--port N] [--no-open]     # 本地工作台
```

运行时依赖 Python 3.11+ 和 `pyslang`，无网络依赖、无数据库、无持久化模块索引。相同输入下，`out/` 的生成内容保持一致。

```text
out/
  <top>.v
  <top>__h_<path>.v
  filelist.f
  baseline.json
  report.html
  report/               # 离线静态报告
  .autointeg-manifest.json
```

多顶层项目共用一个 `out/`，`filelist.f` 合并；根 `report.html` 是总览，各顶层的详细报告在 `out/tops/<top>/`。

## 演示工程

演示截图和 GIF 使用实际项目脱敏后的数据：顶层、模块名、实例名、端口名和路径都已替换，RTL 换成等端口 stub，只保留结构和连接规模。

| 项目 | 数值 |
|---|---:|
| IP 实例 | 123 |
| 中间 Hierarchy 层级 | 20 |
| 生成的 wrapper / 顶层模块 | 21 |
| 顶层端口 | 136 |
| 端口位总数 | 55,804 bit |
| 规范网络组 | 5,761 |
| cfg 连接语句 | 7,130 |
| check 结果 | 0 errors / 1,210 warnings（全部为 `W_UNUSED_OUTPUT`） |

这 1,210 条 warning 都是底层 IP 的未使用 output，大型集成里很常见；工具只提示，不阻断 build。

## 边界

- 生成目标是 Verilog-2001 结构 wrapper；不执行行为仿真、形式等价、时序、CDC 或功耗检查。
- 工具保证的是结构集成和版本对比的检查结果；功能正确性仍由仿真和形式验证确认。
- 问题与使用反馈可以通过 Issues 提交。
