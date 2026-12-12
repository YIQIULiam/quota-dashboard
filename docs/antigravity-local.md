# 在 Windows 上读取 Antigravity 额度

在设置里选择 **Antigravity 自动检测**，路径留空。悬浮窗通过已登录的 Google 官方 CLI 查询额度。查询结果对应 CLI 当前账号，在桌面端核对时请先确认两边登录的是同一个账号。查询需要联网，悬浮窗不会自行读取客户端凭据或 Cookie。

## 查找和核验 CLI

悬浮窗按顺序查找下面的文件，也可以在设置中直接选择本机的 `agy.exe`。

1. `%LOCALAPPDATA%\QuotaDashboard\bin\agy.exe`
2. `%USERPROFILE%\.gemini\bin\agy.exe`
3. `%LOCALAPPDATA%\agy\bin\agy.exe`
4. 系统 `PATH` 中的 `agy.exe`

自动查找会跳过位于当前工作目录的可执行文件。首次运行或文件更换后，程序会调用 Windows PowerShell 验证 Google LLC 的数字签名。查找、签名验证或版本检查失败时会停止查询。缺少 CLI 时可按 [Google 安装指引](https://antigravity.google/docs/getting-started/)安装并登录。使用 Gemini API Key 登录的账号不支持这项[套餐额度查询](https://antigravity.google/docs/cli/commands/usage/)。

## 选择查询命令

| 检测到的 CLI 版本 | 悬浮窗的行为 |
| --- | --- |
| [1.5.22 及以上](https://github.com/google-antigravity/antigravity-cli/releases/tag/1.5.22) | 运行 `agy usage --json` |
| [从 1.1.11](https://github.com/google-antigravity/antigravity-cli/releases/tag/1.1.11) 到 1.5.21 | 运行内置只读命令 `agy -p /usage --output-format json` |
| 低于 1.1.11 或无法确认版本 | 停止查询，避免老版本把 `/usage` 当作模型提示词 |

每次刷新只在该 CLI 子进程中设置 `AGY_CLI_DISABLE_AUTO_UPDATE=true`，避免刷新触发后台升级。用户单独运行 CLI 时仍使用自己的更新策略。参见 [Google CLI 自更新说明](https://antigravity.google/docs/cli/troubleshooting/)。

## 理解读数

详情按 **Gemini** 和 **Claude & GPT** 分组，分别列出每周、5 小时两个周期的剩余比例和重置倒计时。两组都返回完整数据时，共有四项读数。胶囊只显示其中剩余比例最低的一项。

每项均使用 CLI 返回的剩余比例和该周期自己的重置时间。已过期或缺少比例的记录不参与比较。如果服务尚未开始计时，悬浮窗不会推算下次重置时间。若要核对所有周期，可在 CLI 中运行 `/usage`。

开发时可用下面的命令读取所有有效周期。输出包含模型组、周期、剩余百分比和本地重置时间。

```powershell
@'
from datetime import datetime
from providers.antigravity import read_windows

for window in read_windows():
    if window.remaining_pct is None:
        continue
    reset = datetime.fromtimestamp(window.reset_at) if window.reset_at else "-"
    print(window.label, f"{window.remaining_pct:.2f}%", reset)
'@ | .\.venv\Scripts\python.exe -
```
