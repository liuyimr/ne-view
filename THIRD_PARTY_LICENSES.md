# 第三方许可说明 / Third-Party Licenses

NE-View 本身以 **Apache License 2.0** 发布（见 `LICENSE`）。本项目在源码仓库与便携发行包中分发了下列第三方组件，它们各自的许可证如下。发行时请勿删除各组件自带的许可文件。

NE-View itself is licensed under the **Apache License 2.0** (see `LICENSE`). The following third-party components are distributed with this project (source repository and portable release packages). Their licenses are listed below — do not remove the license files bundled with each component.

## 前端 / Frontend (`web/vendor/`)

| 组件 | 版本 | 许可证 | 说明 |
| --- | --- | --- | --- |
| Vue.js | 3.5.13 | MIT | 版权声明保留在 `web/vendor/vue.global.prod.js` 文件头 |
| Apache ECharts | 5.x | Apache-2.0 | 版权声明保留在 `web/vendor/echarts.min.js` 文件头 |

## Python 运行时 / Python Runtime (`runtime/`，仅便携包)

| 组件 | 许可证 | 许可文件位置 |
| --- | --- | --- |
| Python 3.13 (embeddable, Windows amd64) | PSF-2.0 | `runtime/LICENSE.txt` |
| pip 安装的第三方包（见下表） | 各自许可证 | `runtime/Lib/site-packages/*.dist-info/licenses/` |

## Python 依赖 / Python Packages

| 包 | 版本 | 许可证 |
| --- | --- | --- |
| fastapi | 0.165.2 | MIT |
| starlette | 0.x (随 fastapi) | BSD-3-Clause |
| uvicorn | 0.56.0 | BSD-3-Clause |
| websockets | ≥12 | BSD-3-Clause |
| pydantic / pydantic-core | 2.14.4 | MIT |
| pymodbus | 3.16.3 | BSD-3-Clause |
| pymcprotocol | 0.3.0 | MIT |
| python-snap7 | 3.7.0 | MIT |
| pyserial | ≥3.5 | BSD-3-Clause |
| asyncua (opcua-asyncio) | 2.2.0 | **LGPL-3.0-or-later** |
| aiosqlite | 0.22.1 | MIT |
| anyio | 4.x | MIT |
| cryptography | 51.0.1 | Apache-2.0 OR BSD-3-Clause |

### 关于 asyncua（LGPL-3.0）

`asyncua` 以 LGPL-3.0 分发。本项目**未修改**其源码，以纯 Python 源码形式随包提供，用户可自行替换 `runtime/Lib/site-packages/asyncua/` 下的文件。完整许可文本随包位于该目录的 `.dist-info/licenses/COPYING`。若你二次发行本项目的便携包，请保留该文件与本节说明。

`asyncua` is distributed under LGPL-3.0. This project does **not** modify its source; it is shipped as plain Python source under `runtime/Lib/site-packages/asyncua/` and can be replaced by the user. The full license text is kept at `.dist-info/licenses/COPYING` inside that directory and must be retained when redistributing the portable package.

## 商标 / Trademarks

"NE"、"新易科技"、"NEWE" 及项目 LOGO 为 新易科技工作室 的商标或标识。Apache-2.0 仅授予著作权与专利许可，**不授予商标使用权**。基于本项目的二次发行请使用你自己的名称与标识，或在显著位置注明"基于 NE-View 构建"。

"NE", "新易科技", "NEWE" and the project logo are marks of NEWE Studio. The Apache-2.0 license grants copyright and patent rights only and **does not grant trademark rights**. Forks and derivative distributions should use their own name and branding, or clearly state "Built on NE-View".