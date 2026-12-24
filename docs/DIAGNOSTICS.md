# 诊断代码参考（2.0）

终端诊断固定格式：

```text
文件:行:列: error|warning: [CODE] 消息
```

- exit code：`0` 成功；`1` 存在 error、`check --baseline` 连接关系有差异、`compare` 两目录连接关系有差异或任一项目无效；`2` 用法或内部错误。
- 输出按 `(severity, code)` 分组；warning 在终端只显示每组前 3 条，完整明细在 HTML 报告（`build` 与 `check` 的诊断集合一致，含 `W_RTL_DIAG`）。
- error 不可忽略；warning 仅表示集成完整性提示，不阻塞 `check` / `build`。
- `compare` 输入为两个项目目录：`A diagnostics`/`B diagnostics` 报告项目加载/校验错误；`connections[<top>]: EQUIVALENT|DIFFERENT` 按顶层列出连接关系差异（`changed_driver` / `driver_added` / `driver_removed` / `missing_endpoint` / `extra_endpoint` / `changed_inout_net`）；差异或错误返回 `1`，不写输出文件。

## 输入与文件

| code | 含义 / 修复 |
|---|---|
| `E_FILE_NOT_FOUND` | 项目目录、`rtl.f`、RTL、filelist 或 include 目录不存在；缺少 `rtl.f` 直接报错，不扫描目录兜底 |
| `E_RTL_FILE_NOT_IN_FILELIST` | `ip ... from "file"` 指向的文件不在 `rtl.f` 展开后的文件集合中 |
| `E_OUTPUT_COLLISION` | `build` 目标与非 manifest 文件冲突、大小写冲突或路径是目录；绝不覆盖用户文件 |
| `E_BASELINE` | `--baseline` 基线文件不存在、无法读取/格式不符 schema，或基线顶层与项目顶层不匹配 |
| `E_ENV_PYSLANG` | 运行环境缺少 pyslang |

## `rtl.f` filelist

| code | 含义 / 修复 |
|---|---|
| `E_FILELIST_SYNTAX` | 引号未闭合、`-f` 缺路径、宏名非法 |
| `E_FILELIST_UNSUPPORTED` | 不支持的 `-x` / `+foo+` 指令；当前支持 `+incdir+`、`+define+`、`-f`、路径/注释/环境变量/引号 |
| `E_FILELIST_CYCLE` | `-f` 递归循环 |
| `E_FILELIST_ENV` | 路径中的 `$VAR`/`${VAR}` 环境变量未定义（只展开路径，不展开 define 值） |

## 路径式 cfg 解析与校验

| code | 含义 / 修复 |
|---|---|
| `E_CFG_SYNTAX` | 语法错误：未知语句、`ip` 路径/模块名非法、参数重复、`port`/`wire` 声明格式错误；**ip 块内 `connect` 的左侧写了层级前缀/完整路径**；`naming` 值不是 `full`/`shortest` 或重复；顶层 `port`/`wire` 路径不是 `top.signal`；跨 top 连接 |
| `E_CFG_DUP` | 重复 `ip` 实例路径、路径前缀冲突、重复顶层声明、`port`/`wire` 重复或同名、顶层信号与直接子实例重名 |
| `E_UNKNOWN_TOP` | 连接/声明引用了不存在的顶层首段 |
| `E_UNKNOWN_PATH` | 连接引用超出当前顶层范围或路径不可解析 |
| `E_UNKNOWN_INSTANCE` | 连接引用了不存在的 IP 实例路径 |
| `E_UNKNOWN_PORT` | IP 实例没有该端口 |
| `E_UNKNOWN_IP_MODULE` | `from` 指定的 RTL 文件中不存在 cfg 声明的 IP module |
| `E_DUP_IP_MODULE` | 同名 IP module 被从两个不同 RTL 文件引用；保证来源明确 |
| `E_TOP_SIGNAL_AMBIGUOUS` | 顶层信号无法从连接推导方向/位宽（source+sink 混用、位选上下文不可推断等）；显式 `port` 或 `wire` 声明 |
| `E_DIRECTION` | 连接方向非法：驱动 leaf output、把 leaf input/top output 当源、inout 接非直连等 |
| `E_WIDTH_MISMATCH` | 连接/并接位宽不一致 |
| `E_WIDTH_UNRESOLVED` | 参数/位选范围/选择器无法求值，或端口宽度依赖无法求值的参数 |
| `E_INOUT_EXPR` | inout 端点出现在表达式中；只能直接整网/切片并接 |
| `E_MULTI_DRIVER` | 非 inout 网络同一 bit 有多个驱动源 |
| `E_UNKNOWN_PARAM` | ip 参数覆盖名不在模块参数表 |
| `E_DUP_MODULE` | RTL 中重复模块定义，或生成 wrapper/top 名与 RTL 模块同名 |
| `E_RTL_SYNTAX` / `E_RTL_PARSE` / `E_RTL_PORT` / `E_RTL_PARAM` | pyslang 解析/提取 RTL 模块端口参数失败 |
| `E_UNSUPPORTED_EXPR` | 表达式含不支持节点/运算符，如动态算术或比较、动态位选/移位/复制计数、SV scoped/package 引用 |
| `E_UNSUPPORTED` | 其它明确不支持的结构 |

