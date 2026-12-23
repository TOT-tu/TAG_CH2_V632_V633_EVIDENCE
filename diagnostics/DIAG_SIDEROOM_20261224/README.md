# DIAG_SIDEROOM 双局诊断
本目录独立于正式数据。运行入口为 d85aaaad01f380b2b8d80b83556b2e09cd322770 的隔离副本，具体变化见 runtime_environment_comparison.json，对比 original.sha256 与 src/scripts/eval49/freeze.sha256。不得用此副本跑正式批次。仅 O12 与 JDA 各一次，0 恢复。两个预检容器、两个运行容器、两次 Benchmark、各一次 Start，17 个导航终态，JDA 60 次在线规划查询，0 额外参考查询。日志与回执见 runs，全部清理。预检及验收见 check.log、audit.txt、comparison.csv。
 
route.py 在 odom 到 base_footprint 的时间戳上插值 map 到 odom 的平移和展开后的偏航。用实测初始位姿与起始 TF 映射至世界系，输出 *_route.csv，属于定位估计，不是真值。以 y 超过 ±2.10 m 作为侧室越线提示，右下室 JDA 仅贴门。里程仍使用冻结采集器 /odom。两局均从左下室出发，O12 先向西，再向东至右上、右下，返回左上入口附近长时间停滞。JDA 向东至下中、右下门、右上，再向西至左上另一侧入口。两局均首次返航，区别主要来自第七目标的恢复等待。单区组不能推断方法总体优劣。
