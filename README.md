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

`autointeg` 以 `rtl.f` 和按 IP 模块拆分的路径式 `.cfg` 为输入，根据配置中的实例路径推导层级，校验端口方向、位宽、连接与多驱动关系，生成 Verilog-2001 结构 wrapper、`filelist.f`、语义基线和离线 HTML 报告。

常见的 RTL 集成流程里，wrapper 和连接关系通常由集成工程师根据各 IP 的端口表统一维护。接口调整往往需要同时修改实例连线、顶层端口映射和文件清单，评审时也只能面对整份生成代码的差异。`autointeg` 将这些连接按 IP 模块拆到各自的 cfg 中，使模块的接口调整有明确的归属文件，并由工具检查结构一致性、保存可对比的版本。

## 集成模型

实例的完整路径写在 `ip` 声明中，例如 `soc_top.u_subsys.u_core.u_sys.u_periph.u_apb_2.u_uart_1`。路径前缀中的 `u_subsys`、`u_core` 等节点会被推导为中间 Hierarchy 层级，不需要为层级单独维护 cfg。同一 IP 模块的配置集中在 `design/<module>.cfg`；项目包含多个顶层时，使用 `design/<top>__<module>.cfg` 与 `design/<top>__top.cfg` 区分归属。

维护职责按对象划分。IP 负责人维护本模块的实例声明、参数和 input/inout 连接；顶层负责人维护 `top.cfg` 中的顶层端口、显式 wire 与边界连接，并处理跨模块接口冲突。评审通常只需要查看单个模块 cfg 的 diff、`check --baseline` 或 `compare` 结果以及离线报告，不必逐行检查生成的 wrapper。

每个 `ip` 块内部的连接左值只写本 IP 的局部端口名，完整路径出现在 `ip` 行和右侧表达式中。这样块内连接可以独立阅读，也便于按模块对比。叶子 IP 的 output 不写连接语句，其负载由其他块对它的引用或顶层输出映射推导得出；写回 cfg 时，工具用 `// output <port> -> <target>` 注释列出推导结果。输出连接的来源始终是引用方，不需要在输出端重复声明。

## 配置

一个项目包含 `rtl.f` 与 `design/` 目录，不需要额外的工程描述文件或层级 cfg：

```text
project/
  rtl.f                 # RTL 文件清单，支持 -f / +incdir+ / +define+
  design/
    top.cfg             # 顶层端口、wire、顶层边界连接
    uart_ctrl.cfg       # 一个 IP 模块一个 cfg
    apb_sel_decoder.cfg
  out/                  # 生成的 wrapper、filelist、baseline 与报告
```

`design/uart_ctrl.cfg` 内容示例：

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

`rtl.f` 支持相对路径、嵌套 `-f`、`+incdir+` 和 `+define+`，解析时对重复路径去重。`from` 指定的文件必须位于展开后的 `rtl.f` 清单中；工具只解析被引用文件中指定的 module，不扫描未引用的 RTL 文件，也不保存跨进程的模块缓存。

连接右值从顶层信号根开始，可使用位选、切片、拼接、复制以及常见的一元、二元运算。顶层端口默认从连接推导；某个顶层信号无法确定方向或位宽时，在 `top.cfg` 中用 `port` 或 `wire` 显式声明。行尾的 `// input`、`// input [11:2]` 等注释用于阅读，解析时忽略，写回时由工具重新生成。

结构校验覆盖 cfg 语法、未知引用、方向与位宽不匹配以及多驱动。未被任何负载使用的 IP output 报告 `W_UNUSED_OUTPUT` warning，不阻断后续生成。

## 检查、生成与版本

```bash
autointeg lift    <RTL文件夹> [-o <项目目录>]           # 纯 RTL 文件夹一次性初始化
autointeg check   <项目目录> [--baseline <快照或版本>]  # 结构校验 / baseline 门禁
autointeg build   <项目目录> [-o <out>]                # 生成 wrapper、filelist、baseline 与报告
autointeg compare <项目目录> [from [to]] [-o <dir>]     # 两个版本，或版本与当前工作区比较
autointeg-ui      <项目目录> [--port N] [--no-open]     # 本地工作台
```

