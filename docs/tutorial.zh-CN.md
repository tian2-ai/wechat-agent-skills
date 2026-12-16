# 给自己的微信建一个可查的本地归档

想找同事上周发来的文件，或者把收藏里的公众号文章整理到 Obsidian，可以先把桌面微信能看到的资料存成一个本地归档。以后让 agent 按时间、会话或关键词查询，找到的结果能回到原会话里核对。

已有 Android 可读快照可直接从 [平板归档](#android-平板归档) 开始。Windows 和 Apple Silicon Mac 各用一个取钥 skill，后面的导入、查询、剪藏和备份都由 `wechat-agent` 完成。想从手机微信派任务、收结果，可再用 `wechat-task-bridge`。

## 第一次接入

### 直接发链接给 Agent

把项目链接发给能联网并在本机运行命令的 agent，请它按发布说明下载最新版、校验 ZIP 并安装。可以直接复制 [首页的配置指令](../README.md#把链接发给-agent)。遇到微信登录、多个账号选择或系统权限确认时，按界面处理即可。结束后核对 agent 报告的归档路径和实际读回消息数。

### 手动安装

桌面端归档先装好桌面微信并登录。只用 Android 发送时不需要桌面微信。从项目的 Releases 下载完整 ZIP，解压后保留 `skills/` 里的同级文件夹。可从解压目录调用脚本，也可放进所用 agent 支持的 skill 目录。以下命令从解压根目录运行，示例使用 Python 3.12。

### Android 平板归档

只需要同级的 `wechat-android` 和 `wechat-agent`。在 macOS 或 Linux 的解压根目录，使用带 SQLite 和上海时区数据的 Python 3.9+。先用临时样本实测，无需微信账号或额外 Python 包。

```sh
python3 skills/wechat-android/scripts/selftest.py
```

想逐条看结果，按 [最短示例](../skills/wechat-android/SKILL.md#导入和核对) 生成演示目录。查看文件卡片时用消息 ID 查附件，区分原件和预览。再把演示目录换成你有权读取的[三库导出与媒体目录](../skills/wechat-android/references/export.md)。工具从现成明文副本开始。没有导出、无法确认账号或格式不符时，先停止并请本地导出方核对，切勿把私有文件传到 GitHub。

使用真实数据时先把下列四个变量设为导出目录、独立本地归档目录、内部账号 ID 和精确会话 ID。已有桌面归档先备份，确认内部账号一致才共用目录。

```sh
A=skills/wechat-android/scripts/wechat_android.py
W=skills/wechat-agent/scripts/wechat_agent.py
python3 "$A" --home "${ARCHIVE:?}" sync --account "${ACCOUNT:?}" --bundle "${BUNDLE:?}"
python3 "$A" --home "$ARCHIVE" check
python3 "$W" --home "$ARCHIVE" messages --chat "${CHAT:?}" --metadata-only
python3 "$A" --home "$ARCHIVE" attachments --chat "$CHAT" --status archived
```

有新批次或迟到的文件，重跑同一来源。用 Android 命令的 `contacts`、`favorites` 和 `pushes` 查该端独有数据。普通消息可直接用下文的 `wechat-agent` 查询和导出。查看[平板开关、故障处理和独立恢复](../skills/wechat-android/references/operations.md)。

### Windows x64

打开 PowerShell。把 `wechat-personal` 换成本账号的独立目录名。测试号可以用 `wechat-test`，这样查询和备份时也更容易认清来源。

```powershell
py -3.12 -m venv .venv
$Py = ".\.venv\Scripts\python.exe"
$Agent = ".\skills\wechat-agent\scripts\wechat_agent.py"
$Keys = ".\skills\wechat-key-windows\scripts\wechat_keys_win.py"
$Archive = Join-Path $env:LOCALAPPDATA "wechat-personal\archive"
& $Py -m pip install -r ".\skills\wechat-agent\requirements.txt"
& $Py $Keys doctor
& $Py $Keys onboard --request-uac --archive-home $Archive
& $Py $Agent --home $Archive check
& $Py $Agent --home $Archive status
```

脚本先找现有密钥并逐库验证。需要首次获取时，它下载固定版本的工具并验证文件摘要，成功后自动导入。只有系统确实要求提升权限时，桌面会话才会弹出 UAC。出现多个账号时，确认目标后用 `--db-root` 指定那个账号的 `db_storage`。看到 `archive_ready` 后，再用 `check` 确认实际读回了消息。

### Apple Silicon Mac

先运行 [Mac 取钥说明](../skills/wechat-key-local/SKILL.md) 中的预检。已有自己的密钥时，按说明校验后直接使用。首次需要捕获时，在图形桌面上正常退出正式微信，再运行说明里的临时副本流程。遇到登录或系统提示时按界面确认。拿到校验后的 `config` 路径后，归档命令如下。

```sh
python3.12 -m venv .venv
PY=.venv/bin/python
AGENT=skills/wechat-agent/scripts/wechat_agent.py
ARCHIVE="$HOME/.local/share/wechat-personal/archive"
WX_CONFIG='/absolute/path/to/verified/config.json'
"$PY" -m pip install -r skills/wechat-agent/requirements.txt
"$PY" "$AGENT" --home "$ARCHIVE" doctor --wx-config "$WX_CONFIG"
"$PY" "$AGENT" --home "$ARCHIVE" sync --wx-config "$WX_CONFIG"
"$PY" "$AGENT" --home "$ARCHIVE" check
```

`doctor` 确认文件和密钥覆盖，`sync` 执行导入，`check` 核对归档和待处理索引。多账号分别建立归档，后续命令始终带各自的 `--home`。刚装好的电脑可能只有几条消息。要查更早的记录，先通过微信把需要的记录同步到本机。

## 用 Android 微信发送

[wechat-android-send](../skills/wechat-android-send/SKILL.md) 适用于用户指定的单个会话。在本机运行 `python3 skills/wechat-android-send/scripts/selftest.py` 可先验证流程。只用发送功能无需提供数据库。需要回查时才使用已授权的本地归档。

1. 向 Agent 说清收件人、内容、发送方式，以及是否只做预览。可先说“请把指定文档按文件方式准备给文件传输助手，只生成计划，不要操作微信”。
2. 按[操作步骤](../skills/wechat-android-send/references/usage.md) 创建私有请求。每份载荷使用唯一且可找回的任务 ID。先核对账号、收件人、空草稿和计划，再暂存。文字要从 Android 复制回读，图片核对预览，附件核对来源目录、名称和大小。要求字节一致的图片按文件发送。
3. 看清最终界面、确认用户已授权后才执行单次点击。每次实际发送都要有操作者观察并核对对象。点击超时或结果不明时停止，凭同一任务 ID 查状态，禁止补点。归档匹配只说明本地有对应的发出记录。
4. 完成或停止后清除临时截图，保留防重记录。剪贴板和 Android 共享目录仍可能保留内容。

## 查消息和收藏

以下示例用 PowerShell。Mac 把前缀换成 `"$PY" "$AGENT" --home "$ARCHIVE"`。

```powershell
& $Py $Agent --home $Archive chats --name "文件传输助手"
& $Py $Agent --home $Archive messages --chat filehelper --limit 10
& $Py $Agent --home $Archive search "报名" --since 2026-11-01 --limit 10
& $Py $Agent --home $Archive favorites --links
& $Py $Agent --home $Archive inbox --kind link --status pending
```

找群聊时先用 `chats` 核对会话，再带返回的 `chat` ID 查消息。需要下一页时把返回的 `next_cursor` 原样交给相同的查询条件。原生收藏和文件传输助手是两个来源。一个适合回找已收藏的内容，一个适合处理转发给自己的文章和文件。

需要做时间趋势、参与者或主题分析时，可以把选定会话导出到本机，再交给支持 ChatLab 的工具。按需加 `--metadata-only` 省略正文，保留时间、消息类型和参与者标识。

```powershell
& $Py $Agent --home $Archive export-chatlab --chat filehelper --since 2026-11-01 --output ".\filehelper.jsonl"
```

## 把公众号文章放进 Obsidian

从收藏或待处理列表选一个公众号地址，先让 agent 尝试读取正文。把示例路径替换成自己的 vault。

```powershell
$Article = "ARTICLE_URL"
$Vault = "C:\path\to\your\ObsidianVault"
& $Py $Agent --home $Archive clip $Article --vault $Vault
```

如果返回 `needs_browser`，用正常浏览器打开同一地址，按网页要求完成验证。正文显示后，把该网页另存为 HTML，再交给 agent 续取。

```powershell
& $Py $Agent --home $Archive clip $Article --html ".\article.html" --vault $Vault
```

成功后在 vault 的 `WeChat Articles` 里打开 Markdown，核对标题、来源和正文。如果原文来自文件传输助手的文章卡片，可在命令末尾加上 `--inbox-id ITEM_ID`。只有正文已经写入并核验，队列中的该项才会更新为已完成。微信原生收藏保留在客户端，笔记是你的独立副本。

平时可以先用 `inbox --kind link --status pending` 找待处理文章。处理多篇时，把已在浏览器显示正文的页面保存到同一个目录，批量剪藏并更新匹配的待处理项。

```powershell
& $Py $Agent --home $Archive clip-batch --html-dir ".\saved-pages" --vault $Vault --match-inbox
```

结果中的 `by_status` 汇总成功、需要浏览器验证和文章身份不明等状态。修正失败页面后可以重跑。省略 `--match-inbox` 只保存正文。 [批处理详情](../skills/wechat-agent/references/start.md#批量剪藏已保存的正文)

## 从微信给 Agent 派任务

用自己的微信配对 Hermes 的手机机器人，从机器人私聊发消息并收回结果。需要让 Agent 查询本机归档时，按教程添加只读 MCP。先测试简单任务的往返，再核对归档查询结果。 [Hermes 微信接入步骤](../skills/wechat-task-bridge/references/hermes.md)

## 备份和恢复

把活动归档放在本机磁盘。附件要先下载到桌面微信。同步时可额外传入本账号的 `msg` 目录，文件按内容摘要去重。Windows 可以复用取钥命令返回的配置再执行一次带附件的同步。

```powershell
& $Py $Agent --home $Archive sync --wx-config "PATH_TO_CONFIG_JSON" --media-dir "PATH_TO_ACCOUNT_MSG"
```

选择一个已存在的备份父目录，给每次快照一个新名称。恢复先用空的新目录，避免覆盖现用归档。

```powershell
$Snapshot = Join-Path $env:LOCALAPPDATA "wechat-personal\backup-01"
$Restored = Join-Path $env:LOCALAPPDATA "wechat-personal\restore-check"
& $Py $Agent --home $Archive backup $Snapshot
& $Py $Agent --home $Archive verify-backup $Snapshot
& $Py $Agent --home $Restored restore $Snapshot
& $Py $Agent --home $Restored check
```

核对恢复后的消息数量和附件对象。也可以把备份目标设为权限受控的 NAS 路径。备份含可读的聊天和附件，密钥文件存放在独立的本机配置目录。GitHub Releases 只用来下载工具。

## 这个版本测过什么

v0.8.0 的发送自测使用合成数据，覆盖文字回读、图片转码、文件变更、焦点和画面变化、点击超时、阻止重发、原件丢失、多个候选及零 ID。另在 macOS 上对已授权的 Android 微信模拟器做了只读前台检查。发布脚本未在真实会话执行发送。Linux、不同微信版本和实际收件端需单独核实。


v0.7.0 的 Android 自测使用合成 SQLite 数据，涵盖 WAL、账号与来源隔离、撤回、重放、原件与缩略图、迟到附件、VFS、拒绝越界、对象校验和恢复。没有连接真实客户端，也不保证所有版本的原生表能直接导入。

Windows x64 已用真实微信账号验证首次取钥、消息查询与去重、原生收藏、文件传输助手文字消息，以及归档备份和恢复。已在普通桌面用户下验证现有密钥复用。附件字节校验、Obsidian 笔记和文章回执恢复已用独立样本跑通。真实微信附件卡片、实际公众号正文和交互式 UAC 仍需按目标环境验收。Mac 已验证已有密钥与归档接入，首次捕获受本机微信版本、登录状态和系统提示影响。

遇到具体问题，可查 [完整命令说明](../skills/wechat-agent/references/start.md)、[Windows 取钥说明](../skills/wechat-key-windows/SKILL.md) 和 [Mac 取钥说明](../skills/wechat-key-local/SKILL.md)。
