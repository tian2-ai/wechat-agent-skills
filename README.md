<p align="center">
  <img src="docs/assets/wechat-agent-cover.jpg" width="840" alt="A mint glass chat bubble above neatly stacked archive plates">
</p>

<h1 align="center">WeChat Agent Skills</h1>

<p align="center"><strong>把桌面微信和 Android 微信导出整理成能搜索、能剪藏、能恢复的本地资料库。</strong></p>
<p align="center">Local WeChat archives for agents · Search chats · Clip to Obsidian · Verify backups</p>

<p align="center">
  <a href="https://github.com/tian2-ai/wechat-agent-skills/releases/latest"><strong>下载完整安装包</strong></a>
  <span> · </span>
  <a href="docs/tutorial.zh-CN.md"><strong>读中文教程</strong></a>
  <span> · </span>
  <a href="#怎么工作的">看工作原理</a>
</p>

<p align="center"><code>v0.8.0</code> · <code>Android 归档与发送</code> · <code>Windows x64</code> · <code>Apple Silicon Mac</code> · <code>Python 3.12</code></p>

想找某个群上周发的报名信息，或把文件传输助手里的公众号文章整理到 Obsidian？先把桌面微信已经同步的资料导入 SQLite。之后你可以在终端查询，也可以让能运行本地命令的 agent 帮你找，并按会话和时间回原处核对。

## 能帮你做什么

| 你想做的事 | 对应功能 |
| --- | --- |
| 归档 Android 平板上的消息和附件 | [wechat-android](skills/wechat-android/SKILL.md) 读取已授权的三库导出，按消息区分缩略图、原件和待补文件，可合并同账号的桌面归档。 |
| 用 Android 微信发文字、图片或文件 | [wechat-android-send](skills/wechat-android-send/SKILL.md) 在已授权设备上核对单个会话和内容，限制为一次点击，支持回查归档。 |
| 找回某个群或联系人的消息 | 按会话、关键词和日期查询，结果支持分页，也可只看元数据。 |
| 导出一个会话做分析 | 按账号和日期导出 ChatLab JSONL，保留稳定消息 ID，也可以只导元数据。 |
| 整理发给自己的资料 | 分别读取微信原生收藏和文件传输助手，查看待处理的文章链接和文件记录。 |
| 把一篇公众号文章存进 Obsidian | 核验文章来源与正文，保存 Markdown。遇到微信验证页，可在浏览器完成验证后用保存的 HTML 续取。 |
| 一起整理多篇已保存的文章 | 离线批量读入浏览器保存的正文，合并重复文章，按需更新文件传输助手里的待办。 |
| 给已有聊天和附件做备份 | 归档已经下载的文件，按内容 SHA-256 去重。生成备份清单，支持在新目录实际恢复并核对。 |
| 在手机微信里给 Agent 派任务 | 用 Hermes 官方 Weixin 通道接收任务并回复机器人私聊。需要查历史时，可选接入本机只读归档。 [微信任务入口](skills/wechat-task-bridge/SKILL.md) |

## 快速上手

### Android 导出离线试跑

在 macOS 或 Linux 上解压完整 ZIP，进入解压目录。无需登录，以下命令用临时合成样本验证导入、查询、附件哈希和备份恢复。

```sh
python3 skills/wechat-android/scripts/selftest.py
```

