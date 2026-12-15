# 安装与首次取钥

发给新用户时提供整个安装包，其中 `wechat-agent` 负责归档，`wechat-key-local` 和 `wechat-key-windows` 负责各平台首次取钥。里面的测试数据均由测试程序生成。以下为桌面接入。Android 可读导出直接按 [wechat-android](../../wechat-android/SKILL.md) 处理，保留同级目录。

## 安装

解压后保留 `skills/` 内的同级文件夹。可从解压目录运行，或把它们安装到所用 agent 支持的 skill 目录。以下示例先进入 `skills/wechat-agent`，并从该目录运行。

为 `wechat-agent` 创建 Python 3.12 虚拟环境。macOS/Linux 示例。

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python scripts/wechat_agent.py sources
```

Windows PowerShell 示例。

```powershell
py -3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe scripts\wechat_agent.py sources
```

下文以 `python scripts/wechat_agent.py` 表示使用上述虚拟环境运行。命令按当前使用者选择的账号、路径和存储位置配置。多账号时，在归档命令的子命令前传入对应的 `--home PATH`。

## 第一次获取自己的密钥

1. 在自己的桌面微信登录，确认对话已在本机可见。运行 `sources` 查看常用路径下的账号候选。路径可手动选定，需指向本账号的 `db_storage`，其下应有 `message/message_*.db`。
2. Windows x64 使用同包的 [Windows 取钥 skill](../../wechat-key-windows/SKILL.md)。在桌面微信已登录且 Python 环境就绪时，agent 可直接运行 `python ../wechat-key-windows/scripts/wechat_keys_win.py onboard --request-uac --archive-home PATH`。它先验证并复用本机有效密钥，缺密钥时再调用固定版本的工具。正常取钥后直接建库和回读。只有账号选择、微信登录或 UAC 提示会暂停等待使用者。
3. Apple Silicon Mac 优先用同包的 `wechat-key-local`。在本机终端运行它的 `doctor`，确认账号目录，正常退出桌面微信，再按该 skill 的 `capture` 命令启动临时副本。用户处理登录或系统提示后，脚本自动写出验证过的密钥配置。将返回的 `config` 路径用于下方命令。参见 [Mac 取钥 skill](../../wechat-key-local/SKILL.md)。
4. Linux、Intel Mac 或非标准微信目录先确认上游工具兼容性。已有本账号的兼容密钥映射或 SQLite 明文快照时可直接接入。不同仓库的密钥格式可能不同。

实际接入分两步。`doctor` 验证路径和映射覆盖，`sync` 再用实际数据库页认证及 SQLite 完整性验证密钥。

```sh
python scripts/wechat_agent.py doctor --wx-config /path/to/config.json
python scripts/wechat_agent.py sync --wx-config /path/to/config.json
python scripts/wechat_agent.py check
```

`--wx-config` 接受含 `db_dir` 及可选 `keys_file` 的配置。相对路径从配置目录解析。没有该配置时，可直接指定密钥文件路径。密钥映射按相对数据库路径索引，每项带 `enc_key`，值为 64 位十六进制原始页密钥。POSIX 上文件需设为 `0600`。Windows 上将文件保留在自己的私有用户目录。

```sh
python scripts/wechat_agent.py doctor --db-dir /path/to/db_storage --keys /path/to/all_keys.json
python scripts/wechat_agent.py sync --db-dir /path/to/db_storage --keys /path/to/all_keys.json
python scripts/wechat_agent.py sync --db-dir /path/to/decrypted-snapshots --plain --account YOUR_ACCOUNT_ID
```

`--plain` 输入需要保留微信 4.x 的 `message/`、`contact/`、`favorite/` 等数据库结构，且应当是工具已经导出的快照。CSV、ChatLab JSON 或微信加密迁移文件不能当作这种快照。默认从源目录父级取账号标识，可用 `--account` 指定微信内部账号 ID。多设备确认为同一账号时使用相同 `--account` 和各自稳定的 `--source` 值。切换账号另设 `--home`。云端及手机独有内容需先通过微信同步到自己的电脑。

## 日常查询和收藏

```sh
python scripts/wechat_agent.py status
python scripts/wechat_agent.py chats --name '文件传输助手'
python scripts/wechat_agent.py messages --chat filehelper --limit 10
python scripts/wechat_agent.py search '会议' --since 2026-01-01
python scripts/wechat_agent.py favorites --links
python scripts/wechat_agent.py inbox --kind link
```

可直接查询本地文字消息。媒体或非文本记录保留类型及来源。想备份客户端已下载的媒体，首次及以后同步加 `--media-dir /path/to/account/msg`。数据库和媒体目录分开指定，媒体对象按 SHA-256 去重。语音转写、图片解码及消息到附件的逐条精确关联仍需各类处理工具，不能从对象存在推定已经解析。

需要把一个会话交给 ChatLab 或另一个 agent 做分析时，先用 `chats` 确认会话 ID，再写到本机的新文件。

```sh
python scripts/wechat_agent.py export-chatlab --chat filehelper --since 2026-11-01 --output ./filehelper.jsonl
clb validate ./filehelper.jsonl --json
```

导出遵循 [ChatLab JSONL 0.0.2 格式](https://github.com/ChatLab/ChatLab/blob/main/docs/cn/standard/chatlab-format.md)。日期按 Asia/Shanghai 解释，起日包含，止日排除。同一会话在多个账号出现时加 `--account`。消息带稳定 ID，按时间升序写出，原文件存在时拒绝覆盖。`--metadata-only` 省略正文，账号、会话名和参与者标识仍在文件里。默认文本按查询入口规则做脱敏和空白整理，其他消息保留类型及时间。附件实体、原始 XML 和密钥由现有归档管理。导出目录应在支持硬链接的本机文件系统上，例如 APFS 或 NTFS。

公众号文章用 `clip`。从网页实际读到正文后保存稳定命名的 Markdown。指定 vault 目录会另外写入 `WeChat Articles`，回读通过后才更新指定的文件传输助手回执。原生收藏只读展示，仍可用可用的文章链接整理到 vault。

```sh
python scripts/wechat_agent.py clip 'ARTICLE_URL' --vault /path/to/vault --inbox-id ITEM_ID
python scripts/wechat_agent.py clip 'ARTICLE_URL' --html /path/to/saved.html --vault /path/to/vault --inbox-id ITEM_ID
```

普通读取遇验证页时，在浏览器正常打开并按页面提示完成验证，将已显示正文的网页保存为 HTML。保存内容须含 `#js_content` 和与原链接相符的 `og:url` 或 `canonical`。短链接和长链接当前需要在接入前由用户或 Agent 确认成同一种形式。正文捕获版保存文字和来源，图片完整归档、阅读摘要、跨设备同步分别验收。用户在 Obsidian 写的内容可以另写笔记，或在复制出来的卡片上继续整理。重复导入保留已有修改。

