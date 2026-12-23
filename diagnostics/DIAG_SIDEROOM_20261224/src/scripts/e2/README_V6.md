# V6 实验入口与脚本边界

本文只说明当前新版 V6 的离线与正式入口，不改变任何算法合同。

## 正式生产链

正式 Bookstore/Corridor 包装器的唯一链路是：

```text
run_ch2_formal_bookstore.sh
  -> capture_e2_runner.py
  -> run_e2_experiment.sh
  -> scripts/e1/run_e1_online.sh
  -> E1 指标与外层清理
```

包装器支持 `--offline-preflight`、`--preflight`、`--readiness-only`、`--real-execution-authorized` 和校准模式。真实运行仍受当轮运行合同、G0–G8、安全门禁和起点授权约束。当前 B2、C0、C1、C2 尚未取得正式 Start 授权。`--readiness-only` 不发送 Explorer Start，不等于正式实验。

## 五种方法与参数合同

| 标识 | 策略 | 说明 |
|---|---|---|
| O | `original` | 原生 MRTSP 合同 |
| P | `full_plancost_dp` | FULL_PLANCOST + DP |
| A | `full_plancost_da` | FULL_PLANCOST + DA |
| D | `full_plancost_direction` | FULL_PLANCOST + direction |
| J | `full_plancost_da_direction` | FULL_PLANCOST + DA + direction |

P/A/D/J 使用新版完整有向规划关系、最大可行视距和对应评分参数。不得套用旧版有限预算路径代价精化方案。方法名、场景、起点、重复、种子和 `plan_key` 必须来自冻结计划，不能用临时工程参数替换正式行。

## 依赖与边界

- `scripts/e1/` 是参数、Persistent GetState、启动、观察和清理门禁链，不能按历史编号删除。
- `scripts/e2/config/`、`multistart_contract.py`、`prepare_multistart_spawn.py`、`validate_ch2_formal_bookstore.py` 和 `check_and_reserve_run_identity.py` 是正式入口依赖。
- `navigation_terminal_classification.py` 是离线终态分类共享模块。`audit_75001_frontier_navigation.py` 继续导出同名函数以保持历史兼容。
- `formal_runtime_environment.py` 只解析 Docker inspect JSON 并执行 G0 环境比较。它不连接 Docker，不启动 ROS，也不清理容器。
- `scripts/c2/`、`scripts/c3/`、`scripts/verification/`、历史 C++ 探针、旧阶段报告和 Explorer 录制/回放原件本轮不删除。文件名没有被证明等于无用依赖。

## 模式不可混用

离线预检不会启动 Gazebo 或发送 Start。独立 readiness-only 只验证就绪链并在完成后清理。正式实验必须使用当前冻结的生产链，一局一次 Start，一局独立容器。不得用旧 Pilot、历史固定编号或旧部署证据替代当前链路。

本文件是入口索引，不授予运行、补跑、提交或推送权限。

O 使用 M=12、K=8，关闭候选导出。P/A/D/J 使用 M=4、K=3、每批 16、每局 450、决策上限 150，近优带 0.1，方向权重 0.2，候选增益指数默认 0。只开放 Bookstore S0/S1 真实入口。校准 --calibration-preflight 和 --calibration 限旧 ours，工程标记 --engineering-pilot 限预检与真实模式。旧 heuristic、ours、analyze_bookstore_motion.py 与 evaluate_79021_coverage_v2.py 仅作历史参考。保留 scripts/c4/check_and_reserve_run_identity.py 的全局查重。本轮物理删除 0。
