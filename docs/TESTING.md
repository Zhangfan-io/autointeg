# autointeg 测试策略（2.0）

## 1. 测试原则

- 路径式 cfg 块语法、局部 LHS、output 推导注释、顶层端口推导与按需 RTL 解析必须有独立断言，不依赖旧扁平 cfg。
- 构建/校验/compare/baseline 均以项目文件夹为入口测试真实 CLI 路径。
- 报告静态安全与工作台 HTTP 安全作为硬约束；层级操作测试检查实际文件内容与失败回滚。
- 内部 flat `ConfigModel` 仅作为编译中间表示被引擎单元测试覆盖；它不代表对外接受的源格式。

## 2. 当前测试层次

- **核心内部引擎**：表达式/常量求值、参数、位宽、inout/part-select、naming 算法、baseline 编解码与比较、随机配置、pyslang 前端、内部 flat parser/elaborator 单测、Yosys golden 仿真。
- **路径项目核心**（`test_project_core.py`）：
  - 嵌套路径推导、隐式 Hierarchy/顶层、多 module 单文件 `from`、参数宽度、inout、显式 `port`/`wire`；
  - ip block 局部 LHS 展开（含位选）、块内层级 LHS 报 `E_CFG_SYNTAX`、output 注释被忽略且 output 负载由 RHS 推导；
  - 表达式上下文中顶层端口推导、歧义错误；
  - lazy 解析（未引用 broken RTL 不打开）、无 `.autointeg` 缓存、错误码、`project_content_sha256` 覆盖 `rtl.f` + design cfg。
- **投影与直接校验**：`ui/draft.py::build_flat_config_from_draft` 直接构造内存 `ConfigModel`，不经过旧扁平 cfg 文本；错误码通过合成行映射回 UI 行；`ui/canonical.py::render_non_top_fragment` 对共享多顶层 cfg 保持 canonical 块格式；`ui/session` 保存/层级操作保持 owner 文件平铺分散。
- **CLI 与产物**（`test_project_cli.py`）：
  - CLI 命令/选项面、lift 纯 RTL 初始化（原地/`-o` 分离目录）、不覆盖已初始化、失败零写入、缺 `rtl.f` 硬错误；
  - filelist 嵌套/incdir/define/重复路径/from 成员检查；
  - baseline 门禁、报告状态 current/stale、失败 build 保持 `out/`/build-state 原样；
  - 多顶层同时生成、多顶层 baseline 门禁、两个项目目录的连接关系 compare（忽略 cfg 排版与层级分组，driver 变化/端点路径变化可检出）、确定性字节一致、`naming shortest` 等价 baseline、构建不写 `.autointeg/versions`。
- **表达式与连接比较**（`test_project_expressions.py`、`test_project_compare.py`）：
  - 标准 Verilog 归约运算符 `& ~& | ~| ^ ~^ ^~` 的解析/渲染/常量折叠；`{a, ~b}`、`{a[6], a[7]}` 与归约表达式可构建 wrapper 并通过 pyslang 语义编译；
  - 两目录 compare 的 EQUIVALENT/DIFFERENT 输出、无效项目诊断、baseline 仅比较连接关系。
- **工作台会话与层级操作**（`test_project_ui.py`）：
  - payload/层级/端点、连接编辑校验与 diff、digest 保存门禁、非法草稿/外部修改零写入；
  - 保存保持平铺分散 cfg（`top.cfg`/`wrap.cfg` 不被合并），canonical 块格式含局部 LHS、input/inout 方向/宽度注释与 output 负载注释；
  - 添加实例（参数/文件成员/冲突/父层级/非法名/在 module cfg 中生成块与 output 注释）、encapsulate 路径与连接改写、unwrap 拒绝 IP leaf、删除子树/删空顶层删除 cfg/选新顶层/拒绝删除最后顶层、多顶层切换；
  - 草稿连接关系差异 `draft_connection_diff`：不同 driver 报告 changed_driver（old/new）、仅 naming 差异仍 equivalent、无效草稿 invalid、磁盘外部修改冲突；独立 `compare_external_dirs`：两目录一致/驱动差异/顶层变化、相对路径、无效目录与缺 B 报错；导出 `export_connection_diff` 的 CSV（UTF-8 BOM）/离线 HTML（无脚本无外链）与非法格式；HTTP `/api/compare-draft`、`/api/compare-folder`、`/api/compare-export` token/Host/400 校验。