`lift` 用于将尚无 `rtl.f` 与 `design/` 的纯 RTL 目录一次性初始化为项目，会扫描 `.v/.sv` 文件并生成初始清单和示例配置，不覆盖已有文件。其余命令都作用于项目目录。

`check` 解析 cfg 并按需读取被引用的 RTL，输出结构诊断；传入 `--baseline` 时与指定基线（基线文件或历史版本）对比。`build` 在 `out/` 下生成 wrapper、`filelist.f`、`baseline.json` 与离线报告：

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

多顶层项目共用一个 `out/`，`filelist.f` 合并，根 `report.html` 为总览，各顶层详细报告位于 `out/tops/<top>/`。生成文件按内容去重并以原子写入替换；相同输入下，wrapper、`filelist.f`、`baseline.json` 和报告内容保持一致。构建失败不会改动已有 `out/` 内容和构建状态。

每次成功构建会记录一个按内容去重的版本，版本数据保存在 `.autointeg/versions/` 下。`compare` 用于比较两个历史版本，或一个历史版本与当前工作区，报告包含层级变化、连接变化以及 RTL 文件指纹变化。`check --baseline` 和 `compare` 都只比较结构语义，wrapper 内部的局部命名差异不影响结果。

## 本地工作台

`autointeg-ui` 启动仅监听 `127.0.0.1` 的本地 Web 工作台，启动时生成随机访问 token，并启用 Host 校验和 CSP。工作台直接读写项目中的 cfg，不引入新的配置格式。

模块工作台左侧显示层级树，右侧按 RTL 声明顺序列出端口、方向、位宽、连接表达式与检查状态。双击表达式进入行内编辑后，顶部信号条可用于搜索源信号并插入当前输入框：

[![模块工作台：双击表达式行内编辑，顶部信号条用于搜索并插入源信号](assets/workbench.png)](assets/workbench.png)

output 端口的负载关系以只读弹窗查看。弹窗按位段列出负载端点及对应连接行，用于确认输出实际驱动的模块和位宽范围：

[![Output 负载：按位段列出负载端点与对应连接行](assets/output-loads.png)](assets/output-loads.png)

层级树上方提供添加实例与添加层级操作。封装新层级时，选中的直接子节点会移动到新层级下，路径和连接同步改写，并在写入前进行等价校验；校验失败时不会修改磁盘文件：

[![封装新层级：选中子节点移动到新层级，路径和连接自动改写](assets/encapsulate.png)](assets/encapsulate.png)

连接总表按行展示 cfg 中的全部连接，可直接修改左侧目标与右侧表达式，失去焦点后自动触发校验。项目与检查页汇总项目及产物状态、按规则分组的诊断、顶层端口、显式 wire 与 naming 设置。

保存前先在内存中校验草稿，确认 diff 摘要后才写盘；写入前会将旧文件备份到 `.autointeg/backups/`，若磁盘文件已被外部修改则拒绝覆盖。

## 演示工程

公开的演示 GIF 与截图来自一份实际集成工程，已做脱敏处理：顶层、模块、实例、端口名和路径均已替换，RTL 文件替换为等端口 stub，只保留结构层次与连接规模。

| 指标 | 数值 |
|---|---:|
| IP 实例 | 123 |
| 中间 Hierarchy 层级 | 20 |
| 生成的 wrapper / 顶层模块 | 21 |
| 顶层端口 | 136 |
| 端口位总数 | 55,804 bit |
| 规范网络组 | 5,761 |
| cfg 连接语句 | 7,130 |
| check 结果 | 0 errors / 1,210 warnings |

演示工程保留了多级子系统、总线桥、外设子系统、DMA、中断与引脚复用等结构。1,210 条 warning 均为底层 IP 未使用 output 的 `W_UNUSED_OUTPUT`，只作提示，不阻断构建。

## 适用范围

`autointeg` 生成 Verilog-2001 结构 wrapper，不执行行为仿真、形式等价、时序、CDC 或功耗检查。工具保证的是结构集成、生成一致性和版本对比结果，功能正确性仍需由仿真与形式验证工具确认。

运行时依赖 Python 3.11+ 与 `pyslang`，不依赖网络、数据库或持久化模块索引。问题与使用反馈请通过 Issue 提交。
