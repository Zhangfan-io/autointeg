# autointeg

以 `rtl.f` 和路径式 `design/*.cfg` 为输入，校验 RTL 集成连接，生成结构 wrapper、`filelist.f`、语义 baseline 与离线报告的本地工具。

![version](https://img.shields.io/badge/version-2.0.0-0F766E?style=flat-square)
![python](https://img.shields.io/badge/Python-3.11%2B-1F2937?style=flat-square&logo=python&logoColor=white)
![platform](https://img.shields.io/badge/platform-Linux%20%7C%20Windows-475569?style=flat-square)

![autointeg 工作台演示](assets/demo.gif)

## 集成阶段的问题

实际项目里，wrapper、端口映射和 filelist 经常由脚本、模板或人工维护。项目一大，问题会集中出现：

- 各个 IP 的接口和连接信息散落在 wrapper、脚本和文档里，IP 改一个端口，集成侧要跟着改多处；
- 往往是集成工程师把全芯片连接统一手写一遍。IP 负责人只给端口表，真正的连接落在一个人或一个大文件里，修改和评审都不方便；
- 生成的 wrapper 行数多、重复内容多，code review 很难看清“这次到底改了哪个接口、哪条连接”；
- output 连接需要重复维护，很容易和实际负载不一致；每次构建产物是否稳定也缺少检查手段。

`autointeg` 把连接维护放回 IP 侧：**每个 IP 负责人维护自己的 `design/<module>.cfg`，在自己的块里完成连接；工具负责路径推导、检查、生成和版本记录。** 集成工作从“全芯片手工连线”变成“顶层边界维护 + 自动检查 + review 局部改动”。

## 分工方式

| 角色 | 主要工作 |
|---|---|
| IP 负责人 | 维护本 IP 的 cfg 文件/块：实例声明、参数、input/inout 连接；提交自己模块的局部改动 |
| 层级/顶层负责人 | 维护层级路径、`top.cfg` 的顶层端口和边界连接；处理跨模块接口冲突 |
| Reviewer | 看单个 IP cfg 的 diff、baseline/compare 结果和离线报告，不需要通读生成的 wrapper |

配置文件按 IP module 平铺存放，不要求所有 IP 挤在一个大 `.cfg` 里；同一模块的修改只落在对应文件中。

## 工作方式

输入只有两类文件：

```text
project/
  rtl.f                 # RTL 文件清单，支持 -f / +incdir+ / +define+
  design/
    top.cfg             # 顶层端口、顶层 wire、顶层边界连接
    uart_ctrl.cfg       # IP 负责人维护的本模块配置
    apb_sel_decoder.cfg
    ...
  out/                  # wrapper、filelist、baseline、报告
```

1. IP 负责人在自己的 `design/<module>.cfg` 中声明实例和连接。
2. `autointeg check` 解析配置、按需读取引用的 RTL，推导顶层/中间层级和端口，检查方向、位宽、inout 与多驱动。
3. `autointeg build` 生成 wrapper、`filelist.f`、`baseline.json` 和静态 HTML 报告。
4. 每次成功构建写入一个内容去重版本；`autointeg compare` 比较两个版本或版本与当前工作区，review 时可以只看连接差异和 RTL 输入变化。

## 配置示例

每个 IP 实例一个 `ip` 块。完整实例路径写在 `ip` 行和 RHS，块内 `connect` 左侧只写局部端口名：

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

规则：

- `ip <完整路径> : <IP模块名> [(参数)] from "<RTL文件>"`；路径前缀自动推导中间层级和顶层，不需要单独写层级 cfg。
- `connect <局部端口> = <表达式>;`，支持位选、切片、拼接、复制和常见的一元/二元运算。
- 叶子 IP 的 output 不写真实连接，由其他块的 RHS 引用或顶层输出映射推导；canonical cfg 中以 `// output ... -> ...` 注释列出负载，避免重复维护和过期。
- 顶层端口默认从连接推导。无法确定方向或位宽时，在 `top.cfg` 用 `port` / `wire` 显式声明。
- `from` 文件必须在 `rtl.f` 展开后的集合中；工具只解析被引用文件中的指定 module，不扫描未引用文件，也不保存模块缓存。

## 快速修改与 review

- 修改一个 IP 的连接，只会改写对应的 `design/<module>.cfg`，其它 IP 文件保持不变。
- 工作台保存前先显示 diff，确认摘要后写入；旧文件备份到 `.autointeg/backups/`，发现磁盘被外部改动时拒绝覆盖。
- `.cfg` 保持字段式结构，diff 能直接对应到某个 IP 的某条连接；`output` 注释由工具重新生成，不需要手工维护。
- `check --baseline` 用语义 baseline 检查结构变化；`compare` 适合版本走查，报告包含层级/连接变化和 RTL 文件指纹变化。
- 构建输出 write-if-changed、一次性原子写入；构建失败不会污染 `out/` 和构建状态。

## 工作台

`autointeg-ui` 启动本地 Web 工作台，只监听 `127.0.0.1`，带随机 token、Host 校验和 CSP。

- **模块工作台**：左侧层级树选择顶层、封装层级或 IP 实例；右侧按 RTL 声明顺序列出端口和位宽。Input 表达式双击直接行内编辑，顶部有“插入信号引用”搜索条。
- **连接总表**：按行查看/修改 cfg 连接，失去输入焦点后自动校验。
- **项目与检查**：项目汇总、诊断、报告状态。
- **层级操作**：添加 IP 实例、封装新层级、unwrap、删除实例/子树；写后重新加载完整项目校验，失败回滚。
- **Output 负载**：双击 output 端口打开只读关系弹窗，列出负载端点、位段和对应连接行。

## 演示工程

下面的演示数据由一份实际集成结构脱敏生成：顶层、模块名、实例名、端口名和路径均已替换，RTL 用等端口 stub 替代，只保留结构和连接规模。

| 项目 | 数值 |
|---|---:|
| IP 实例 | 123 |
| 中间 Hierarchy 层级 | 20 |
| 生成 wrapper / 顶层模块 | 21 |
| 顶层端口 | 136 |
| 端口位总数 | 55,804 bit |
| 规范网络组 | 5,761 |
| cfg 连接语句 | 7,130 |
| check 结果 | 0 errors / 1,210 warnings（全部为 `W_UNUSED_OUTPUT`） |

1,210 条 warning 都是底层 IP 的未使用 output，在大型集成里很常见；工具只把它们作为提示列出，不会阻断 build。

## 命令

```bash
autointeg lift    <RTL文件夹> [-o <项目目录>]           # 纯 RTL 文件夹一次性初始化
autointeg check   <项目目录> [--baseline <快照或版本>]  # 结构校验 / baseline 门禁
autointeg build   <项目目录> [-o <out>]                # 生成 wrapper、filelist、baseline、报告
autointeg compare <项目目录> [from [to]] [-o <dir>]     # 版本或版本与当前工作区比较
autointeg-ui      <项目目录> [--port N] [--no-open]     # 本地工作台
```

运行时依赖 Python 3.11+ 与 `pyslang`。相同输入下，`out/` 中的 wrapper、`filelist.f`、`baseline.json` 和报告内容保持一致。

构建输出主要包括：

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

多顶层项目共用 `out/`，`filelist.f` 合并，根 `report.html` 是总览，各顶层详细报告在 `out/tops/<top>/`。

## 适用范围

- 输出目标为 Verilog-2001 结构 wrapper；不执行行为仿真、形式等价、时序、CDC 或功耗检查。
- 工具保证结构集成和版本对比的检查结果；功能正确性由仿真与形式验证工具确认。
- 运行时无网络依赖、无数据库、无持久化模块索引。

问题与使用反馈可以通过 Issues 提交。
