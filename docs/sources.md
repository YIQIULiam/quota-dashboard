# 在 Windows 上接入真实额度

五张卡片默认使用本机的真实数据源。展开后点击右上角的滑杆图标，可以单独切换来源。进度条表示**剩余比例**。核对时，请先确认账号、模型组和统计周期一致。如果官方页面写「剩余 30%」，对应进度条应为琥珀色，长度占 30%。胶囊只显示每个工具剩余比例最低的一项，详情中可分别查看各周期。仅有绝对数量时，胶囊显示三段短银线。

## Antigravity

1. 在 Antigravity 桌面端的 **Settings → Models** 查看各组模型额度。聊天输入框旁的上下文占用率只反映当前对话的长度。[Google 设置说明](https://antigravity.google/docs/settings/)
2. 选择「Antigravity 自动检测」，路径留空。默认查找 `%USERPROFILE%\.gemini\bin\agy.exe` 等位置，逐个核对版本和签名的步骤见 [本机 CLI 接入说明](antigravity-local.md)。
3. [官方用量命令](https://antigravity.google/docs/cli/commands/usage/)沿用当前 CLI 的登录状态，Gemini API key 登录不支持套餐额度查询。展开详情，逐项核对 **Gemini** 和 **Claude & GPT** 各自的每周、5 小时额度。每条读数使用该周期自己的重置时间。若 CLI 不在 PATH，可在 PowerShell 用以下命令核对新版 CLI。

   ```powershell
   & "$env:USERPROFILE\.gemini\bin\agy.exe" --version
   & "$env:USERPROFILE\.gemini\bin\agy.exe" usage --json
   ```

## Codex

1. 在 Codex CLI 对话中输入 `/status`，或打开 [Codex 用量页](https://chatgpt.com/codex/settings/usage)核对当前套餐的限制和重置时间。通过 API Key 产生的费用单独计费。[OpenAI 用量说明](https://learn.chatgpt.com/docs/pricing)
2. 选择 Codex 本地会话，路径留空时默认使用 `%USERPROFILE%\.codex\sessions`。若已设置 `CODEX_HOME`，改用其下的 `sessions` 目录。也可以指定单个 `.jsonl` 会话文件，避免混用不同账号的快照。[Codex 会话存储实现](https://github.com/openai/codex/blob/main/codex-rs/rollout/src/recorder.rs)
3. 适配器读取最近会话中 [`token_count` 事件的 `rate_limits`](https://github.com/openai/codex/blob/main/codex-rs/protocol/src/protocol.rs)。如果快照同时提供 `primary` 与 `secondary`，详情会分别显示这两个有效周期的剩余比例与倒计时。仅有一个有效周期时只显示这一项，不填补缺失的额度或时间。
4. 刷新只会重读本机快照，其他设备的消耗可能滞后。快照缺失或过期时，可在完成一次正常对话后刷新，或直接核对官网。请勿上传整份日志，里面可能包含对话与代码。

如需主动查询，可另写适配器，通过 [Codex App Server 协议](https://learn.chatgpt.com/docs/app-server)完成初始化后调用 `account/rateLimits/read`，读取 `usedPercent` 和 `resetsAt`。这是 JSON-RPC 方法，无法直接填入悬浮窗的 HTTP 地址栏。`account/usage/read` 返回 token 活动统计，不能据此推算套餐剩余额度。

## WorkBuddy

1. 在桌面端点击头像 → **设置 → 套餐与积分**。官网的 **个人中心 → 套餐与用量** 提供消耗明细。[腾讯官方查询步骤](https://www.codebuddy.cn/docs/workbuddy/Usage)
2. 使用「WorkBuddy 静默刷新」。没有可用的授权接口时，适配器只读查询 WorkBuddy 窗口的无障碍元素，不会切换焦点。页面不可读时，仅显示当前账号 24 小时内仍有效的快照。具体步骤见 [客户端与接口设置](workbuddy-local.md)。
3. 如果显示 401 或 `--`，请在客户端恢复登录并刷新套餐页，再点击悬浮窗的刷新按钮。查询只反映页面当前显示的值，不能触发云端刷新。
4. 当前公开文档中未找到可核实的个人积分查询 API 或固定的本地余额文件。可复制[示例文件](../examples/usage.json)，按[项目说明](../README.md)填入自己的数据并选为本地 JSON，或接入有权限使用的 HTTPS 服务。文件模式只会重读文件，余额随文件更新才会变化。
5. 同一周期的套餐总额为 2,000，剩余 500 时，可填写已用 1,500、总额 2,000。加量包、赠送积分和活动积分可能有不同到期日。只统计同一周期的积分，无法确认下次补充时间时省略重置时间。[腾讯积分规则](https://www.codebuddy.cn/docs/workbuddy/Buddy-One/Credits)

API Key 仅填写目标服务签发的专用凭据。请勿复制浏览器 Cookie、客户端登录令牌，或在 URL 中嵌入密钥。

## OpenCode

**本地用量**。设置中选择「OpenCode 本地用量」。路径留空时优先采用 `OPENCODE_DB` 和 `XDG_DATA_HOME`，默认文件为 `%USERPROFILE%\.local\share\opencode\opencode.db`。也可手动指定数据库文件。程序以只读方式汇总最近有有效记录的本地自然日，统计输入和输出 Token，不计入缓存和单独记录的推理 Token。若当天没有记录，会标明实际日期。悬停可查看识别到的服务商。此数值只反映本机记录，不能用于计算订阅余额。

**OpenCode Go 订阅额度**。在 OpenCode 的「自定义 API」中点击「填入 Go 地址」，核对地址为 `https://opencode.ai/inference/go/v1/usage`，填写自己的 Go API Key 后保存。程序把[官方接口](https://opencode.ai/docs/console/go/#usage)提供的消耗百分比换算为剩余比例，分别显示 5 小时、周、月限额和各自的重置时间。其他地址仍使用普通 JSON 协议。

## Qoder

在终端确认 Qoder CLI 已登录所需账号，选择「Qoder CLI」并留空路径。程序会查找 WinGet、用户目录和 PATH 中的 `qodercli.exe`，也可手选完整路径。只安装 IDE 时可能需要另行安装并登录 CLI。

首次读取或文件变更后会检查 Windows 数字签名。适配器通过 CLI 的 SDK 模式联网查询[账户 Credits](https://docs.qoder.com/zh/cli/sdk/cost-usage)，不会向模型发送提示词。已知总额时按实际数量计算剩余比例，悬停查看精确数量和单位。套餐到期与额度重置分别标注，加购或组织资源包单独显示。登录失效或客户端不支持查询时可更新 CLI，或改选本地 JSON 文件。
