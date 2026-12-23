# Corridor 侧室双局独立诊断归档

[原始说明](DIAG_SIDEROOM_20261224/README.md) · [对照表](DIAG_SIDEROOM_20261224/comparison.csv) · [完整清单](DIAG_SIDEROOM_20261224.sha256)

本目录为两局独立诊断，不计入正式 162 局，未改动原始回执、路径字符串、换行及空白。目录名为迁移标签，实际身份沿用 DIAG_SIDEROOM_ufyo1cSi_O12 和 DIAG_SIDEROOM_ufyo1cSi_JDA。两个进程退出后的 control.sock 为无内容的 Unix 套接字，仅留本地。src 为历史隔离副本，禁止用于正式实验。容器镜像、外置部署和世界资源不在原目录内，身份见 runtime_environment_comparison.json、src/scripts/eval49/deployment.sha256 及两局 host.json。

在本说明所在目录执行以下离线检查。

```bash
cd DIAG_SIDEROOM_20261224
sha256sum -c ../DIAG_SIDEROOM_20261224.sha256
sha256sum -c SHA256SUMS
```

REPORT_SUMMARY。迁移前清单覆盖 640 个普通文件，迁移后逐项校验 640/640，原有关键清单 5/5，两项退出码均为 0。交付仅验证归档字节完整性，不重新执行 ROS 或重新判定科研资格。完整离线验证仅依赖清单和 sha256sum。

RUNTIME_DEPENDENCY_GIT_COVERAGE: PASS

ACCEPTANCE_EVIDENCE_INTEGRITY: PASS
