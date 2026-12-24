# autointeg 设计说明（2.0）

## 1. 唯一源格式：文件夹项目

```text
project/
  rtl.f                   # 必需；RTL 文件清单
  design/
    top.cfg               # 顶层端口/线网/边界连接
    <module>.cfg          # 平铺分散：每个 IP module 一个 cfg
    ...
  out/
  .autointeg/
```

- **IP 模块**：`rtl.f` 中 RTL 定义的 module。
- **Hierarchy 节点**：完整实例路径（如 `demo_soc.u_subsys.u_uart`）的前缀自动推导，不写层级 cfg。
- **顶层**：实例路径第一段；多个第一段就是多顶层，同时生成。
- `design/` 默认平铺，不建层级子目录；多顶层时使用 `<top>__<module>.cfg` / `<top>__top.cfg`。
- 没有 `project.cfg`，没有旧扁平 cfg 兼容，没有旧模块 cfg 兼容，没有持久化模块目录/解析缓存。

## 2. `rtl.f` 与按需解析

`project.load_rtl_inputs` 用 `parse_filelist` 解析 `rtl.f`：得到去重后的 RTL 文件路径、`+incdir+`、`+define+`、嵌套 filelist 路径；只解析 filelist 文本，不读 RTL。缺失 `rtl.f` 是 `E_FILE_NOT_FOUND`，不做目录扫描兜底。

`ProjectDesign` 解析全部 `design/**/*.cfg` 后，对每个 `ip ... from "file"`：

1. 校验 `from` 文件在 `rtl.f` 展开集合中；
2. 通过 `RtlInputs.parse_file` 按需调用 pyslang 解析该单文件（`parse_body=False`），本次进程内存字典按文件去重；
3. 只取指定名称的 IP module，取得端口/参数；不登记文件内其它 module；
4. 同名 IP module 来自不同引用文件 -> `E_DUP_IP_MODULE`。

初始化（`initialize_project` / `lift`）是唯一全量读取源码的路径：扫描纯 RTL 文件夹、写 `rtl.f`、解析 RTL 找出 RTL 根 IP 并生成示例 `design/<root>_top.cfg`；不落任何模块索引/缓存。

## 3. 路径式 cfg 解析与顶层推断

`DesignFragmentParser` 复用 `ConfigParser` 表达式/range 解析器，支持语句：

- `ip <full.path> : <module> [(params)] from "<rtl_file>" { ... }` 或 `;`
  - 块内只允许 `connect <local_port>[select] = <expr>;`；
  - 局部 LHS 在解析时前拼 ip 路径成为完整内部路径；LHS 带层级前缀直接报 `E_CFG_SYNTAX`；
  - 解析器忽略注释；
- 顶层 `connect <top.signal> = <expr>;`（顶层边界 sink 映射）；
- `port <top.signal> input|output|inout [msb:lsb];`
- `wire <top.signal> [msb:lsb];`
- `naming full|shortest;`

解析模型：

- `ProjectDesign.ips`: `ResolvedIp(top, rel_path, full_path, module, params, rtl_file, decl, ports)`；
- IP 路径重复/前缀冲突（实例路径不能包含子路径）检测；
- `top_ips[top]` 按 `rel_path` 索引；所有 top 按字典序；
- `_TopInference` 把路径式连接转换为内部 flat `ConfigModel`：
  - IP 端口/顶层信号分类；方向合法性校验；
  - direct inout 双向别名（任一方向写法统一为 leaf inout LHS）；
  - 顶层信号 role 集合（source/sink/inout）与宽度约束（IP 端口、表达式上下文 `~`/二元/复制/拼接）；
  - 无显式 `port`/`wire` 时推导方向与位宽；source+sink 混合或无法确定 -> `E_TOP_SIGNAL_AMBIGUOUS`；
  - 子节点命名与顶层端口名冲突 -> `E_CFG_DUP`；
  - 表达式 AST 中所有 `PathRef` 重写为 flat 形式：`top.signal` -> 顶层端口/wire 名，`top.rel.inst.port` -> `rel.inst.port`。
  - 表达式支持结构化 Verilog 子集，并通过共享 `analysis/bit_terms.py` 做符号 bit 级折叠：引用/位选/常量切片/常量 part-select、拼接/复制、常量、`~`、`!`、归约 `& ~& | ~| ^ ~^ ^~`、按位 `& | ^ ~^ ^~`、常量算术/比较/移位/三目；动态算术/比较、动态位选、动态移位量、动态复制次数拒绝。参数不传播（cfg 写什么就是什么）。