## 批量剪藏已保存的正文

把浏览器中已经打开的公众号正文保存为 HTML，集中到一个目录。该目录第一层的 `.html` 和 `.htm` 会逐个处理。在已有归档上运行。

```sh
python scripts/wechat_agent.py --home /path/to/archive clip-batch --html-dir /path/to/saved-pages --vault /path/to/vault --match-inbox
```

省略 `--vault` 只写本地归档，省略 `--match-inbox` 时只剪藏。指定 `--match-inbox` 后，仅在正文和指定目标写入并核验成功后，才更新同账号文件传输助手里与文章身份一致的待处理卡片。相同文章使用同一个 Markdown 文件。批处理离线运行，保存正文文字和来源。

看 `by_status` 和逐页的 `items` 确认结果。验证页、缺失正文或存在冲突的文章标识需要单独处理。有失败项时命令返回非零状态，成功项已经保存，可以在补齐页面后重跑。

## 备份、恢复和定时

日常重复 `sync` 用已有稳定消息 ID 去重，可由用户自己的计划任务运行。用同一台机器验证 `check` 的消息、最新导入及附件记录，备份输出以 `verify-backup` 实测为准。默认安装只提供命令，定时周期和存储路径由使用者配置。

```sh
python scripts/wechat_agent.py backup /path/to/existing-parent/new-snapshot
python scripts/wechat_agent.py verify-backup /path/to/existing-parent/new-snapshot
python scripts/wechat_agent.py --home /path/to/new-local-home restore /path/to/existing-parent/new-snapshot
python scripts/wechat_agent.py --home /path/to/new-local-home status
```

活库放本机可锁定的磁盘，NAS 可作备份目标。备份含一致性数据库、已收录媒体、快照和阅读卡，默认不含密钥文件。备份中含可读私人资料，存入自己的权限受控或加密位置，需要继续增量读取时再接入本人妥善保管的密钥。Obsidian 内另行编辑的笔记应走该 vault 自己的备份。

## 已验证范围

Windows x64 已用真实账号验证首次取钥、重新使用已有密钥、归档、查询、原生收藏、文件传输助手文字消息、去重和独立恢复。附件字节及恢复、浏览器 HTML 续取、Obsidian 笔记和文章回执使用独立样本验证。真实公众号正文、微信附件卡片和交互式 UAC 的通过情况取决于实际环境。Apple Silicon 已验证既有密钥与归档接入，首次捕获结果取决于目标机的客户端版本和登录状态。