- **IP-XACT 2014 导出**（`test_ipxact_export.py`）：
  - `examples/demo_soc` 导出 9 个 component（3 wrapper + 6 唯一叶子 IP），VLNV 默认值与 CLI 覆盖；
  - `xml.etree.ElementTree` 断言命名空间、顶层 28 端口的方向/位宽（`gpio_pad` inout `[7:0]`）、与 `ResolvedIp` 一致的叶子端口/参数/文件集、`<vectors><vector>` 2014 结构；
  - 连续导出字节一致（UTF-8/LF/2 空格、无 CRLF）、特殊字符转义；
  - 不存在/无效工程返回 1 且不创建输出；`E_IPXACT_WIDTH_UNRESOLVED` 诊断；模块名去重与非常量参数跳过；
  - CLI `export-ipxact` 成功/失败/用法错误（退出码 0/1/2）；默认 `build_project` 输出集合、manifest、build-state 不受导出影响。
- **IP-XACT 2014 Design 导出**（`test_ipxact_design.py`）：
  - `examples/demo_soc --design`：9 component + `demo_soc.design.xml`；2 个 `componentInstances`（`u_periph`→`demo_soc__h_u_periph`、`u_subsys`→`demo_soc__h_u_subsys`）；28 条 `adHocConnections` 与顶层 wrapper 的 30 个内部端口/28 个顶层端口一一对应（`clk`/`rst_n` 共享网络、`gpio_pad` inout、`u_subsys.u_fifo_din`↔`uart_tx_data` 等断言）；
  - 连续导出字节一致（UTF-8/LF/2 空格）；默认 component-only 导出与默认 `build_project` 输出/manifest/build-state 不受 `--design` 影响；
  - 临时工程覆盖：常量 slice/bit-select/`+:` part-select → `partSelect`、内部 wire 合并、`1'b0`/`1'b1` → `tiedValue`、交叉位选不被错误合并为向量连接、中间层级 wrapper 实例与 wrapper 端口连接；
  - 不支持表达式（拼接、复制、取反、位运算、归约、三目、多位常量）默认报告 `E_IPXACT_UNSUPPORTED_EXPR`（带 cfg 文件:行号、端点、表达式）并 exit 1 零写入（已有输出目录不被修改）；`_classify_cfg_expr` 覆盖动态位选/非常量 part-select；`--allow-partial` 跳过并在 skipped/stdout 汇报；
  - 顶层直属实例非默认参数覆盖 `E_IPXACT_UNSUPPORTED_PARAM`；CLI `--design`/`--allow-partial` 汇总与用法错误（exit 2）；多顶层各生成 design 且引用各自 wrapper/leaf component。
- **IP-XACT 2014 Component 一致性校验**（`test_ipxact_verify.py`）：
  - `export-ipxact` 生成的 demo_soc 9 个 component 全部 `OK`、exit 0、0 error/0 warning，details 含名称/文件/VLNV/状态；带 design XML 的目录仍通过并产生 `I_IPXACT_SKIPPED_DESIGN` info；校验前后工程与输出目录字节不变；
  - 端口篡改：方向（`dout out→in`）、位宽（`[7:0]→[15:0]`）、等宽不同 range（`[7:0]→[8:1]`）、缺端口、额外端口 → `E_IPXACT_MISMATCH`（含 component/port/期望/实际/文件名）exit 1；端口顺序反转不算错误；
  - 删除 component → `W_IPXACT_MISSING_COMPONENT` 默认 warning/exit 0，`--strict` 升为 error/exit 1（诊断码不变）；单个 XML 文件输入时其余 8 个 component 报 missing；
  - 参数改值/删除 → `W_IPXACT_PARAM_MISMATCH` 默认 warning、`--strict` 升为 error；Verilog 字面量 `8'h08` 数值等价通过；非字面量 `BASE_WIDTH*2` 跳过不误报；`parse_literal` 单测覆盖十进制/0x/0b/Verilog 字面量与非字面量；
  - 损坏 XML、错误根元素/namespace、缺 VLNV → `E_IPXACT_PARSE`（带文件名/位置，不抛栈）；不存在目标 → `E_FILE_NOT_FOUND`；工程无效 → exit 1 且不改文件；
  - 命名空间前缀改写（`x:`）与默认 namespace 均可解析；目录递归扫描（子目录组件 + design 跳过 + 多余 IP-XACT component 忽略）；
  - CLI 输出 `OK/MISMATCH/MISSING` 汇总、诊断与退出码 0/1/2（缺参数），`--strict` 行为；默认 `build_project` / `export-ipxact` 行为与 manifest/build-state 回归不变。
