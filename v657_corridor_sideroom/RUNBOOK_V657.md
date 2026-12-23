# V657_CORRIDOR_SIDEROOM 补充工况

独立补充对照。两起点 SR_LL、SR_UR 各配 V6.51 C0 的四颗种子，每对 O12 和 J-DA 各一次，区组内交替先后，两个起点反序。排程见 config/schedule.csv。不得写入 runs_162.csv，不把旧诊断样本并入本组。LL 的 20264814 已用于探索性诊断，写作须披露。

继承 V6.51 的 d85aaaad01f380b2b8d80b83556b2e09cd322770 与冻结部署。单容器无头，600 s 墙钟限制、100 次导航上限、J-DA 450 次查询。Start 前要求实际出生位姿、雷达、时钟、地图、TF、persistent lifecycle、双次稳定检查及参数读回全部通过。原生返航和控制器不变。旁路记录原 TF，不将定位估计写成世界真值。

每槽仅一次 Start。仅已确认未 Start、无动作且完整清理的合规冷启动失败可自动换号一次，编号加 100。每局间隔至少 20 秒。真实科研失败保留，严禁重跑。工程 HOLD 立即停，保留 status.json、日志、登记和回执，人工审阅后另作决定。两局不并行，不手拼容器命令。

口径沿用原 ROI ≥99%、配准 P95 0.20 m 及返航，0.15 m 作为敏感性。配对差方向 J-DA 减 O12，按起点与合并分列。连续效率指标仅纳入成功样本，配对仅纳入双方成功的完整对。超时无探索末图时保留真实末帧，不补造完成时间。

原合并检查 STARTS_NOT_IN_SAME_TRAVERSABLE_COMPONENT 保留在 config/geometry_audit.json。SR_UR 室内不属于固定 ROI，覆盖率只代表原 28,527 格，不能证明室内扫全。独立确认出生净距和门洞，右上两侧 0.74 m 通道的保守几何净余量约 0.023 m，不保证导航可通行。config/door_clearance.json 中折线仅用于检查，不向导航器提供路径。

工作目录为 /home/robot/V657_CORRIDOR_SIDEROOM。入口为 src/scripts/eval49/batch.py，使用 check、run 和 summary 模式，限定 --scene corridor，run 另需 --authorized。已启动槽位不得手动重复。结批后只读复验使用 python3 -B src/scripts/eval49/batch.py summary --scene corridor 输出到独立 JSON。已有 summary.json 时，可在副本中运行 python3 -B extract.py 和 python3 -B paired_stats.py。对原始包先执行 sha256sum --quiet -c SHA256SUMS。副本重建压缩包时须使用不含旧清单及旧压缩包的输出树，运行 python3 -B package.py。

出室判据采用出生锚定的连续 TF 世界估计，机器人中心进入 |y| < 1.9 m 的走廊并持续至少 0.30 s。返室要求返航成功且终点回到同侧 |y| > 2.1 m 的房内横向范围。reentered_after_exit 另要求先出室、最后连续在室内至少 0.30 s。判据仅做旁路统计，不改成功判定。实际过门受 SLAM 误差影响。停滞以 NO_PROGRESS_MEMORY、控制器 Failed to make progress 与逐目标反馈恢复峰值分列，不将恢复次数视为卡死次数。
