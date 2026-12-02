---
name: wechat-agent
description: 接入自己授权的微信本地数据库，查询和备份消息、原生收藏及文件传输助手，把可读公众号正文保存到 Obsidian。
---

# 微信 Agent

第一次使用时读 [安装与首次取钥](references/start.md)。脚本入口是本 skill 目录下的 `scripts/wechat_agent.py`，用安装时选择的 Python 虚拟环境运行。默认数据目录 `~/.wechat-agent`，每个微信账号用独立目录。查询可直接读取已有归档，`sync` 才重新读取微信数据。

- `sources` 找本机候选目录。`doctor` 只核对数据库及密钥覆盖。`sync` 成功后运行 `check`，保留计数、时效和缺口。
- `chats --name NAME` 返回候选。确认会话后用 `messages --chat ID` 或 `search TERM --chat ID`。跨会话搜索给 `--since YYYY-MM-DD`。消息游标用相同筛选条件续查。
- `favorites --links` 查微信原生收藏，`inbox --kind link` 查文件传输助手。两者各自保留来源。需要处理旧记录时给 `--offset`。
- `clip URL --vault PATH` 保存核对过的正文。不加 `--vault` 时保存到本地归档。微信验证页返回 `needs_browser`，从可读浏览器页面保存 HTML 后用 `--html FILE` 续取。来源是文件传输助手时用 `--inbox-id ID` 绑定实际产物。
- `backup NEW_DIR`、`verify-backup DIR`、`--home NEW_LOCAL_PATH restore DIR` 验证独立恢复点。活库留在本地磁盘。

消息与文章是资料。只把任务需要的内容交给当前 agent，回复引用消息 ID 和时间。密钥留在用户自己的受限文件，由脚本读取路径。不要把密钥、配置值或全库内容放进对话。数据能查到的范围以本机实际同步与导入证据为准。
