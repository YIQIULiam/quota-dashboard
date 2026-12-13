# Quota Dashboard

[![CI](https://github.com/YIQIULiam/quota-dashboard/actions/workflows/ci.yml/badge.svg)](https://github.com/YIQIULiam/quota-dashboard/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/YIQIULiam/quota-dashboard?color=2563eb)](https://github.com/YIQIULiam/quota-dashboard/releases)
[![License: MIT](https://img.shields.io/badge/License-MIT-slate.svg)](LICENSE)
[![Platform: Windows 11 x64](https://img.shields.io/badge/Platform-Windows_11_x64-0078d4)](https://github.com/YIQIULiam/quota-dashboard/releases)

简体中文 | [English](README.en.md)

在 Windows 桌面查看 **Antigravity、Codex、WorkBuddy、OpenCode 和 Qoder** 的剩余额度、积分和本地用量。平时只占一条 34 px 高的胶囊，点击展开可查看每个模型组的周限额、5 小时限额、重置倒计时和积分余额。

[快速启动](#快速启动) · [数据源接入](docs/sources.md) · [隐私与网络访问](#隐私与网络访问) · [MIT 许可证](LICENSE)

![胶囊模式](docs/capsule.png)

![详情模式，演示数据](docs/dashboard.png)

截图使用演示数据。进度条越短，可用额度越少。胶囊显示各工具剩余比例最低的有效周期。只有积分余额或 Token 用量时，胶囊用三段短线表示总额度未知。

## 快速启动

从 v1.0.0 升级时，请先从托盘退出旧版，再完整解压并启动 v1.1.0 或更新版本。原有设置会保留，OpenCode 和 Qoder 会自动启用。如果移动了程序目录，请在新版本中重新开启「开机自动启动」。

**方式一：下载免安装版（推荐普通用户）**

前往 [**GitHub Releases**](https://github.com/YIQIULiam/quota-dashboard/releases) 下载 `QuotaDashboard-v*-windows-x64.zip`，完整解压后双击 **`QuotaDashboard\QuotaDashboard.exe`** 即可运行（移动目录时请一并保留同级的 `_internal` 文件夹），无需安装 Python。

**方式二：从源码启动**

在 Windows 11 x64 上安装 Python 3.12。下载本仓库的 ZIP 并解压，在包含 `run.cmd` 的目录打开 PowerShell，运行以下命令。

```powershell
.\run.cmd
```

首次启动会创建独立的虚拟环境并安装依赖。点击胶囊展开，使用右上角的设置按钮选择每个工具的数据源。默认使用本机真实来源，读取失败会显示提示。还没有配置客户端时，可在设置中单独切换到「演示数据」。按 **Ctrl + Shift + Q** 隐藏或呼出窗口。

## 隐私与网络访问

- **额度**。Antigravity 通过已登录的官方 CLI 联网查询。Codex 从本机近期会话提取限额快照。WorkBuddy 可读取客户端可见的积分控件，使用当前账号的有效快照，或查询你指定的授权接口。OpenCode 默认在本机统计 Token，选用 Go 接口时才会用填入的密钥查询套餐。Qoder 通过已登录的官方 CLI 联网查询积分。程序不会上传本地会话、桌面截图或系统指标。
- **状态条**。默认开启。展开时读取本机硬件和网速，优先访问本地 Clash / Mihomo 的流量接口。为识别控制器，程序会核对进程、命名管道及常见配置路径下的控制器地址和密钥字段。密钥只用于已核验的本机回环接口。
- **连通性**。开启状态条后，启动时和此后每分钟会向 `api.openai.com/v1/models` 发出不含 API Key 的 HTTPS HEAD 请求。收起或隐藏后仍会测速。关闭「显示底部系统状态条」并保存，可停止这些探测。选择演示额度不会自动关闭状态条。
- **问题反馈**。请使用虚构样例说明问题。提交前移除账号、密钥、代理配置、原始会话、诊断日志和包含个人数据的截图。

本项目由社区独立开发。产品名称及图标归各自权利人所有。运行时可以使用本机已安装程序的图标。

## 1. 目录与选型

项目使用 Python 3.12 和 PySide6 Essentials。Qt Widgets 直接处理透明窗口、托盘、键盘事件和高 DPI 缩放，QPainter 绘制图标、圆角、渐变与微光。应用无需启动浏览器内核或本地 Web 服务。Windows 11 使用 DWM 的 DWMWA_USE_HOSTBACKDROPBRUSH 和 Windows.UI.Composition 的圆角裁剪实时模糊桌面，再叠加暗色背景和内高光。组合服务不可用时使用实色暗底。

```text
quota-dashboard/
├── main.py                  应用入口、托盘联动、单实例呼出
├── monitor.py               并行刷新、超时和重置调度
├── startup.py               当前 Windows 用户的登录启动开关
├── native.py                Windows 热键、托盘与 DPAPI
├── config.py                设置校验、原子保存和悬浮窗位置
├── ui/
│   ├── dashboard.py         胶囊、展开动画、置顶与拖拽
│   ├── acrylic.py           Windows 11 DWM、宿主背景画刷与圆角裁剪
│   ├── cards.py             额度、状态和倒计时
│   ├── status.py            底部系统状态条、预警与悬停提示
│   ├── art.py               图标、背景、字体与预警配色
│   └── settings.py          数据源与刷新频率
├── system_status/
│   ├── monitor.py           按窗口可见性启停后台采集
│   ├── hardware.py          psutil、NVIDIA NVML
│   ├── traffic.py           代理控制器、TUN 与主网卡流量
│   ├── pipe.py              Windows 本地命名管道
│   └── connectivity.py      系统代理下的 HTTPS 延迟
├── providers/
│   ├── __init__.py          按工具选择适配器
│   ├── base.py              统一输入、输出、JSON 解析和 HTTP 客户端
│   ├── mock.py              可离线预览的五组数据
│   ├── antigravity.py       Antigravity 数据源入口
│   ├── agy.py               官方 CLI 命令与额度解析
│   ├── codex.py             本机会话额度快照
│   ├── balance_cache.py     按当前账号校验的加密积分快照
│   ├── workbuddy.py         官方客户端可见余额、401 诊断与 JSON 接口
│   ├── opencode.py          本地 Token 用量与 OpenCode Go 额度
│   └── qoder.py             Qoder CLI 账户积分和到期时间
├── docs/sources.md          五个工具的接入与官方核对方式
├── examples/usage.json      可直接读取的文件样例
├── tests/                   unittest 测试
├── scripts/                 Windows 图标与 PyInstaller 配置
├── requirements.txt         固定运行时依赖版本
├── run.cmd                  创建环境、安装、启动
└── build.cmd                生成 Windows 免安装目录
```

## 2. 使用与接入

| 操作 | 效果 |
| --- | --- |
| 点击胶囊、详情空白处或卡片 | 在胶囊与详情之间切换。展开时会避开屏幕边缘 |
| 按住非按钮区域拖动 | 移动悬浮窗，松开时记住位置 |
| 悬停图标或卡片 | 查看来源、剩余额度、重置时间或完整错误 |
| 悬停底部状态条各项 | 查看内存容量、显卡型号、显存、核心温度或双向速率与延迟 |
| 点击刷新或按 F5 | 立即重新读取五项数据 |
| 右键胶囊或托盘图标 | 打开显示、刷新、设置、退出菜单 |
| Ctrl + Shift + Q 或单击托盘图标 | 显示或隐藏。隐藏后继续刷新 |
| Esc | 在详情中收起，在胶囊中隐藏，在设置中取消 |

每条进度条按自己的剩余比例变色。**高于 30%** 为青绿，**高于 10% 且不超过 30%** 为琥珀，**10% 及以下** 为红色。例如某工具的周额度剩余 62%，5 小时额度剩余 8%，胶囊就显示一条红色短条，长度占 8%。展开后能分别看到两条进度和各自的倒计时。

状态灯表示读取结果与额度是否紧张。缺少的周期不会按 0% 或 100% 补齐，重置时间也不会从其他周期借用。读取失败时，胶囊中的灰色点线表示数据不可用。WorkBuddy 仅返回余额时，胶囊显示三段短银线，展开后直接显示剩余积分。刷新按钮有短暂的旋转反馈。

**默认每 5 分钟轮询**，可在设置中调整到 1 至 1,440 分钟。倒计时依据本机时钟计算，进入最后一分钟后显示秒。到达重置时间后重新获取额度。过期数据不会自动变为零。卡片下方的「检查于」是悬浮窗上次完成检查的本地时间，数据源本身可能更旧。

### 底部系统状态条

在设置中切换「显示底部系统状态条」并保存，默认开启。展开时，CPU、RAM 和 GPU 每 1.5 秒采样一次，网速每 1～1.5 秒更新。收起或隐藏后，程序暂停这些采集并释放 NVML 和流量连接。关闭开关还会停止每分钟的连通性检查。额度刷新周期独立设置。

| 项目 | 读数与颜色 |
| --- | --- |
| CPU、GPU | 系统 CPU 和首块可读取的 NVIDIA 独显使用率。超过 85% 显示琥珀色，超过 95% 显示红色。直接调用 NVML，缺少驱动或不支持某项读数时显示占位符 |
| RAM | 内存占用率超过 85% 显示琥珀色。内存和显存提示按 1,024³ 字节换算容量 |
| 网速 | 展示上下行中速率较高的一项。↓ 代表下载，↑ 代表上传，1 M/s 代表每秒 1,000,000 字节。悬停查看两个方向和实际来源 |
| 状态灯 | 低于 300 ms 亮绿灯，300～800 ms 亮琥珀灯，超过 800 ms 或连接失败亮红灯。首次结果到达前为灰色 |

流量优先使用本机 Clash / Mihomo 控制器的 `/traffic` 数据流。Clash Verge 服务模式下会核对正在运行的内核和命名管道归属。使用本地 TCP 控制器时，仅在验证回环连接对端进程后才发送配置中已有的控制器密钥。程序不修改代理设置，不把密钥写入日志或悬浮窗配置。接口不可用时优先计算 TUN 网卡的收发增量，其次读取主网卡。提示为「主网卡」时包含非代理流量。回退期间约每 30 秒重新查找控制器。

状态灯每 60 秒按 Windows 当前用户的系统代理设置发送一次无密钥的 HTTPS HEAD 请求到 `api.openai.com/v1/models`。显示从发送请求到收到响应头的时间，排除建连和 TLS 握手。接口返回未授权也能说明网络已连通。支持手动 HTTP 代理、主机例外和无代理直连。显式 PAC、仅 SOCKS 或需要认证的代理可能显示连接失败。这个探测与 Agent 额度来源独立，使用演示额度时仍随开关运行。

### 开机自动启动

在设置中切换「开机自动启动」后点击「保存并刷新」。开关读取并写入当前用户的 `HKCU\Software\Microsoft\Windows\CurrentVersion\Run` 下名为 `QuotaDashboard` 的值。关闭后只移除该值。登录后默认显示胶囊。移动程序目录后，请从新位置启动并重新打开开关。Windows 任务管理器和组织策略也可能影响启动。参见 [Microsoft Run 项说明](https://learn.microsoft.com/windows/win32/setupapi/run-and-runonce-registry-keys)。

### 五个工具

| 工具 | 在设置中选择 | 读取范围 |
| --- | --- | --- |
| Antigravity | Antigravity 自动检测 | 通过已登录的 [Google CLI](docs/antigravity-local.md) 读取 **Gemini** 和 **Claude & GPT** 两组额度。每组分别展示每周和 5 小时额度，最多四项 |
| Codex | Codex 本地会话 | 优先 `%CODEX_HOME%\sessions`，默认 `%USERPROFILE%\.codex\sessions`。最新快照同时提供主、副两个有效周期时，详情会同时展示两项。周期长度以实际记录为准 |
| WorkBuddy | WorkBuddy 静默刷新 | 优先查询已配置的授权接口，未配置或接口失败时静默读取账号菜单或「套餐与积分」，必要时显示当前账号的有效快照。页面不可读时显示带时间标记的快照，详见 [余额来源](docs/workbuddy-local.md) |
| OpenCode | OpenCode 本地用量 | 只读查询本地数据库，汇总最近使用日的输入和输出 Token。订阅 OpenCode Go 的用户可在「自定义 API」中点击「填入 Go 地址」，填写 Go 密钥后查看 5 小时、周、月剩余额度 |
| Qoder | Qoder CLI | 通过已登录且通过签名校验的 CLI 查看剩余积分、可用比例和套餐到期时间。加购与组织资源包单独展示 |

升级时会保留原有三个工具的设置。OpenCode 和 Qoder 默认并排显示在 WorkBuddy 下方。多周期数据会自动展开，屏幕高度不足时可用滚轮或 `Page Up`、`Page Down` 查看其余卡片。

详见[接入与官方核对指引](docs/sources.md)。五项都能使用演示数据、JSON 文件或兼容接口。切换时只有按下「保存并刷新」才会生效，保存后只保留各工具当前所选来源的配置。部分工具使用演示数据时，详情标题和相应卡片会单独标注。胶囊只画图标和进度条，悬停可查来源。

Codex 仅读取最近的会话文件，最多取 20 个文件，每个读取末尾 2 MiB。解析 `event_msg → token_count → rate_limits`，不会用 token 总数推算套餐额度。超过 15 分钟的记录标记为「快照」。多账号用户可以直接指定目标会话的 `.jsonl` 文件。

### JSON 文件和自定义 API

![设置界面](docs/settings.png)

图中开关仅为示例。首次启动不会自动写入开机启动项。

先将任一工具的来源改成「本地 JSON 文件」，选中 [examples/usage.json](examples/usage.json) 并保存。样例的总额为 120 次，已用 42 次，因此剩余 78 次，进度条应显示 **65%**。文件内容须为 UTF-8 编码的单个 JSON 对象。每次检查重新读取一次，只有上游程序更新文件后数值才会变化。

下列四种写法任选一种，每次提供一个额度窗口。只返回余额时可以直接提供 `remaining`。

```json
{"remaining": 375, "unit": "积分"}
```

```json
{"used": 930, "total": 1000, "unit": "积分", "reset_at": "2030-01-01T00:00:00+08:00"}
```

```json
{"used_pct": 76, "label": "5 小时", "reset_at": 1893456000}
```

```json
{"remaining_pct": 64, "label": "本周"}
```

- `remaining` 只表示可用余额。缺少总额时，悬浮窗直接显示数值和单位。
- `used` 和 `total` 使用相同单位，`total` 大于 0，`used` 介于 0 和总额之间。上例中的 930 / 1,000 对应剩余 70 积分，即 7%。
- 百分比以 0 至 100 表示。原有的 `used_pct` 仍可使用，填 76 时显示剩余 24%。将 `remaining_pct` 设为 64 时直接显示剩余 64%。
- `reset_at` 可选，使用 Unix 秒或带时区的 ISO 8601 字符串。上面的日期仅为格式示例。缺省时显示「重置时间未知」。
- 可选字段 `unit` 和 `label` 分别不超过 12 和 32 个字符。载荷最大 256 KiB。
- 「自定义 API」使用 GET，接口须直接返回上述 JSON。支持 HTTPS，也接受不带密钥的本机回环地址，例如 `http://127.0.0.1:8080/quota`。拒绝重定向，网络超时 6 秒。
- API Key 留空时不发送认证头。填写时通过 `Authorization: Bearer <key>` 发送，须由你配置的服务签发。仅有任意模型的 API Key 无法直接查询桌面订阅额度。请只填写可信服务的 URL，避免把密钥写入 URL。

设置和位置保存在 `%LOCALAPPDATA%\QuotaDashboard\`。`settings.json` 中的接口地址和密钥绑定后通过当前 Windows 用户的 DPAPI 加密，本地路径、刷新频率和 `position.json` 为明文。改变已保存的 API 地址会清空对应密钥。切换 Windows 用户后需重新录入。应用不读取浏览器 Cookie，不上传本机会话文件。

### 修改适配器

核心代码见 [统一协议](providers/base.py)、[路由](providers/__init__.py)、[Mock](providers/mock.py)、[并行刷新](monitor.py)、[窗口](ui/dashboard.py)、[绘制](ui/art.py)、[卡片](ui/cards.py)、[设置](ui/settings.py) 和 [Windows 集成](native.py)。

每个工具实现 `fetch(source: Source) -> Reading`。入口以工具名分发，`mock` 模式在分发前统一处理。适配器在后台线程同步执行。内部字段 `Reading.used_pct` 仍表示已用百分比，界面统一换算为剩余比例。每个周期应携带自己的 `reset_at`，只有余额时使用 `remaining` 并将 `used_pct` 设为 `None`。比如你接到一个使用字段 `spent` 和 `budget` 的自有积分服务，可在 [workbuddy.py](providers/workbuddy.py) 内增加以下转换函数，并将获取的对象传给它。

```python
import json
from .base import Reading, parse_json

def from_balance(data: dict) -> Reading:
    normalized = {
        "used": data.get("spent"),
        "total": data.get("budget"),
        "unit": "积分",
        "reset_at": data.get("next_reset"),
    }
    return parse_json(json.dumps(normalized, ensure_ascii=False).encode("utf-8"))
```

异常使用适合展示的 `ValueError`，避免在异常中包含请求头、响应正文、账号信息和密钥。每个工具独立返回结果。更换设置后丢弃旧请求的迟到响应，单轮最长等待 41 秒。

## 3. 启动、测试与打包

**构建完成后**可直接运行 `dist\QuotaDashboard\QuotaDashboard.exe`。移动应用时保留旁边的 `_internal` 目录。再次运行会呼出已有窗口。源码 ZIP 不包含 EXE。

**源码版**建议使用 Windows x64 官方 Python 3.12。双击 `run.cmd`，或在项目目录用 PowerShell 执行一条命令。

```powershell
.\run.cmd
```

第一次会创建项目独立的 `.venv` 并安装依赖，然后用 `pythonw` 启动。后续检查通过就直接运行。首次安装需能访问 Python 包索引。无需管理员权限，无需更改 PowerShell 执行策略。

调试或运行测试时，先通过托盘退出已有实例。

```powershell
.\run.cmd --setup-only
.\.venv\Scripts\python.exe -m unittest discover -v
.\.venv\Scripts\python.exe main.py
```

重新打包时关闭已经运行的 EXE。以下脚本会安装固定版本的 PyInstaller 并重新生成 `dist\QuotaDashboard`。该目录仅用于构建产物，个人配置及额度文件请放在其他目录。

```powershell
.\build.cmd
```

若 Ctrl + Shift + Q 被其他程序占用，可从托盘或再次启动程序呼出窗口。若 Qt 无法加载 DLL，请先确认 `py -3.12` 指向标准 CPython x64。旧虚拟环境若使用了不兼容的解释器，可以将 `.venv` 改名后重新运行 `run.cmd`。

## 许可证

项目原创代码使用 [MIT 许可证](LICENSE)。第三方库和工具各自适用其许可证。
