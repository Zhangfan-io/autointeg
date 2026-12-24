<h1 align="center">autointeg</h1>

<p align="center">
  面向结构化 Verilog RTL 的自动集成工具
</p>

<p align="center">
  <a href="https://github.com/Zhangfan-io/autointeg/releases/latest"><img alt="release" src="https://img.shields.io/github/v/release/Zhangfan-io/autointeg?style=flat-square&color=0F766E"></a>
  <img alt="Windows x64 / Linux x64" src="https://img.shields.io/badge/platform-Windows%20x64%20%7C%20Linux%20x64-475569?style=flat-square">
  <img alt="offline" src="https://img.shields.io/badge/runtime-offline-334155?style=flat-square">
  <img alt="license" src="https://img.shields.io/badge/license-Apache--2.0-blue?style=flat-square">
</p>

<p align="center">
  <img src="assets/demo.gif" alt="autointeg 工作台演示：行内编辑、Output 负载、连接总表与封装新层级" width="100%">
</p>

`autointeg` 是面向结构化 Verilog RTL 的自动集成工具：从 **RTL filelist + 文件夹内分散的路径式 cfg** 出发，校验层次/端口/位宽/连接，生成 Verilog-2001 结构 wrapper、`filelist.f`、语义 baseline 与离线静态审查报告，并支持比较两个工程目录的连接关系；同时提供本地浏览器配置工作台。

> **Gitee 镜像**：<https://gitee.com/asouthpark/autointeg>（主仓为 GitHub `Zhangfan-io/autointeg`）。代码镜像及 **Release 资产**（`autointeg-*.zip` / `autointeg-*.tar.gz` / `*.whl` / `SHA256SUMS`）在发布时自动同步到 Gitee：仓库由 `.github/workflows/sync-gitee.yml` 同步，Release 资产由 `.github/workflows/release-build.yml` 中的 `Sync release assets to Gitee` 步骤通过 `scripts/sync_gitee_release.py` 上传（配置 `GITEE_TOKEN` 后生效，未配置时自动跳过；Gitee 仓库默认 `asouthpark/autointeg`，可用仓库变量 `GITEE_REPO` 覆盖）。同步顺序为先传 `SHA256SUMS`、wheel、sdist 等小文件，再传大体积的 zip / linux tar.gz；大文件在慢速链路上可能需要 10 分钟以上（单文件上传超时 2 小时、失败最多重试 3 次），已存在的同名资产会自动跳过（幂等）。

## 下载与运行

