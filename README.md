# NE-View · 工业数据大屏

<p align="center"><img src="docs/images/logo-banner.png" alt="NEWE" width="380"></p>

<p align="center">
  <img src="https://img.shields.io/badge/license-Apache--2.0-blue.svg" alt="license">
  <img src="https://img.shields.io/badge/python-3.13-3776AB.svg" alt="python">
  <img src="https://img.shields.io/badge/platform-Windows%20%7C%20Linux-lightgrey.svg" alt="platform">
  <img src="https://img.shields.io/badge/vue-3-42b883.svg" alt="vue">
</p>

<p align="center"><b>中文</b> · <a href="README.en.md">English</a></p>

一套能直接上现场的工业数据大屏：**拖拽式组态编辑器 + 多屏展示 + Web 配置后台 + 写值审计**。
后端 Python + FastAPI，前端纯静态（Vue 3 + ECharts，无 npm、无构建、无 Docker、无数据库服务）。

- **拷过去就能跑**：便携包自带 Python 运行时，双击 `start.bat` 启动，目标电脑什么都不用装、不用联网。
- **拖拽就能画**：1920×1080 真实坐标画布，组件从组件库拖进画布，8 个手柄改尺寸，吸附对齐、撤销重做、多屏翻页轮播。
- **点了真能控**：大屏上可以直接下发设定值，每次写值都落操作审计（谁、何时、哪个点位、写了多少、回读多少）。
- **地址不用背**：新增点位时点地址旁的 `?`，按当前驱动弹出写法清单（`40001` / `DB1.DBD0` / `D100` / `ns=2;s=...`），点一行就填好，附现场常见坑。

![大屏](docs/images/大屏.png)

---

## 一、快速开始

### 方式 A：下载便携包（推荐，零依赖）

1. 到 [Releases](../../releases/latest) 下载 `ne-view-v1.2.1-win64.zip`（约 26 MB，已含 Python 运行时）。
2. 解压到任意目录（**整个文件夹一起解压**，路径不要有中文以外的特殊字符问题不大）。
3. 双击 `start.bat`，浏览器打开 `http://127.0.0.1:8000/`。

默认账号 `admin` / `admin123`，首次登录后请在「系统设置 → 修改密码」改掉。

### 方式 B：从源码运行

需要本机已装 **Python 3.10+**（推荐 3.13）：

```bat
git clone <本仓库地址> ne-view
cd ne-view
install.bat            :: 建 .venv 并离线安装依赖（也可 python -m venv .venv 后 pip install -r backend\requirements.txt）
start.bat 8000
```

Linux / macOS：

```bash
python3 -m venv .venv && . .venv/bin/activate
pip install -r backend/requirements.txt
python backend/run.py 8000
```

> 端口可自定义：`start.bat 8080` 或 `python backend/run.py 8080`；端口被占用时会自动顺延并打印实际地址。

| 入口 | 地址 | 说明 |
| --- | --- | --- |
| 大屏 | `/` | 展示页，`?screen=2` 直接开第二屏 |
| 可视化编辑器 | `/editor` | 拖拽编排，所见即所得 |
| 配置后台 | `/admin` | 设备、点位、报警、日志、设置 |
| 健康检查 | `/health` | 运维探活用 |

> 仓库：<https://github.com/liuyimr/ne-view> · 问题反馈请走 [Issues](../../issues) · 安全问题请发邮件（见 [SECURITY.md](SECURITY.md)）

## 二、功能

- **组件库**：数值卡、趋势曲线、仪表盘、环形图、柱状图、数据表格、状态灯、报警列表、控制组件、文字标题。
- **拖拽编辑器**：像素级定位、6px 吸附、对齐辅助线、8 向缩放、方向键微调、`Ctrl+D` 复制、`Ctrl+Z/Y` 撤销重做、`Ctrl+S` 保存、一键预览。
- **多屏**：新建 / 复制 / 重命名 / 删除，底部翻页条、`←` `→` / `PageUp` `PageDown` 翻屏、`Home` `End` 跳首末屏、按屏设置轮播秒数。
- **报警**：四级阈值（高高 / 高 / 低 / 低低）、实时报警栏、后台报警记录可筛选。
- **历史**：按间隔采样入库，后台曲线回溯，按天自动清理（默认 180 天），单文件 SQLite。
- **写值 + 审计**：登录后在大屏上下发，下发即回读校验，成败都留痕，可导出 CSV。
- **运维**：配置 JSON 导出/导入、驱动自检（`backend/selftest.py`）、开机自启脚本、整目录迁移。

