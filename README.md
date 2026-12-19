# 第二章 V6.32 / V6.33 工程证据

此仓仅用作原始证据的私有存档。V6.33 在 87023 后停批，正式 0/60，不授予恢复权限。

- [V6.32 六起点及独立超时演练](TAG_CH2_V632/) 含 87014–87020。
- [V6.33 工程试运行](TAG_CH2_V633/) 含 B1-J 87021、C0-J 87022、B2-O 87023。
- [87023 原始日志与终态](TAG_CH2_V633/runs/B2O_87023/episode/) 配合 early、middle、late 三份 jsonl.gz 以及 blocked.py 离线核对。勿运行 run、next、drill 或 ROS 启动脚本。
- [完整目录下载](https://github.com/TOT-tu/TAG_CH2_V632_V633_EVIDENCE/releases/tag/v632-v633-archive) 包括 V6.32 的 source、explorer、deploy、ws/build，这四个目录的完整内容在压缩包中，部署清单另在 Git 保留。排除克隆的 .git 管理目录。冻结源码身份见 TAG_CH2_V632/freeze。二进制只作存档。

将两个 tar.zst 下载到仓库根目录后，在空目录内解包校验。

```bash
sha256sum -c archives.sha256
mkdir unpacked
for v in TAG_CH2_V632 TAG_CH2_V633; do
  tar --zstd -xf "$v.tar.zst" -C unpacked
  (cd unpacked && sha256sum -c "../$v.sha256")
  (cd "unpacked/$v" && sha256sum -c runs.sha256 key.sha256)
done
```