处理自己的数据前先读 [Android 教程](docs/tutorial.zh-CN.md#android-平板归档) 和 [导出契约](skills/wechat-android/references/export.md)。本工具需要已授权、可读且一致的本地导出，不连接设备或解密。可以让 Agent 先跑自测，再核对导出与目标归档是否属于同一账号。

### Android 微信发送

先在解压目录做离线自测。它不会连接设备、改剪贴板或发送消息。

```sh
python3 skills/wechat-android-send/scripts/selftest.py
```

[操作说明](skills/wechat-android-send/references/usage.md) 覆盖中文多行文字、照片、普通附件、发送前核对和断线后查证。实际发送需要已授权的 Android 设备、微信前台和能观察界面的操作者。仅授权预览时，使用 `plan` 即可。接入归档不会触发发送。

### 把链接发给 Agent

把下面这段话直接发给能联网并在本机运行命令的 agent。它可以从链接读取安装说明、下载完整包，再按你的设备配置。

> https://github.com/tian2-ai/wechat-agent-skills/releases/latest
>
> 请在这台电脑安装这套 skill，接入我当前登录的桌面微信。下载最新版 ZIP 并核对 SHA-256，按操作系统选择接入方式，为这个账号建立独立的本地归档。导入后运行 `check`，告诉我实际读回的消息数和归档路径。需要我登录、选择账号或确认系统权限时再叫我。密钥和聊天原文只在本机处理。

如果主要想在手机上派任务，可以把下面这段和同一链接一起发给 Agent。

> 请用 `wechat-task-bridge` 接入我的 Hermes 微信机器人。优先检查现有通道，需要扫码时叫我。请用一条简单任务验证手机发出、Agent 执行、原私聊收到结果。如果我还需要查历史，再接入一个账号的只读归档。

### 自己跑命令

准备已登录的桌面微信和 Python 3.12，从 [Releases](https://github.com/tian2-ai/wechat-agent-skills/releases/latest) 下载完整 ZIP，保留 `skills/` 内的同级目录。以下 Windows PowerShell 命令从解压根目录运行，为当前账号建立独立归档。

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
```

**Apple Silicon Mac** 先按 [Mac 取钥说明](skills/wechat-key-local/SKILL.md) 验证现有密钥或完成首次接入，再用返回的配置路径导入。 [Mac 完整命令](docs/tutorial.zh-CN.md#apple-silicon-mac)

看到 `check` 成功并读回消息后，就可以查询了。下面的 PowerShell 示例沿用上面定义的变量。

```powershell
& $Py $Agent --home $Archive chats --name "文件传输助手"
& $Py $Agent --home $Archive messages --chat filehelper --limit 10
& $Py $Agent --home $Archive search "报名" --since 2026-11-01 --limit 10
& $Py $Agent --home $Archive favorites --links
& $Py $Agent --home $Archive inbox --kind link --status pending
```

剪藏、附件同步、备份和恢复各有可直接运行的例子。 [继续读中文教程](docs/tutorial.zh-CN.md) · [完整命令参考](skills/wechat-agent/references/start.md)

## 怎么工作的

```mermaid
flowchart TD
    desktop["桌面微信 · 已同步到本机的数据"]
    keys["平台接入 · 校验账号与密钥"]
    sync["只读快照 · 导入并验证"]
    db["本机 SQLite · 每个账号独立归档"]
    query["消息、收藏和文件传输助手"]
    clip["公众号 Markdown · Obsidian"]
    backup["备份清单 · 校验与独立恢复"]

    android["Android 已授权可读导出"] --> validate["三库、WAL、账号与媒体检查"] --> db
    desktop --> keys --> sync --> db
    db --> query
    query --> clip
    db --> backup
    clip --> backup
```

1. **按平台接入。** Android 走独立的本地导出入口。Windows 和 Apple Silicon Mac 各有一个 skill。优先校验可复用的密钥，随后把对应账号的数据目录交给归档命令。
2. **导入只读快照。** 在本机读取微信数据库及已提交的写入日志，校验数据后导入 SQLite。查找时使用归档副本。带稳定微信消息 ID 的记录按账号、会话和消息标识识别，重跑同一批数据不会重复增加记录。
3. **从归档取用。** 查询命令输出可供 agent 使用的 JSON。收藏和文件传输助手保留各自的来源。剪藏时可以指定对应的待处理项，正文通过校验并写入笔记后，该项才会更新。
4. **给恢复留证据。** 备份为已归档的内容生成文件摘要清单，再通过校验和独立恢复确认数据可读。活动库和密钥留在本机，备份位置由你指定。

## 安装包里的 skill

| Skill | 什么时候用 |
| --- | --- |
| [`wechat-key-windows`](skills/wechat-key-windows/SKILL.md) | Windows x64 首次接入、逐库校验或复用密钥。 |
| [`wechat-key-local`](skills/wechat-key-local/SKILL.md) | Apple Silicon Mac 首次接入和校验。 |
| [`wechat-android`](skills/wechat-android/SKILL.md) | 导入 Android 可读快照、分离推送、查询联系人和收藏、核对消息附件。 |
| [`wechat-android-send`](skills/wechat-android-send/SKILL.md) | 经授权在指定 Android 会话发送单条文字、单张图片或一个文件，保留本机防重记录。 |
| [`wechat-agent`](skills/wechat-agent/SKILL.md) | 日常导入、检索、剪藏、附件归档和验证备份。 |
| [`wechat-task-bridge`](skills/wechat-task-bridge/SKILL.md) | 可选。把手机微信机器人接入 Hermes，并以只读方式对接一个本机归档。 |

整包文件见 [发布清单](release-files.txt)。查阅 [实现与支持范围](skills/wechat-agent/references/implementation.md)，了解各种输入、归档隔离、去重方式和发布边界。

## 使用前常见问题

**能同步手机里的全部历史吗？** 归档只覆盖桌面已同步的数据或 Android 已交付的可读导出。跨设备看过不保证平板已下载原件。要归档更早的记录，先在微信里把需要的历史同步到电脑。附件实体需要事先下载到本机。

**聊天会传到云上吗？** 导入、查询和备份都由本机工具处理。在线剪藏会请求文章网页。你选用的 agent 是否会把查询结果送到模型服务，取决于 agent 自身的配置。请把归档和备份视为含私人资料的可读文件，存到有访问控制的位置。

**哪些能力经过了实测？** 发送技能通过离线模拟和Android 模拟器的前台只读检查。发布脚本未对真实会话执行发送。Android 导入、查询和恢复使用合成快照验收，设备导出需自行核对。Windows x64 已用真实账号验证首次取钥、查询、收藏、文件传输助手文字消息、重跑去重和备份恢复。Apple Silicon 已验证已有密钥校验及导入。附件字节恢复、HTML 续取和 Obsidian 回执已用独立样本验收。真实微信附件卡片、公众号正文和交互式 UAC 以目标环境的实际结果为准。 [验收说明](docs/tutorial.zh-CN.md#这个版本测过什么)

**遇到问题怎么反馈？** 欢迎提交系统、微信版本、运行命令和脱敏后的报错，方便复现。 [提交 Issue](https://github.com/tian2-ai/wechat-agent-skills/issues/new)

本项目是独立工具，适用于本人或明确授权的账号数据。 [Mac 上游来源与许可](skills/wechat-key-local/scripts/vendor/SOURCE.md) · [Windows 使用的固定上游版本](https://github.com/TheRaptors/wechat-cli/releases/tag/v0.2.6)
