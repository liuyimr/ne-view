---
name: Bug 报告 / Bug report
about: 现场用不了、数据不对、报错 —— 用这个模板，附上环境信息能大幅加快定位
title: "[Bug] "
labels: bug
---

**现象**
（一句话说清：哪个页面、哪个设备、什么时候开始的）

**环境**
- NE-View 版本：`后台 → 关于` 或 `GET /api/system/info` 里的 version
- 系统：Windows 10/11 x64？便携包还是源码运行？
- 浏览器：Edge / Chrome 版本
- 设备型号 + 协议：例如 西门子 S7-1200 + `DB1.DBD0` / 三菱 FX5U + `D100` / Modbus RTU 仪表

**复现步骤**
1.
2.
3.

**期望结果 / 实际结果**

**报错与日志**（原样粘贴，不要截图）
- 后台「操作日志」里对应的记录
- 设备管理里「测试连接」的报错
- `cd backend && ..\runtime\python.exe -u selftest.py` 的结果（如果和驱动有关）

**补充**
（网络拓扑、是否经过交换机/VPN、点位数量、是否多台设备同时离线等）