- **IP-XACT 2014/2022 支持**（`test_ipxact_2022.py`，新增 7 个测试）：
  - 2014 默认输出逐字节不变：默认导出与 `--ipxact-version 2014` 完全一致，`demo_soc.xml` / `demo_soc.design.xml` SHA-256 与 2022 支持前的基线一致；
  - 2022 输出结构：namespace 为 `http://www.accellera.org/XMLSchema/IPXACT/1685-2022`（不混入 2014 URI）；component 仍为 `<vendor>/<library>/<name>/<version>/model/ports/.../fileSets/parameters`；design 的 `componentInstances` 仍用 `<componentRef>`，`adHocConnections/internalPortReference` 改用 `componentInstanceRef` 属性；`partSelect/range` 与 `tiedValue` 在 2022 输出中结构正确；
  - `verify-ipxact` 自动接受 2022 component；混合目录（部分 2014 + 部分 2022、两版 design XML 同时存在）仍 9 个 component 全部 `OK`，两份 design 均报 `I_IPXACT_SKIPPED_DESIGN`；篡改 2022 端口方向（`pad inout→in`）与位宽（`din [7:0]→[15:0]`）报 `E_IPXACT_MISMATCH`（带文件名/component/端口/期望/实际）；未知 namespace 与损坏 2022 XML 报 `E_IPXACT_PARSE`；
  - CLI `export-ipxact --ipxact-version 2022 --design` + `verify-ipxact` 闭环；默认 CLI 不带参数仍输出 2014；非法 `--ipxact-version 2020` 由 argparse 返回 exit 2；service 非法版本返回 `E_IPXACT_VERSION`、exit 1 且零写入；
  - XSD 本地校验记录（仅本地 lxml + 官方 schema，不引入项目依赖/离线测试不调用）：`examples/demo_soc` 默认 2014（9 component + 1 design）10/10 VALID；`--ipxact-version 2022` 10/10 VALID；全套测试生成的合法 XML 中 2014（468 个，含 21 design）与 2022（67 个，含 5 design）全部 VALID（唯一无效文件是测试故意构造的缺 `<version>` 组件）。
- **regtools 端到端闭环**（`test_regtools_closure.py`，新增 3 个测试）：
  - fixture 固定来自 regtools main（commit 4373988 / v1.1.0）`examples/access_kinds.ir.json --bus apb`：RTL 端口/参数从文件头与模块声明断言；2014/2022 XML 断言 namespace、VLNV `zhangfan.io/autointeg/access_kinds_apb_rf/1.0`、22 个端口（含 `paddr`/`pwdata` 使用参数名 `AW`/`DW` 的符号范围）、参数 `DW=31`/`AW=11`、fileSets 含 `access_kinds_apb_rf.v`、memoryMap/addressBlock/register 存在；
  - `export-ipxact project -o out --design`（2014 默认与显式 `--ipxact-version 2022`）生成 `reg_top.xml`、`access_kinds_apb_rf.xml`、`reg_top.design.xml`；断言 Design `componentRef` 的 vendor/library/name/version 与 regtools XML VLNV 完全一致、Design 22 条连接与版本对应属性（2014 `componentRef` / 2022 `componentInstanceRef`）、autointeg leaf/wrapper 与 regtools XML 端口方向/范围/参数口径一致，并直接比较 `collect_components` 的叶子 component 与 `load_ipxact_components` 解析结果 0 issue；
  - 闭环校验：临时目录仅放 autointeg 导出的 `reg_top.xml` 与 regtools 原始 `access_kinds_2014.xml` 或 `access_kinds_2022.xml`（不放 autointeg leaf 避免同名、不放 design XML），`verify-ipxact`（service + CLI）断言 2 个 component、0 error、0 warning、无诊断、`access_kinds_apb_rf` OK、CLI 输出 `result: OK`；验证 `verify-ipxact` 按 component 参数解析 regtools 的符号 vector 范围（`DW`/`AW`）。
- **HTTP 安全与 API**：loopback Host/token/CSP/static whitelist；project/endpoints/modules；validate/save/add-instance/hierarchy-op/open-module/build/open-report；固定报告路径；移除旧 `/api/baseline`；400/403/404/409 行为；静态前端标记与 JS 语法。
- **报告静态**（`test_project_report.py`）：单/多顶层报告链接与锚点完整、每页单一本地 CSS、无内联样式/内联脚本/外链、仅 `signals.html` 使用本地 search JS 与表单、manifest 覆盖、filelist/summary/connections.tsv、检查汇总与诊断锚点、多顶层总览/子报告链接与 wrapper `.v` 链接深度。
- **初始化与 UI 入口**：`_bootstrap_folder` 对纯 RTL 文件夹初始化，对已有 design 或 rtl.f 的不完整项目报错不扫描。

## 3. 2.0 关键修正