- 中间 Hierarchy 的 wrapper 模块名确定性生成：`<top>__h_<segments>`；顶层 wrapper 模块名 = 顶层名。
- 内部 flat `ConfigModel` 仅作为内存编译表示，之后完整复用 `elaborate_config` / `flatten_design` / `render_module` / report/baseline 工具；不会写回或要求扁平 cfg 源文件。

### 3.1 输出推导与注释

- 叶子 IP 的 output 永远不是 connect 的 LHS；它只作为其他块 RHS 表达式中的源，或顶层 `connect top.sig = leaf.out;` 的 RHS 源。
- 因而 output 的负载完全由 RHS 引用推导；未使用 output 生成 `W_UNUSED_OUTPUT`。
- canonical writer 在每个 ip 块的真实 connect（input/inout）之后生成只读注释，例如：
  `// output tx_valid -> demo_soc.u_subsys.u_fifo.wr_en, demo_soc.uart_tx_valid`
  未使用则写 `// output foo`。注释不参与解析。
- 输入/inout 真实连接附加方向与位宽注释（`// input [7:0]`、`// inout [7:0]`），便于人工审阅；同样不参与解析。

## 4. 规范写回与平铺分散文件

`ui/session.py` 的 canonical writer：

- 计算每个连接 LHS 所属的 IP 实例 -> 所属 IP module owner；顶层 LHS -> `top` owner；
- 预计算 output load index（全顶层连接一次遍历），供 output 注释使用，避免 O(instances × connections)；
- 每个 ip 块内真实连接使用局部 LHS（去除实例路径，保留位选），RHS 保留从顶层开始的完整路径；
- 默认 owner 文件：`design/top.cfg` 与 `design/<module>.cfg`；多顶层加 `<top>__` 前缀；不创建层级子目录；
- 已存在的 owner 文件布局优先保留（支持既有平铺文件组织），仅对新增 owner 生成新文件；
- 写入前备份到 `.autointeg/backups/`；写入内存预渲染、原子替换；失败回滚快照；删除变空文件并清理空目录。

## 5. 构建管线

`service.load_project(project_dir, sink, ...)` -> `ProjectDesign` -> `compile_all(elaborate, need_flat)`。

- 每个顶层单独 elaborate/flatten；所有顶层 wrapper 写 `out/<wrapper>.v`（全局名唯一检查）。
- `filelist.f` 通过 `render_filelist` 写入 `rtl.f` 全量 RTL 文件 + 所有生成 wrapper。
- 单顶层：生成 `out/report.html`、`out/report/*` 和 `encode_baseline` 生成 `out/baseline.json`。
- 多顶层：`baseline.json` 为 `autointeg.multitop-baseline/1`（`tops` 映射 baseline 对象）；根 `out/report.html` 为无脚本/无内联样式总览，每顶层详细报告在 `out/tops/<top>/`，共享 `out/report/style.css`；per-top scope 页面中的 wrapper `.v` 链接指向 `../../../../<wrapper>.v`。
- 输出安全检查、manifest、write-if-changed 原子提交、失败零写入不变。
- build 成功写 `.autointeg/build-state.json`（`project_content_sha256` 覆盖 `rtl.f` + `design/**/*.cfg`、manifest/report 哈希）；`report_status` 判定 current/stale/missing。

## 6. 连接关系比较与基线