## 生成完整性 warnings

| code | 含义 |
|---|---|
| `W_UNDRIVEN_INPUT` | 叶子 input 完全/部分 bit 未驱动 |
| `W_UNDRIVEN_OUTPUT` | 顶层 output 未驱动 |
| `W_UNUSED_TOP_PORT` | 顶层 input/inout 完全未使用 |
| `W_UNUSED_OUTPUT` | 叶子 output 未使用（叶子 output 不写连接，由 RHS 引用推导负载；未被引用即触发） |
| `W_RTL_DIAG` | pyslang 对 RTL 自身的诊断（带位置，原样给出） |

## UI / 保存

- 草稿结构校验错误带 `target`（对应 UI 行/字段）；
- `POST /api/save` 缺摘要 400、摘要不匹配 409、磁盘配置被外部修改 409、失败零写入并回滚；
- 层级操作在写入前做路径/冲突/端口校验，写入后重新加载完整项目验证，失败恢复原文件。

## IP-XACT 2014 / 2022 导出（`export-ipxact`）

| code | 含义 / 修复 |
|---|---|
| `E_IPXACT_WIDTH_UNRESOLVED` | wrapper 端口范围无法用 `E.eval_const(expr, {})` 求值（非常量、非法范围）；导出中止且零写入 |
| `E_IPXACT_PORT_DIRECTION` | 端口方向不是 `input`/`output`/`inout`，无法映射为 `in`/`out`/`inout` |
| `E_IPXACT_COMPONENT_COLLISION` | wrapper 名称与叶子 IP module 名称（或同名 wrapper）冲突，无法生成唯一 component 文件名 |
| `E_IPXACT_EMPTY` | 工程没有可导出/可编译的顶层模块 |
| `E_IPXACT_UNSUPPORTED_EXPR` | `--design`：cfg 连接表达式无法无损表达为 IP-XACT `adHocConnections`（拼接 `{}`、复制、取反/归约/位运算、三目、动态位选、非常量 part-select、多位常量等）；诊断带 cfg 文件:行号/端点/表达式。默认导出中止、零写入；`--allow-partial` 时跳过并写入 `skipped` 列表 |
| `E_IPXACT_UNSUPPORTED_PARAM` | `--design`：顶层 wrapper 直接子实例带非默认参数覆盖，而当前不导出 `configurableElementValues`；覆盖值等于 component 默认值时允许 |
| `E_IPXACT_DESIGN` | `--design` 结构性失败：找不到顶层 wrapper、component 未导出、实例端口元数据缺失、同一顶层实例重名等 |
| `E_IPXACT_VERSION` | `export_ipxact` 服务 API 收到不支持的 `ipxact_version`（仅 `2014`/`2022`；CLI 层由 argparse `choices` 直接返回 exit 2） |