## 三、支持的设备

| 驱动 | 适用设备 | 地址写法示例 |
| --- | --- | --- |
| 西门子 S7 | S7-200 SMART / 300 / 400 / 1200 / 1500 | `DB1.DBD0` `DB1.DBW2` `DB1.DBX4.0` `MW10` `VW100`（200 SMART） |
| 三菱 MC | FX5U / Q / L / iQ-R（3E 二进制帧） | `D100` `M100` `X0` `W1A` `D1A0` |
| 欧姆龙 FINS | CJ / CS / CP / NJ（TCP 9600，可选 UDP） | `D100` `D100.3` `W1.02` `CIO100` `H10` |
| Modbus TCP | PLC、仪表、变频器、网关（502） | `40001` `30001` `00001` `HR10` |
| Modbus RTU | RS-485 / RS-232 设备（USB 转 485 亦可） | 同上 |
| OPC UA | 开了 OPC UA 的 PLC、CODESYS、楼控网关 | `ns=2;s=通道1.设备1.温度` |
| 模拟设备 | 没有真机时调试大屏（正弦 / 随机 / 常量 / 计数） | `sine(68,14,120)` `const(1)` `bool(0.85)` |

驱动是**插件式**的：新增一种设备 = 在 `backend/app/drivers/` 写一个模块 + 注册一行，采集引擎、后台表单、前端都不用改。

**通讯侧优化**：三菱按软元件分组批量读（32 个 D 寄存器 1~2 帧）、欧姆龙相邻字自动合并（≤16 间隔 / ≤128 字整块）、西门子连续 DB 块合并、Modbus 按寄存器类型批量（≤125/帧）。

链路是否通，可以先跑自检——它会在**本机拉起模拟的 Modbus / S7 / 三菱 MC / 欧姆龙 FINS / OPC UA 服务端**，真连真读真写：

```bat
cd backend
..\runtime\python.exe -u selftest.py
```

## 四、编辑器与多屏

`/editor` 的画布就是大屏的 1920×1080 真实坐标，拖到哪儿大屏上就在哪儿。

![编辑器](docs/images/编辑器.png)

| 操作 | 做法 |
| --- | --- |
| 加组件 | 从左侧组件库把卡片**拖进画布**，落点即位置；也可单击卡片加到画布中间 |
| 移动 / 吸附 | 拖动组件，靠近其它组件自动吸附并出现青色辅助线 |
| 改尺寸 | 选中后拖 8 个手柄 |
| 微调 | 方向键 1px，`Shift` + 方向键 10px |
| 复制 / 删除 | `Ctrl+D` / `Delete` |
| 撤销 / 重做 | `Ctrl+Z` / `Ctrl+Y`（80 步） |
| 保存 / 预览 | `Ctrl+S`；顶部「预览」新窗口打开真实效果 |

多屏：顶部标签即屏列表，大屏底部翻页条（鼠标移到底部浮现）；投屏器可直接钉某一屏 `http://IP:8000/?screen=2`。

![第二屏](docs/images/大屏-第二屏.png)

## 五、写值与操作审计

1. 点位管理里给需要下发的点位勾选「**可写**」（BOOL 变开关，数值变「设定」按钮）。
2. 大屏右上「操作登录」，登录一次即可（可勾「30 天免登录」）。
3. 下发后立刻**回读校验**：值没变会提示"可能被 PLC 程序覆盖或写入地址不对"。

![写值](docs/images/大屏-写值.png)

审计表（后台「操作日志」）记录：登录成功/失败、写值成功、写值失败（含原因），字段有用户、IP、点位、设备、写入值、回读值、时间；180 天自动清理，可筛选、可导出 UTF-8 BOM 的 CSV 直接给 Excel 打开。

![操作日志](docs/images/后台-操作日志.png)

> 写值接口 `POST /api/tags/{id}/write` 同样要求登录令牌且点位可写；采集与写值使用独立连接，写值不会让曲线断点。