- 不再维护 `.autointeg/versions` 自动版本历史、版本 ID 或内置比较页面；历史由外部 Git 管理。
- 连接关系快照 `Snapshot` 只保存每个 sink 端点（叶子 input / 顶层 output bit）的驱动表达式、顶层端口/实例签名与 inout 并接组；`compare_snapshots` 只比较连接关系（driver、端点新增/删除、inout 组）。模块名、参数、层级分组、cfg/wrapper 文本不参与比较；层级新增导致路径变化时自然体现为连接端点变化。
- `autointeg compare <目录A> <目录B>` 直接加载两个项目目录（`service.compare_projects`）按顶层比较；`--baseline <baseline.json>` 只接受 baseline 文件路径并使用同一判断口径。
- 构建报告聚焦连接关系与诊断：`report.html` 概览提供 signals/connections.tsv/hierarchy/checks 入口；`report/checks.html` 有按 code 汇总表与锚点；`summary.md` 是精简的产物/诊断摘要，不再包含 AI/CI 操作说明；`connections.tsv` 保留为完整连接表。
- 构建日志输出 cfg/RTL 文件数量、生成文件变化统计（generated/changed/unchanged/removed）与分组诊断；UI 构建弹窗复用同一份 `log` 并展示文件统计。
- UI 连接比较（四页：模块工作台 / 连接总表 / 项目与检查 / 连接比较）：
  - `连接比较` 页（`view-compare`）只比较两个工程目录；目录 A 留空表示当前源目录，目录 B 填旧版本/另一工程（相对路径按当前工程解析），`POST /api/compare-folder` → `ProjectSession.compare_external_dirs` → `service.compare_projects`。结果统一为 `status / summary{counts} / tops / changes[{top,kind,endpoint,message,old,new}]`，用共享 `diff-table` 展示（类型/顶层/端点/旧值/新值/说明），带搜索、类型/顶层筛选与 100 行分页；导出 CSV / 独立 HTML 通过 `POST /api/compare-export`（`limit=None` 输出完整结果，不写磁盘、不下临时文件）。
  - `查看改动`（`#btnDiff`，无改动时置灰，仅草稿 vs 磁盘源目录）包含 `配置文本改动` 与 `连接关系变化` 两个页签；后者懒请求 `/api/compare-draft`（`draft_connection_diff`）并复用同一结果结构与表格格式、筛选/分页与导出（CSV / HTML）。
  - 草稿无效显示诊断；磁盘变更时草稿比较返回 409；请求带序号/修订号丢弃过期响应。导出内容为 UTF-8 BOM CSV 或内联 CSS、无脚本无外链的单文件 HTML。

## 7. 工作台会话与层级操作

`ui/session.py::ProjectSession`：

- 加载 `ProjectDesign`，选择 active top（多顶层可切换），保存源文件快照哈希做外部修改检测；
- UI draft 是 active top 的扁平风格展示投影（`top.x`/leaf path/裸 wire），由 `ui/draft.py::build_flat_config_from_draft` 直接构造成内存 `ConfigModel`（不再序列化为旧扁平 cfg 再重新解析），随后走 `elaborate_config` / `flatten_design`；
- `ui/draft.py` 负责 draft 提取/清理/直接 ConfigModel 校验与行级诊断映射；`ui/canonical.py` 是唯一 canonical 块渲染/owner 文件写回入口；`ui/payload.py` 生成 hierarchy/endpoints/row_meta/source_loads；`ui/transactions.py` 负责原子写与快照；`ui/session.py` 只做会话编排与层级操作；
- 保存时把 draft 转换回路径式 canonical statements，并按 owner 文件平铺写回：
  - block-local connect LHS；output 注释由全连接推导；
  - 顶层端口/线网按需写成显式 `port`/`wire`；
  - 仅重写包含 active top 的 cfg 文件，其它顶层文件字节不变；
  - digest 门禁、冲突 409、失败回滚。
- 层级操作直接操作 `TopStatements` 并对所有 IP 路径与连接 `PathRef` 做确定性前缀改写：
  - `add_instance`：校验父层级为已有 Hierarchy 前缀、路径无冲突、`from` 文件在 `rtl.f`、模块存在、参数可求值；在所属 module 的平铺 cfg 中写入 ip 块；
  - `encapsulate`：在父层级下插入新路径段并移动选中直接子节点的全部 IP 路径/连接引用；
  - `unwrap`：删除 Hierarchy 路径段（拒绝 IP leaf），改写所有引用；
  - `delete_instances`：删除匹配路径前缀的 IP 声明及相关连接；若删空 active top 则清空其语句并删除 cfg（切换剩余顶层，拒绝删除最后一个顶层）；
  - 每次操作前备份、写后重新加载完整项目校验，失败恢复快照。
- HTTP server 通过 allowlist 暴露操作；`open-module` 复用为顶层切换。

## 8. 安全与展示

- Loopback-only HTTP + token + Host 校验 + CSP + 静态白名单；无报告托管页面/路由；`open-report` 固定打开 `out/report.html` 且无参数。
- 报告保持离线/静态：除 `report/signals.html` 的本地搜索 JS 外零脚本、零内联 `style=`、零外部资源。
- 源码以 Apache-2.0 在 GitHub 公开仓库 `Zhangfan-io/autointeg` 发布（Gitee 为镜像仓库）；`assets/` 下为全屏工作台截图（GIF + PNG）。演示信息来自脱敏后的 `soc_demo`：顶层、模块、实例、端口、文件路径全部替换，RTL 为等端口 stub。
