# 给自己的微信建一个可查的本地归档

想找同事上周发来的文件，或者把收藏里的公众号文章整理到 Obsidian，可以先把桌面微信能看到的资料存成一个本地归档。以后让 agent 按时间、会话或关键词查询，找到的结果能回到原会话里核对。

这套安装包有三个 skill。Windows 和 Apple Silicon Mac 各用一个取钥 skill，后面的导入、查询、剪藏和备份都由 `wechat-agent` 完成。

## 第一次接入

在自己的电脑装好桌面微信并登录。去 [Releases](https://github.com/tian2-ai/wechat-agent-skills/releases/tag/v0.4.2) 下载 `wechat-agent-skills-v0.4.2.zip`，解压后保留 `skills/` 里的三个同级文件夹。你可以把它们复制进 agent 的 skill 目录，也可以让 agent 直接从解压目录调用脚本。

如果想让 agent 全程操作，可以把下面这段话连同解压路径交给它。

> 请接入我这台电脑上已登录的微信。先确认系统和账号目录，能复用本机密钥就先验证。每个账号用独立的归档目录。完成后告诉我校验过多少个库、实际读回多少条消息，以及用了哪个归档目录。需要我扫码、确认系统权限或选择账号时再叫我。密钥和聊天原文留在本机。

以下命令从解压后的根目录运行。示例使用 Python 3.12 和已登录的桌面微信。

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

Windows x64 已用真实微信账号验证首次取钥、消息查询与去重、原生收藏、文件传输助手文字消息，以及归档备份和恢复。已在普通桌面用户下验证现有密钥复用。附件字节校验、Obsidian 笔记和文章回执恢复已用独立样本跑通。真实微信附件卡片、实际公众号正文和交互式 UAC 仍需按目标环境验收。Mac 已验证已有密钥与归档接入，首次捕获受本机微信版本、登录状态和系统提示影响。

遇到具体问题，可查 [完整命令说明](../skills/wechat-agent/references/start.md)、[Windows 取钥说明](../skills/wechat-key-windows/SKILL.md) 和 [Mac 取钥说明](../skills/wechat-key-local/SKILL.md)。