- 删除旧扁平 cfg/旧模块 cfg 双轨、旧 `project.cfg` 路径和旧迁移模块/测试。
- 修正 per-instance ip 块语法：connect 左侧只写局部端口；修复 canonical writer 把连接全部写成完整层级路径的问题。
- 实现 output 推导与注释展示：output 不写真实连接，canonical writer 生成推导负载注释；引入 output load index 避免 O(instances × connections) 性能退化。
- 修复分散 cfg 合并/层级子目录：默认按 IP module 平铺一个 cfg + `top.cfg`，保存/层级操作保留 owner 文件分布。
- 修复删除层级产生孤儿 cfg 变成顶层：删除/展开按路径改写并清理空文件。

## 4. regtools 端到端 fixture 再生成

`tests/fixtures/regtools_ip/` 固定 regtools main（commit 4373988 / regtools v1.1.0）由 `examples/access_kinds.ir.json --bus apb` 生成的输入，不随日常测试调用 regtools：

- `rtl/access_kinds_apb_rf.v`：`--emit rtl --bus apb` 生成的 RTL；
- `access_kinds_2014.xml`、`access_kinds_2022.xml`：`--emit ipxact --bus apb --ipxact-name access_kinds_apb_rf --ipxact-version 2014|2022` 生成的 Component（VLNV name 用 `--ipxact-name access_kinds_apb_rf` 与 RTL 模块名一致）；
- `project/`：最小 autointeg 工程（`rtl.f` + `rtl/access_kinds_apb_rf.v` + `design/top.cfg`，顶层 `reg_top` 实例 `u_reg` 连接全部 22 个端口，`check` 为 0 error / 0 warning）。

再生成命令（在 regtools 仓库根目录执行；未安装 regtools 时用 `PYTHONPATH=src`）：

```bash
PYTHONPATH=src python -m regtools generate examples/access_kinds.ir.json --emit rtl --bus apb --out <tmp>/rtl
PYTHONPATH=src python -m regtools generate examples/access_kinds.ir.json --emit ipxact --bus apb \
    --ipxact-name access_kinds_apb_rf --ipxact-version 2014 --out <tmp>/x2014
PYTHONPATH=src python -m regtools generate examples/access_kinds.ir.json --emit ipxact --bus apb \
    --ipxact-name access_kinds_apb_rf --ipxact-version 2022 --out <tmp>/x2022
```

产物位于 `<tmp>/rtl/access_kinds/access_kinds_apb_rf.v`、`<tmp>/x2014/access_kinds/access_kinds.xml`、`<tmp>/x2022/access_kinds/access_kinds.xml`；分别复制为 `rtl/access_kinds_apb_rf.v`、`access_kinds_2014.xml`、`access_kinds_2022.xml`，并把 RTL 同步复制到 `project/rtl/access_kinds_apb_rf.v`（入库 fixture 统一使用 LF 换行，Windows 下若生成 CRLF 需先转换）。若 regtools 默认 VLNV name 或输出结构变化，需同步更新 `tests/test_regtools_closure.py` 的固定断言与 fixture；`--ipxact-name` 仍必须与 RTL 模块名一致，否则 `verify-ipxact` 无法按 component name 匹配。

## 5. 验收门槛

- `python -m pytest -q` 全通过（当前 **140 passed**，含 11 个 IP-XACT Component 测试、17 个 IP-XACT Design 测试、17 个 IP-XACT 一致性校验测试、7 个 IP-XACT 2014/2022 测试与 3 个 regtools 端到端闭环测试）。
- `node --check src/autointeg/ui/static/app.js` 通过（存在 Node 时）。
- `examples/demo_soc`：`check` 0 errors / 0 warnings，`build` 成功，`report` 状态 `current`。
- 公开树脱敏：全仓无内部工程路径/真实项目名残留；公开仓库 `Zhangfan-io/autointeg` 包含中文 README、`assets/` 下的全屏工作台截图（GIF + 3 张 PNG）、`LICENSE`/`NOTICE`/`THIRD_PARTY_NOTICES.md`/`CONTRIBUTING.md`/`SECURITY.md`/`CHANGELOG.md` 等开源文件，以及 Release 的 Windows x64 / Linux x64 可执行包和脱敏演示工程 `soc_demo.zip`；Gitee 为镜像仓库。
- Release 打包（PyInstaller onedir）：Windows 包在本地验证 `autointeg check`/`build` 通过且生成文件与源码运行一致，`autointeg-ui` 页面/CSS/`/api/project` 200；CI 在 Linux 运行 `check`/`build` 并启动 `autointeg-ui` 验证首页与静态 CSS 可访问；推送 `v*` tag 时自动创建/更新 GitHub Release 并上传 zip/tar.gz 与 `SHA256SUMS`。