仓库的 [Releases](https://github.com/Zhangfan-io/autointeg/releases/latest) 提供编译好的可执行程序，不需要安装 Python：

| 平台 | 下载 | 说明 |
|---|---|---|
| Windows x64 | [autointeg-2.2.0-win-x64.zip](https://github.com/Zhangfan-io/autointeg/releases/latest/download/autointeg-2.2.0-win-x64.zip) | 解压即用 |
| Linux x64 | [autointeg-2.2.0-linux-x64.tar.gz](https://github.com/Zhangfan-io/autointeg/releases/latest/download/autointeg-2.2.0-linux-x64.tar.gz) | `tar -xzf` 解压 |
| 演示工程 | [soc_demo.zip](https://github.com/Zhangfan-io/autointeg/releases/latest/download/soc_demo.zip) | 脱敏后的示例项目 |

可执行程序压缩包内包含 `autointeg-ui`（本地工作台）和 `autointeg`（命令行）两个可执行文件，二者共用同目录下的 `_internal/`，移动时保持相对位置不变。

解压后先试用演示工程：

```bash
autointeg-ui.exe soc_demo      # Windows
./autointeg-ui soc_demo        # Linux
```

浏览器会自动打开工作台。把路径换成自己的 RTL 文件夹或工程目录也可以：纯 RTL 文件夹会在首次启动时初始化成项目，已有 `rtl.f` 与 `design/` 的工程直接加载。工作台只监听 `127.0.0.1`，启动时生成随机访问 token，并启用 Host 校验和 CSP。

后续版本的 Release 会随附 `SHA256SUMS` 校验文件，可用 `sha256sum -c SHA256SUMS` 校验下载的归档。

Release 同时提供 Python 包（sdist 与 wheel）：`autointeg-<version>.tar.gz` 与 `autointeg-<version>-py3-none-any.whl`（wheel 已内置工作台 `autointeg/ui/static/*` 静态资源），可直接用 pip 安装：

```bash
pip install autointeg-2.2.0-py3-none-any.whl   # 或从 sdist 安装：pip install autointeg-2.2.0.tar.gz
python -m autointeg --version                   # autointeg 2.2.0
python -m autointeg --help
```

## 从源码安装与运行

需要 **Python >= 3.11**。运行时依赖只有 `pyslang`（用于解析 RTL 端口/参数），其余全部为 Python 标准库，运行期不访问网络。

```bash
git clone https://github.com/Zhangfan-io/autointeg.git
cd autointeg

python -m venv .venv
# Windows: .venv\Scripts\activate
# Linux/macOS: source .venv/bin/activate

pip install -e .            # 运行即可；如需跑测试：pip install -e ".[dev]"

python -m autointeg --help
python -m autointeg check examples/demo_soc
python -m autointeg build examples/demo_soc -o examples/demo_soc/out
python -m autointeg-ui examples/demo_soc     # 启动本地工作台
```

安装后也可以直接使用 `autointeg` / `autointeg-ui` 入口命令。源码仓库自带合成回归工程 `examples/demo_soc`，用于快速验证环境与演示 2.0 的工程模型。

## 工作台

模块工作台左侧是层级树，右侧按 RTL 声明顺序列出端口、方向、位宽、连接表达式和检查状态。双击表达式进入行内编辑，顶部信号条用于搜索并插入源信号：

[![模块工作台：双击表达式行内编辑，顶部信号条用于搜索并插入源信号](assets/workbench.png)](assets/workbench.png)

双击 output 端口可以查看负载关系。弹窗按位段列出负载端点及对应连接行，只读，不修改磁盘内容：

[![Output 负载：按位段列出负载端点与对应连接行](assets/output-loads.png)](assets/output-loads.png)

层级树上方提供添加实例和添加层级入口。封装新层级时，选中的直接子节点移动到新层级下，路径与连接同步改写，并在写入前进行等价校验；校验失败不会改动磁盘文件：

[![封装新层级：选中子节点移动到新层级，路径和连接自动改写](assets/encapsulate.png)](assets/encapsulate.png)

连接总表按行展示 cfg 中的全部连接，可直接修改左侧目标与右侧表达式，失去焦点后自动校验。项目与检查页汇总项目/产物状态、按规则分组的诊断、顶层端口、显式 wire 与 naming 设置。左侧“连接比较”页只比较两个工程目录：目录 A 填旧版本/源工程（留空 = 当前工程源目录），目录 B 填新版本/目标工程；结果按统一表格列出类型、顶层、端点、旧值、新值、说明，支持搜索、按类型/顶层筛选、分页，并可导出 CSV 或离线 HTML。比较只看展开后的连接关系，忽略 cfg 排版、注释、wrapper 命名与层级分组。顶部“查看改动”用于当前草稿与磁盘源目录的保存预览，内含“配置文本改动”和“连接关系变化”两个页签，也可导出 CSV/HTML。保存前先在内存中校验草稿并展示 diff 摘要，旧文件备份到 `.autointeg/backups/`；如果磁盘文件已被外部修改，则返回冲突并拒绝覆盖。

## 核心模型（2.0）

项目就是一个文件夹：

```text
project/
  rtl.f                 # 必须存在；唯一 RTL 文件清单
  design/               # 路径式 cfg 片段，平铺分散，不放子目录
    top.cfg             # 顶层端口/线网/边界连接
    uart_ctrl.cfg       # 每个 IP module 一个平铺 cfg（多顶层时 <top>__<module>.cfg）
    sync_fifo.cfg
    ...
  out/                  # 构建输出
  .autointeg/           # 构建状态、备份（不保存版本历史或模块索引缓存）
```

- **IP 模块**：由 `rtl.f` 中 RTL 定义的模块，端口/参数通过 pyslang 按需解析。
- **Hierarchy 节点**：由 cfg 中的完整实例路径自动推导，例如 `top.u_subsys.u_uart` 推导出 `u_subsys`，不需要任何中间层级 cfg，也不生成 `u_DIGTOP__u_vcore__...` 这类路径拼名文件。
- **顶层**：实例路径第一段；不同第一段就是不同顶层，多顶层同时生成。
- 没有 `project.cfg`，没有旧扁平 cfg 兼容，没有旧模块 cfg 兼容，没有全工程模块目录/持久化缓存。

## cfg 语法

每个 IP 实例用一个块描述：`ip` 行写完整实例路径与 RTL 文件来源；块内 `connect` 左侧只写**局部端口名**，不写层级；右侧表达式使用从顶层开始的完整路径。叶子 IP 的 output 不写真实连接，由其他块的 RHS 引用/顶层输出推导，并在 canonical cfg 中以注释展示负载。

```text
// design/top.cfg
// 顶层端口可全部从连接推导；歧义时使用显式 port / wire
port demo_soc.gpio_pad inout [7:0];

// design/uart_ctrl.cfg
ip demo_soc.u_subsys.u_uart : uart_ctrl from "rtl/uart_ctrl.v" {
    connect clk = demo_soc.clk; // input
    connect rst_n = demo_soc.rst_n; // input
    connect rx_data = demo_soc.uart_rx_data; // input [7:0]
    connect rx_valid = demo_soc.uart_rx_valid; // input
    // output tx_data [7:0] -> demo_soc.u_subsys.u_fifo.din
    // output tx_data [7:0] -> demo_soc.uart_tx_data
    // output tx_valid -> demo_soc.u_subsys.u_fifo.wr_en
    // output tx_valid -> demo_soc.uart_tx_valid
    // output busy -> demo_soc.uart_busy
}

// design/sync_fifo.cfg
ip demo_soc.u_subsys.u_fifo : sync_fifo (WIDTH = 8, DEPTH = 16) from "rtl/sync_fifo.v" {
    connect clk = demo_soc.clk; // input
    connect wr_en = demo_soc.u_subsys.u_uart.tx_valid; // input
    connect din = demo_soc.u_subsys.u_uart.tx_data; // input [7:0]
    connect rd_en = demo_soc.fifo_rd_en; // input
    // output dout [7:0] -> demo_soc.fifo_rdata
    // output full -> demo_soc.fifo_full
    // output empty -> demo_soc.fifo_empty
}

// design/top.cfg（顶层边界 sink 映射，仍写显式顶层信号）
connect demo_soc.fifo_rdata = demo_soc.u_subsys.u_fifo.dout; // output [7:0]
```

规则：

- `ip <完整路径> : <IP模块名> [(参数...)] from "<RTL文件相对路径>" { ... }`
  - 路径至少包含顶层和实例名；`from` 文件必须位于 `rtl.f` 展开后的集合中；
  - 只解析该文件中指定名称的 IP module，不登记其它模块；
  - 无连接/无 output 的实例也可写成单行 `ip path : module from "file";`。
- 块内 `connect <局部端口或位选> = <表达式>;`
  - 左侧只能是本实例局部端口名，例如 `connect hclk = ...;`、`connect pstrb[3:0] = ...;`；写层级前缀会报 `E_CFG_SYNTAX`；
  - 块内注释（`// input [7:0]`、`// output ... -> ...`）由 canonical writer 自动生成，解析时忽略。
- 顶层 `connect <top.signal> = <表达式>;` 用于顶层 output/内部 wire 的 sink 映射；顶层端口方向/位宽由连接来源自动推导。
- 叶子 IP **output 不需要写连接**：只要其他块的 RHS 引用了 `top...u_inst.out`，或在顶层 `connect top.sig = top...u_inst.out;` 中作为源，该 output 就被自动推导；未使用的 output 给出 `W_UNUSED_OUTPUT`。canonical writer 在块尾以注释列出每个 output 及其推导负载。
- 表达式支持结构化 Verilog 子集：常量、位选/常量切片/常量 `+:`/`-:` part-select、拼接与常量复制、`~`、`!`、归约 `& ~& | ~| ^ ~^ ^~`、按位 `& | ^ ~^ ^~`、常量算术/比较/移位与常量条件三目。动态算术/比较（如信号参与的 `a + b`、`a == b`）、动态位选、动态移位量、动态复制次数报错；参数传播不做，cfg 表达式与端口宽度声明为准。
- `port <top.signal> input|output|inout [msb:lsb];`：显式顶层端口声明（可选）。
- `wire <top.signal> [msb:lsb];`：显式顶层内部线网（可选）。
- `naming full|shortest;`：生成命名策略，只影响 wrapper 内部局部名，不影响语义 baseline。

### 顶层端口推导

未显式声明时：

- 顶层信号仅作为源驱动 IP 输入/表达式 → `input`；
- 顶层信号被 IP 输出或表达式驱动（顶层 sink connect）→ `output`；
- 与 IP `inout` 直接并接 → `inout`；
- 位宽来自连接的 IP 端口或上下文表达式（常见 `~`/二元/复制/拼接可推导）；
- 同时作为源和汇、或无法确定位宽/位选时，报 `E_TOP_SIGNAL_AMBIGUOUS`，要求显式 `port` 或 `wire`。

### 文件组织

- 默认平铺分散：`design/top.cfg` + 每个 IP module 一个 `design/<module>.cfg`（多顶层使用 `<top>__<module>.cfg` / `<top>__top.cfg`），不建层级子目录。
- UI 保存/层级操作保留已有的 owner 文件分布；只有新模块/新顶层才新增平铺文件；空 cfg 自动删除。
- `design/**/*.cfg` 解析时全部合并为一个项目；文件如何拆分只是组织方式，不改变语义。

### RTL filelist

`rtl.f` 必须存在，缺失直接报错，不做目录扫描兜底。支持：

- 每行一个 RTL 文件（相对 `rtl.f` 目录）；
- `-f nested.f` 嵌套 filelist；
- `+incdir+dir`、`+define+NAME[=VALUE]`；
- 重复文件路径自动去重；
- 只检查 filelist 语法与文件存在性，不预先解析 RTL。

只有显式初始化纯 RTL 文件夹时扫描一次 `.v/.sv` 并生成 `rtl.f` 与示例 `design/<root>_top.cfg`；初始化后不再扫描目录。

## 命令行

日常工作台已经覆盖编辑、校验和生成；需要在脚本或批量流程中运行时，可以使用包内的 `autointeg`：

```text
autointeg lift          <RTL文件夹> [-o <项目目录>]          # 仅初始化：扫描纯 RTL，生成 rtl.f + 示例 cfg
autointeg check         <项目目录> [--baseline <baseline.json>] # 结构校验 + 可选连接关系门禁
autointeg build         <项目目录> [-o <out>]                 # 生成 RTL/filelist/baseline/报告
autointeg compare       <项目目录A> <项目目录B>                # 只比较两个工程的连接关系
autointeg export-ipxact <项目目录> [-o <目录>] [--vendor V] [--library L] [--ip-version V] [--ipxact-version 2014|2022] [--design] [--allow-partial] # 导出 IP-XACT Component（--design 额外导出 Design）
autointeg verify-ipxact <项目目录> <IP-XACT目录或XML> [--strict]            # 校验外部 IP-XACT Component 与 RTL 是否一致（只读）
```

- `lift` 未指定 `-o` 时在 RTL 文件夹原地初始化；拒绝覆盖已有 `rtl.f` 或 `design/`。
- `build` 默认输出 `<项目目录>/out`。
- `compare` 比较两个项目目录展开后的连接关系（每个 sink 端点 bit 的驱动表达式 + inout 并接组）；忽略 cfg 排版/注释、wrapper 命名与层级分组。层级新增导致的路径变化直接体现为连接端点新增/删除。退出码 `0` 表示连接关系一致，`1` 表示有差异或项目无效。
- 退出码：`0` 成功，`1` 校验/baseline/比较发现差异或构建失败或参数指向错误项目，`2` 用法/内部错误。
- 成功构建把配置哈希、manifest 与报告哈希记录到 `<项目目录>/.autointeg/build-state.json`，报告状态为 `current / stale / missing`（不依赖 mtime）；不再写 `.autointeg/versions/`。

### IP-XACT 2014 / 2022 导出（`export-ipxact`）

```text
autointeg export-ipxact <项目目录> [-o <目录>] [--vendor <vendor>] [--library <library>] \
    [--ip-version <version>] [--ipxact-version 2014|2022] [--design] [--allow-partial]
```

- 复用与 `check`/`build` 相同的工程加载与 elaborate 流程；不改默认 `build`/`check`/`compare` 输出、baseline、manifest 与报告；不改 UI；纯标准库实现。
- **IP-XACT 版本**：`--ipxact-version` 可选 `2014`（默认，IEEE 1685-2014，输出与历史版本逐字节一致）或 `2022`（IEEE 1685-2022，同时作用于 Component 与 `--design` Design）。2014 命名空间为 `http://www.accellera.org/XMLSchema/IPXACT/1685-2014`，2022 为 `http://www.accellera.org/XMLSchema/IPXACT/1685-2022`；两者端口/向量/参数/fileSets 结构一致，2022 Design 的 `internalPortReference` 按 2022 schema 使用 `componentInstanceRef` 属性。
- **Component（默认行为）**：每个生成 wrapper（`TopUnit.elab.wrapper_modules`，含顶层 `()`）生成一个 component，RTL 文件写 `<module>.v`（顶层附带 `filelist.f`）；`ProjectDesign.ips` 中的叶子 IP 按 module 名去重后各生成一个 component，RTL 文件写其 `rtl_file_str`。端口方向映射 `input→in`、`output→out`、`inout→inout`；`width=1` 不写向量，`width>1` 写入 `<ipxact:wire><ipxact:vectors><ipxact:vector><ipxact:left>msb</ipxact:left><ipxact:right>lsb</ipxact:right></ipxact:vector></ipxact:vectors>`（2014 与 2022 结构相同）；叶子 IP 中默认可求常量的参数写入 `<ipxact:parameters>`（非常量跳过）。
- **Design（`--design`）**：为每个顶层额外生成 `<top>.design.xml`（根 `<ipxact:design>`，VLNV = `vendor`/`library`/`<top>`/`version`，与 component 对齐）。
  - 实例树与生成的顶层 wrapper 一致：`componentInstances` 是顶层 wrapper 的直接子实例——顶层直属 leaf IP，或中间层级 wrapper（`<top>__h_<path>`）component；`componentRef` 的 VLNV 指向本次导出的 component。
  - `adHocConnections` 从顶层 wrapper 网表逐 bit 精确推导（端口、内部 wire、`assign`、实例端口连接）：同一网络上的端口 bit 合并为一个连接（`conn_N`）；部分端口用 `<partSelect><range><left>/<right>` 表达；`1'b0`/`1'b1` 常量用 `<tiedValue>0|1</tiedValue>` 表达（仅允许驱动 sink：实例 input 或顶层 output）。
  - 只接受可无损表达的 cfg 连接表达式：`PathRef`（含常量 bit select、slice、常量 `+:`/`-:` part-select）与 1-bit 常量 `1'b0`/`1'b1`。拼接 `{}`、复制、取反/归约/位运算、三目、动态位选、非常量 part-select、多位常量等一律不猜测转换：报告 `E_IPXACT_UNSUPPORTED_EXPR`（带 cfg 文件:行号、端点、表达式），默认 exit 1 且整体零写入（component 与 design 都不写）。
  - `--allow-partial`（需同时指定 `--design`，否则 exit 2）：跳过不支持的 cfg 连接，生成其余受支持部分，并在 stdout 与返回结果的 `skipped` 中列出被跳过的连接（文件、行号、端点、表达式、原因）；exit 0。
  - 顶层直属子实例带非默认参数覆盖时，因未导出 `configurableElementValues`，报告 `E_IPXACT_UNSUPPORTED_PARAM` 并 fail-fast（覆盖值等于 component 默认值时允许）。
- VLNV 默认为 `zhangfan.io` / `autointeg` / `<module 或 top>` / `1.0`，可用 `--vendor`、`--library`、`--ip-version` 覆盖；命名空间为 `http://www.accellera.org/XMLSchema/IPXACT/1685-2014`（默认）或 `http://www.accellera.org/XMLSchema/IPXACT/1685-2022`（`--ipxact-version 2022`）。
- 输出默认写入 `<项目目录>/out/ipxact/<component>.xml` 与 `<top>.design.xml`，指定 `-o` 时直接写入该目录；UTF-8、LF、2 空格缩进，component 按名称排序、design 按顶层排序、端口/参数保持声明顺序，连续导出字节一致。`--design` 的 stdout 汇总 `components`、`designs`、`component refs`、`connections`、`skipped`。
- 端口位宽无法用常量求值时报告 `E_IPXACT_WIDTH_UNRESOLVED` 并中止；任何错误均零写入且不创建输出目录；退出码 `0/1/2` 与现有命令一致。
- 范围限制：Design 只导出每个顶层自身（镜像顶层 wrapper 的直属实例与连接）；中间层级 wrapper 组件内部连接由其 RTL fileSet（`<module>.v`）承载，不再单独生成 design；不做 DesignConfiguration 引用、busInterfaces、memoryMaps/addressBlock/register（含 32-bit 及非 32-bit 寄存器位域）或地址映射；端口位宽按 RTL/IP-XACT 声明的任意 `[left:right]` 通用处理，不假设 32-bit。

### IP-XACT 2014 / 2022 一致性校验（`verify-ipxact`）

```text
autointeg verify-ipxact <项目目录> <IP-XACT目录或XML> [--strict]
```

用于 IP 交付前检查外部 IP-XACT 2014/2022 component 描述与当前工程 RTL 是否一致，也为后续导入打基础（当前只做 component 校验，只读、不改写任何文件）：

- 输入：单个 XML 文件或目录；目录递归扫描 `*.xml`（按相对路径排序），可混放 2014 与 2022 两种版本的 component XML。自动识别 2014（`.../1685-2014`）与 2022（`.../1685-2022`）namespace，不依赖前缀（任意前缀或默认 namespace 均可）；`<ipxact:design>` 文件跳过并给出 info 诊断 `I_IPXACT_SKIPPED_DESIGN`；XML 格式错误/非 2014 或 2022 namespace/缺 VLNV 或端口结构非法报告 `E_IPXACT_PARSE`（带文件名与行列），不抛栈。当前只解析 `<ipxact:wire>` 单向量端口（非 wire 端口或多维 `<vectors>` 报 `E_IPXACT_PARSE`），也不校验 busInterfaces、memoryMaps/register 等非端口/参数内容。
- 期望值：复用 `export-ipxact` 的 `collect_components`（生成 wrapper + 唯一叶子 IP）；按 **component name** 匹配，提取外部 component 的 VLNV（写入 details）但不因 VLNV 不同报错。
- 端口：按 name 匹配（顺序不同不算错误）；缺失/多余端口、方向不同、位宽/`left`/`right` 不同均报 `E_IPXACT_MISMATCH`（消息含 component、port、期望值与实际值）；标量端口按 1 bit / `[0:0]` 比较。
- 参数：只比较 RTL 侧可求常量的默认参数；IP-XACT 缺少该参数或字面量与期望值不同报 `W_IPXACT_PARAM_MISMATCH`（支持十进制、`0x/0b/0o` 与 Verilog 字面量如 `8'h08`，按数值比较）；非字面量值（如 `BASE_WIDTH*2`、`$clog2(16)`）跳过不误报；多余的 IP-XACT 参数忽略。
- 缺失组件（RTL 有而 IP-XACT 没有）：默认 warning `W_IPXACT_MISSING_COMPONENT`，`--strict` 时把该诊断与 `W_IPXACT_PARAM_MISMATCH` 的 severity 升为 error（诊断码不变）。
- stdout 汇总：每个 component 一行 `OK` / `MISMATCH` / `MISSING`（附来源文件），随后给出 `mismatch: N error(s), warning: M warning(s)` 与分组诊断。退出码：`0` 无 error；`1` 工程无效、存在 error 或校验失败；`2` 用法/内部错误。`--strict` 下缺失组件/参数不一致返回 `1`。
- 返回字典（`service.verify_ipxact`）：`{ok, exit_code, checked, mismatch_count, warning_count, diagnostics, details}`；`mismatch_count` 为 error 级别诊断数，`warning_count` 为 warning 级别诊断数，`details` 按 RTL component 名称列出状态、来源文件、VLNV 与 issues。
- regtools 兼容：regtools 生成的 component XML 可能在 vector `left`/`right` 中使用参数名（如 `<left>DW</left>`、`<left>AW</left>`）；`verify-ipxact` 会按该 component `<parameters>` 中的字面量值解析符号范围，再与 RTL 端口范围/位宽比较；参数缺失或值非字面量仍报 `E_IPXACT_PARSE`。
- 端到端闭环回归：`tests/test_regtools_closure.py` 使用 `tests/fixtures/regtools_ip/` 中固定的 regtools main（v1.1.0 / commit 4373988）`examples/access_kinds.ir.json --bus apb` 生成物（RTL、2014/2022 IP-XACT component 与最小 `reg_top` 工程），验证 autointeg `export-ipxact --design`（2014 默认与 2022）的 `componentRef` VLNV 与 regtools XML 一致、端口/参数口径一致，以及 autointeg wrapper + regtools 原始 component XML 的 `verify-ipxact` 闭环为 0 error / 0 warning 且叶子 component `access_kinds_apb_rf` OK。fixture 再生成命令（在 regtools 仓库根目录执行）：

```bash
PYTHONPATH=src python -m regtools generate examples/access_kinds.ir.json --emit rtl --bus apb --out <tmp>/rtl
PYTHONPATH=src python -m regtools generate examples/access_kinds.ir.json --emit ipxact --bus apb \
    --ipxact-name access_kinds_apb_rf --ipxact-version 2014 --out <tmp>/x2014
PYTHONPATH=src python -m regtools generate examples/access_kinds.ir.json --emit ipxact --bus apb \
    --ipxact-name access_kinds_apb_rf --ipxact-version 2022 --out <tmp>/x2022
# 产物：<tmp>/rtl/access_kinds/access_kinds_apb_rf.v
#       <tmp>/x2014/access_kinds/access_kinds.xml -> tests/fixtures/regtools_ip/access_kinds_2014.xml
#       <tmp>/x2022/access_kinds/access_kinds.xml -> tests/fixtures/regtools_ip/access_kinds_2022.xml
# RTL 复制到 tests/fixtures/regtools_ip/rtl/ 与 tests/fixtures/regtools_ip/project/rtl/
```

#### 与 regtools 闭环示例（基于仓库内 fixture）

`tests/fixtures/regtools_ip/project` 是最小 autointeg 工程（顶层 `reg_top` 的 `u_reg` 实例引用 regtools 生成的 `access_kinds_apb_rf`，`check` 为 0 error / 0 warning）。以下命令可跑通“导出 wrapper + regtools 原始 component XML → 校验”闭环（Linux/macOS shell；Windows 请把 `/tmp` 换成本机临时目录）：

```bash
python -m autointeg check tests/fixtures/regtools_ip/project
python -m autointeg export-ipxact tests/fixtures/regtools_ip/project \
    -o /tmp/regtools_closure/out --design
mkdir -p /tmp/regtools_closure/verify
# 只放 autointeg 导出的 wrapper 与 regtools 原始 leaf component；
# 不放同名 autointeg leaf（access_kinds_apb_rf.xml）与 design XML。
cp /tmp/regtools_closure/out/reg_top.xml \
   tests/fixtures/regtools_ip/access_kinds_2014.xml \
   /tmp/regtools_closure/verify/
python -m autointeg verify-ipxact tests/fixtures/regtools_ip/project /tmp/regtools_closure/verify
# -> checked: 2 component(s)，mismatch: 0 error(s), warning: 0 warning(s)，result: OK
```

2022 闭环：`export-ipxact` 追加 `--ipxact-version 2022`，并把 `access_kinds_2014.xml` 换成 `access_kinds_2022.xml`。

## 构建输出

- 单顶层：`out/<top>.v`、中间 Hierarchy wrapper（如 `out/<top>__h_<path>.v`）、`out/filelist.f`、`out/baseline.json`、`out/report.html`、`out/report/*`、`out/.autointeg-manifest.json`。
- 多顶层同时生成：全部顶层/中间 wrapper 写入同一 `out/`，`filelist.f` 汇总；`baseline.json` 为多顶层 bundle（`autointeg.multitop-baseline/1`）；`report.html` 为总览，每顶层详细报告位于 `out/tops/<top>/report.html`。
- 输出全部在内存中渲染完成、做大小写不敏感冲突/未跟踪覆盖检查后才原子提交；失败的 build 不写 `out/`、不改 build-state。

### 生成的 wrapper

在工作台保存或命令行 `build` 后，`out/` 下会生成每个顶层及其层级对应的 wrapper、合并后的 `filelist.f`、`baseline.json` 和离线报告：

```text
out/
  demo_soc.v
  demo_soc__h_u_subsys.v
  demo_soc__h_u_periph.v
  filelist.f
  baseline.json
  report.html
  report/
```

生成的 wrapper 是纯结构化的 Verilog-2001 模块：按层级实例化子 wrapper 或叶子 IP，连接关系由 cfg 展开后的语义决定。例如：

```verilog
// Generated by autointeg. Structural wrapper; do not edit manually.
module demo_soc__h_u_periph (
    input  wire        u_gpio_clk,
    input  wire  [7:0] u_gpio_din,
    output wire  [7:0] u_gpio_dout,
    inout  wire  [7:0] u_gpio_pad,
    input  wire        u_gpio_rst_n,
    input  wire        u_gpio_wr_en,
    // ... 其余端口
);

    gpio_ctrl u_gpio (
        .clk                (u_gpio_clk),
        .rst_n              (u_gpio_rst_n),
        .wr_en              (u_gpio_wr_en),
        .din                (u_gpio_din),
        .dout               (u_gpio_dout),
        .pad                (u_gpio_pad)
    );

    // ... pwm_ctrl / spi_ctrl 实例
endmodule
```

生成文件按内容去重并以原子写入替换；相同输入下输出字节保持一致，构建失败不会改动已有 `out/` 内容和构建状态。`report.html` 与 `report/` 为离线静态报告，可直接打开查看层级、检查诊断和信号连接。

## 连接关系比较与 baseline

- `compare <目录A> <目录B>` 直接加载两个项目目录，按顶层比较连接关系：共同 sink 端点的驱动表达式变化（`changed_driver`）、新增/删除连接端点、inout 并接组变化；只反映信号连接关系，不比较 cfg 文本、wrapper 文本、模块名/参数/层级分组。
- 连接关系快照由 `snapshot_from_flat` 生成；`baseline.json` 使用相同快照，因此 `check --baseline <baseline.json>` 与 `compare` 的判断口径一致（仅 baseline 文件路径，不再支持版本 ID）。
- 不再记录自动版本历史，也没有 `compare.html/old.html/new.html` 比较页面；历史版本由外部 Git 管理。
- 报告聚焦连接关系与检查诊断：`report.html` 概览提供 `signals.html`（连接浏览/搜索）、`connections.tsv`（完整连接表）、`hierarchy.html` 与 `checks.html` 入口；`checks.html` 增加按 code 汇总表与锚点；`summary.md` 保留精简的产物/诊断摘要。

## 诊断（主要代码）

- `E_FILE_NOT_FOUND`：项目/`rtl.f`/RTL 文件缺失；
- `E_RTL_FILE_NOT_IN_FILELIST`：cfg `from` 指向不在 `rtl.f` 的文件；
- `E_UNKNOWN_IP_MODULE`：`from` 文件中不存在指定 IP module；
- `E_DUP_IP_MODULE`：同名 IP module 被从不同 RTL 文件引用；
- `E_UNKNOWN_TOP` / `E_UNKNOWN_INSTANCE` / `E_UNKNOWN_PORT`：路径/端口不存在；
- `E_TOP_SIGNAL_AMBIGUOUS`：顶层端口无法自动推导，需显式 `port`/`wire`；
- `E_WIDTH_MISMATCH` / `E_WIDTH_UNRESOLVED` / `E_DIRECTION` / `E_INOUT_EXPR`：位宽/方向/inout 规则；
- `E_CFG_DUP` / `E_CFG_SYNTAX`：重复声明/路径冲突/语法错误（含 ip 块内 LHS 带层级前缀）。

## 演示工程

公开的 GIF、截图和演示包来自同一份脱敏工程 `soc_demo`：顶层、模块、实例、端口名和路径均已替换，RTL 替换为等端口 stub，只保留结构层次与连接规模。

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

源码仓库里另带一个可运行的合成回归工程 `examples/demo_soc`（顶层 `demo_soc`，6 个 IP 实例、2 个隐式中间层级、28 个顶层端口、40 条连接；`check` 为 0 errors / 0 warnings，`build` 生成 3 个 wrapper + filelist + baseline + 静态报告），适合本地快速验证和作为编写自己工程的参考。

## 仓库结构

```text
src/autointeg/project/  项目模型：路径 cfg 解析、rtl.f/按需 RTL、层级与顶层推导、初始化、指纹
src/autointeg/analysis/ 编译引擎：elaborate / flatten / baseline / bit_terms（表达式符号拆线辅助）
src/autointeg/frontends/ filelist、pyslang RTL 前端、表达式/配置语法基础
src/autointeg/report/   离线报告（连接关系浏览/连接表/检查诊断）
src/autointeg/ui/       本地工作台：draft 直接内存校验、canonical 块写回、payload、事务与 HTTP server
src/autointeg/service.py / cli.py  CLI 与构建流程
src/autointeg/ipxact/   IP-XACT 2014/2022 Component / Design 导出与 Component 一致性校验（verify）
packaging/              PyInstaller onedir 打包脚本与入口
scripts/                发布辅助脚本（sync_gitee_release.py：Gitee Release 资产幂等同步）
tests/                  单元/集成/CLI/报告/UI/HTTP 测试与夹具
docs/                   设计（DESIGN.md）、诊断（DIAGNOSTICS.md）、测试（TESTING.md）、发布说明（RELEASE_NOTES.md）
examples/demo_soc/      合成演示工程（6 IP 实例、2 中间层级、28 顶层端口，0 error / 0 warning）
assets/                 公开仓库中的全屏工作台截图与演示 GIF
.github/workflows/      CI、Release 构建与 Gitee 镜像同步工作流
```

## 设计边界与适用范围

- 结构合法性不等于功能正确；`autointeg` 生成 Verilog-2001 结构 wrapper，不做 RTL 行为仿真、形式等价、时序/CDC/功耗验证。功能正确性仍需由仿真与形式验证工具确认。
- RTL 叶子由 `from` 显式文件+模块名定位；不自动扫描 `rtl.f` 中未引用文件。
- 未来 AI 辅助只作为建议层：基于结构化 ProjectDB 提出连接/封装/unwrap/诊断修复建议，由确定性校验器审查后再落盘。

## 许可

本项目采用 [Apache License 2.0](LICENSE) 许可。版权与归属声明见 `NOTICE`，第三方组件许可见 `THIRD_PARTY_NOTICES.md`。

## 生成物归属

使用 `autointeg` 生成的 wrapper、`filelist.f`、`baseline.json`、报告及其他输出文件归你（或你的组织）所有，可自由使用、修改和分发，不受本工具 Apache-2.0 许可证的限制；`autointeg` 源代码本身仍按 Apache-2.0 发布。

## 贡献

欢迎提交 Issue 和 Pull Request，详见 [CONTRIBUTING.md](CONTRIBUTING.md)。要点：

- 本项目采用 DCO：每个 commit 使用 `git commit -s` 签署 `Signed-off-by`；
- **不做 CLA**：提交 PR 即表示同意你的贡献以 Apache-2.0 许可随本项目发布；
- 提交前请运行 `python -m pytest -q` 与 `node --check src/autointeg/ui/static/app.js`（如修改前端脚本）。

安全问题请按 [SECURITY.md](SECURITY.md) 私下报告，不要开公开 Issue。

## CI 与 Release

- **CI**（`.github/workflows/ci.yml`）：在 Ubuntu 上使用 Python 3.11 / 3.13 安装 `pip install -e ".[dev]"`，运行完整 `pytest`、CLI `--version/--help` 冒烟测试并构建 wheel；同时安装 Yosys 作为 golden 仿真测试的独立参考。
- **Release**（`.github/workflows/release-build.yml`）：支持手动 `workflow_dispatch`，并在推送 `v*` tag 时自动触发；在 Windows / Linux 上使用 PyInstaller 构建 onedir 可执行包并做 CLI/UI 冒烟测试，同时在 `release` job 中安装 `build` 并运行 `python -m build` 构建 Python **sdist + wheel**（wheel 内含 `autointeg/ui/static/*` 工作台静态资源，可直接 `pip install`）；随后创建或更新 GitHub Release，上传 `zip` / `tar.gz` / `.whl` 与 `SHA256SUMS`（`release` job `timeout-minutes: 360`）。
- **Gitee 镜像**：`.github/workflows/sync-gitee.yml` 在 `main` 与 tag 推送（或手动触发）时同步代码镜像（未配置 `GITEE_DEPLOY_KEY` / `GITEE_TOKEN` 凭据时自动跳过）；`release-build.yml` 的 `Sync release assets to Gitee` 步骤在配置 `GITEE_TOKEN` 后还会调用 `scripts/sync_gitee_release.py`，将 Release 资产幂等上传到 Gitee Release（默认仓库 `asouthpark/autointeg`，可用 `GITEE_REPO` 覆盖；未配置 token 时自动跳过；脚本仅用 Python 标准库，支持中文/空格文件名且不输出 token）。同步顺序为先传 `SHA256SUMS`、wheel、sdist 等小文件（秒级），再传大体积的 `autointeg-*.zip` 与 `autointeg-*-linux-x64.tar.gz`；大文件在慢速链路上可能需要 10 分钟以上（单文件上传超时 2 小时、失败最多重试 3 次并打印时间戳/耗时/文件大小），已存在的同名资产自动跳过（幂等）；wheel 可从 Gitee Release 下载后直接 `pip install`。
- **依赖更新**：`.github/dependabot.yml` 每周检查 pip 与 GitHub Actions 依赖更新。

## 测试

```text
python -m pytest -q
```

覆盖路径解析/顶层推断/懒解析、ip 块局部 LHS 与 output 注释、多顶层构建与基线、filelist 指令、CLI 6 命令、报告静态安全、工作台保存门禁与层级操作、HTTP 安全与静态资源语法、演示工程 0 诊断构建、IP-XACT 2014/2022 Component/Design 导出、Component 一致性校验、regtools 生成 RTL + IP-XACT 的 2014/2022 端到端闭环与默认 build 输出回归。

<p align="center">
  <sub>关键词：自动集成 · RTL 自动集成 · 芯片集成 · 数字前端 · RTL 自动连线 · wrapper 自动生成 · 结构化 RTL 集成 · Verilog / SystemVerilog / SoC · RTL integration · automatic integration · chip integration · wrapper generator · EDA</sub>
</p>