- `export-ipxact` 支持 `--ipxact-version 2014|2022`（默认 `2014`，2014 输出逐字节不变）；`2022` 使用 `http://www.accellera.org/XMLSchema/IPXACT/1685-2022` 命名空间，Component/Design 均按 1685-2022 schema 输出（Design 的 `internalPortReference` 使用 `componentInstanceRef` 属性）。
- 任何 `export-ipxact` 错误都返回退出码 `1`，不写出任何 XML（component 与 design 都不写），也不创建输出目录。
- `export-ipxact --design --allow-partial` 遇到不支持的 cfg 连接表达式时退出码 `0`，受支持部分正常导出，被跳过项在 stdout 以 `skipped: N` 与明细行汇报，并出现在返回结果 `skipped`（`top`/`file`/`line`/`column`/`endpoint`/`expression`/`reason`/`message`）。
- `--allow-partial` 未同时指定 `--design` 属于用法错误，退出码 `2`。

## IP-XACT 2014 / 2022 Component 一致性校验（`verify-ipxact`）

| code | severity | 含义 / 修复 |
|---|---|---|
| `E_IPXACT_PARSE` | error | IP-XACT XML 格式错误：非法 XML、根元素不在 2014/2022 namespace、非 component（design 除外，会跳过）、缺 VLNV 元素、端口/参数结构非法、重复端口/参数/组件定义；span 带 `文件:行:列`，不抛栈 |
| `W_IPXACT_MISSING_COMPONENT` | warning（`--strict` 时 error） | RTL 派生组件在 IP-XACT 输入中缺失（按 component name 匹配；RTL 有而 IP-XACT 没有） |
| `E_IPXACT_MISMATCH` | error | 端口缺失/多余、方向不一致、位宽或 `left`/`right` 不一致；消息含 component、port、期望值与实际值，span 指向对应 IP-XACT 文件 |
| `W_IPXACT_PARAM_MISMATCH` | warning（`--strict` 时 error） | IP-XACT 缺少 RTL 常量默认参数，或字面量值按数值比较不一致；非字面量 IP-XACT 值（如 `BASE*2`、`$clog2(16)`）跳过不报；多余 IP-XACT 参数忽略 |
| `I_IPXACT_SKIPPED_DESIGN` | info | 输入目录中的 `<ipxact:design>` XML 被忽略（本命令只校验 component） |

- 退出码：`0` 无 error（warning/info 不影响成功）；`1` 工程加载/elaborate 失败、IP-XACT 解析失败或存在 error；`2` 用法/内部错误。
- `--strict` 只把 `W_IPXACT_MISSING_COMPONENT` 与 `W_IPXACT_PARAM_MISMATCH` 的 severity 升为 error，**诊断码保持不变**。
- 目标路径不存在报 `E_FILE_NOT_FOUND`；目录递归扫描 `*.xml`（按相对路径排序）；也可直接传单个 XML 文件。
- 只读命令：不创建/修改任何文件（工程、out/、IP-XACT 目录均不变）；`mismatch_count` = error 级别诊断数，`warning_count` = warning 级别诊断数。
- 自动识别 IP-XACT 2014 与 2022 命名空间（按 namespace URI，不依赖前缀）；同一目录内可混放两种版本的 component XML，同名 component 重复定义仍报 `E_IPXACT_PARSE`；两版的 design XML 均以 `I_IPXACT_SKIPPED_DESIGN` 跳过。
- 端口按 name 匹配，声明顺序不同不算错误；component 只按 `name` 匹配，VLNV 提取到 `details` 但不因 vendor/library/version 不同报错。

## 输出注释不是诊断

canonical cfg 中的 `// input ...`、`// output ... -> ...` 和 `// inout ...` 是只读说明注释，解析器忽略；output 连接由 RHS 引用推导，不依赖注释内容。
