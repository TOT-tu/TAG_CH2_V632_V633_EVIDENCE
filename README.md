# 第二章 V6.32 / V6.33 工程证据

此仓用作原始证据存档。V6.33 在 87023 后停批，正式 0/60，不授予恢复权限。

- [V6.33C 工程复验](TAG_CH2_V633C/) 按实际顺序为 87026 就绪失败未 Start、87028 B2-O 返航成功但策略字段不一致、87027 B1-J 返航成功但清理失败，批次 HOLD。正式 0/60。参见 B2O.endpoints、B1J.hold、guard.log 和原始 runs。guard.log 为全模拟信号调用，非真实信号追踪。只读核验用 `sha256sum -c TAG_CH2_V633C.sha256`。未包含可重建的工作区和安装树，源码版本见 freeze。不要重放启动脚本。
- [V6.32 六起点及独立超时演练](TAG_CH2_V632/) 含 87014–87020。
- [V6.33 工程试运行](TAG_CH2_V633/) 含 B1-J 87021、C0-J 87022、B2-O 87023。
- [87023 原始日志与终态](TAG_CH2_V633/runs/B2O_87023/episode/) 配合 early、middle、late 三份 jsonl.gz 以及 blocked.py 离线核对。勿运行 run、next、drill 或 ROS 启动脚本。
- [完整目录下载](https://github.com/TOT-tu/TAG_CH2_V632_V633_EVIDENCE/releases/tag/v632-v633-archive) 包括 V6.32 的 source、explorer、deploy、ws/build，这四个目录的完整内容在压缩包中，部署清单另在 Git 保留。排除克隆的 .git 管理目录。冻结源码身份见 TAG_CH2_V632/freeze。二进制只作存档。

将 Release 的全部附件下载到新的空目录。V6.32 压缩包分为 21 卷，V6.33 为单包。下面命令在证据仓库根目录执行。

```bash
mkdir downloads
gh release download v632-v633-archive -R TOT-tu/TAG_CH2_V632_V633_EVIDENCE --dir downloads
(cd downloads && sha256sum -c parts.sha256)
cat downloads/TAG_CH2_V632.tar.zst.part-?? > TAG_CH2_V632.tar.zst
cp downloads/TAG_CH2_V633.tar.zst .
sha256sum -c archives.sha256
mkdir unpacked
for v in TAG_CH2_V632 TAG_CH2_V633; do
  tar --zstd -xf "$v.tar.zst" -C unpacked
  (cd unpacked && sha256sum -c "../$v.sha256")
  (cd "unpacked/$v" && sha256sum -c runs.sha256 key.sha256)
done
```
