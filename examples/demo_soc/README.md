# demo_soc — 合成演示工程

本目录是 `autointeg` 的确定性演示输入，不包含任何真实工程内容。它用于：

- README / 文档最小示例；
- 本地回归用例；公开展示包使用脱敏后的 `soc_demo`（展示素材见仓库 `assets/`）。
- 回归验证“平铺分散 cfg + 局部 LHS + output 自动推导注释 + 顶层端口自动推导”。

## 结构

- 顶层：`demo_soc`
- 6 个 IP 实例：`u_subsys.u_uart`、`u_subsys.u_fifo`、`u_subsys.u_timer`、`u_periph.u_gpio`、`u_periph.u_spi`、`u_periph.u_pwm`
- 2 个隐式中间层级：`u_subsys`、`u_periph`（无层级 cfg）
- 7 个平铺 cfg：`design/top.cfg` + 6 个 IP module cfg
- 28 个顶层端口（全部从连接推导，无显式 port 列表）
- 40 条连接；`check` 为 0 errors / 0 warnings

## 运行

```bash
python -m autointeg check examples/demo_soc
python -m autointeg build examples/demo_soc -o examples/demo_soc/out
python -m autointeg-ui examples/demo_soc --port 18900
```