## 六、目录结构

```
ne-view\
├─ start.bat               启动（便携包内直接可用）
├─ install.bat             环境自检 / 建 .venv 装依赖
├─ 设置开机自启.bat / 取消开机自启.bat
├─ runtime\                便携 Python 3.13 + 依赖（仅便携包，git 中不含）
├─ backend\
│  ├─ run.py               入口：python run.py 8080
│  ├─ selftest.py          7 类驱动通讯自检（自带模拟服务端）
│  └─ app\                 main / api / engine / db / security / drivers
├─ web\                    纯静态前端（index 大屏 / editor 编辑器 / admin 后台）
│  ├─ vendor\              Vue 3、ECharts 5（本地文件，不联网）
│  └─ img\                 LOGO、图标
├─ data\                   运行数据（自动生成，git 不含）
│  ├─ ned.db               配置 + 历史 + 报警 + 审计
│  └─ secret.key           令牌密钥（首次运行生成）
└─ docs\                   技术方案与现场对接文档、截图
```

数据与备份：所有内容都在 `data/ned.db` 一个文件里，**整个目录拷走即迁移**；也可以后台「系统设置 → 导出配置 JSON」（只含设备/点位/组件）。

## 七、配置

改端口：`start.bat 8080`。其它用环境变量（都有默认值，一般不用动）：

| 变量 | 默认 | 说明 |
| --- | --- | --- |
| `NED_PORT` | 8000 | 监听端口 |
| `NED_HOST` | 0.0.0.0 | 监听地址（只想本机看可设 127.0.0.1） |
| `NED_DATA_DIR` | `data/` | 数据目录 |
| `NED_TOKEN_TTL` | 86400 | 登录令牌有效期（秒），最长 365 天 |

## 八、常见问题

| 现象 | 处理 |
| --- | --- |
| 双击 bat 一闪而过 | 开个 cmd 手动运行看报错；确认 `runtime\` 目录在（便携包）或 `.venv\` 已建 |
| 端口 8000 被占用 | 自动顺延到 8001、8002…，看窗口打印的实际地址；也可指定端口 |
| 设备一直离线 | 后台「测试连接」看报错，再对照 `docs/技术方案与现场对接.md` 里 PLC 侧设置（S7 的 PUT/GET、MC 协议、FINS 端口、OPC UA 端点） |
| Modbus 值不对 | 基址差 1（`40001` vs `HR0`）、类型选错（32 位要 int32/float32）、字序试 `low` |
| 三菱读不到 | GX Works3 里启用 SLMP / MC 协议、端口 6000、3E 帧、二进制 |
| 欧姆龙读不到 | CPU 以太网参数开 FINS/TCP 9600；本机节点号与 PLC 的 `da1` 对齐 |
| 大屏留边 | 按 1920×1080 设计等比缩放，建议显示器 1920×1080 + 浏览器 F11 |
| 忘了密码 | 停服务，用 SQLite 工具把 `users` 表那一行删掉，重启会用默认账号重建 |

## 九、参与

- 提交前请先开 Issue 说明场景（现场型号、协议、报错原文），便于复现。
- Bug 请附：版本、`/api/system/info` 输出、后台「操作日志」里的报错、驱动自检结果。
- 新驱动欢迎 PR：参考 `backend/app/drivers/simulator.py`（最短）与 `modbus.py`（最全）。

## 十、许可与免责

本项目以 **Apache License 2.0** 开源，可免费商用，请保留版权与许可声明。"NE / 新易科技 / NEWE" 名称与 LOGO 不在授权范围内。
第三方组件许可见 [THIRD_PARTY_LICENSES.md](THIRD_PARTY_LICENSES.md)，安全边界见 [SECURITY.md](SECURITY.md)。

> **工业现场注意**：本软件按"现状"提供，不附带任何担保。写值操作会真实改变设备状态，上线前请自行完成联锁、急停、权限与联调确认；因使用本软件造成的设备损坏或生产事故由使用者承担。默认无 TLS、无角色级授权，**请勿直接暴露到公网**。

---

**新易科技工作室（NEWE）** · Liuyi · yimr@sohu.com · 工业自动控制 / 楼宇智能化 / 数据采集与可视化