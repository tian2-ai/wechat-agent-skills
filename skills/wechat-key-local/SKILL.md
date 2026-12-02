---
name: wechat-key-local
description: 在 Apple Silicon Mac 上初始化本人微信账号的本地数据库密钥，核验覆盖，生成 wechat-agent 可读取的私有配置。
---

# 微信本地取钥

使用本 skill 时从本目录运行 `scripts/wechat_keys.py`。先用 `/usr/bin/python3 scripts/wechat_keys.py doctor` 查看平台、官方客户端、LLDB 和账号目录候选。多个候选时由使用者确认目标 `db_storage`。如果已有本人账号的密钥，先使用 `verify --db-root PATH --key-file PATH`，验证通过就沿用。

首次捕获前，向使用者说明临时微信副本可能出现登录、手机确认或系统权限提示。先正常退出官方微信，再在本机 GUI 终端开始。

```sh
/usr/bin/python3 scripts/wechat_keys.py capture \
  --db-root '/path/to/your/db_storage' \
  --state-dir "$HOME/.wechat-key-local/first-run" --confirm-debug-copy
```

脚本复制官方微信并运行临时副本，用 LLDB 捕获本账号数据库密钥。使用者只处理临时窗口的登录或权限提示。脚本正常收尾会关闭临时进程并尝试重新打开官方微信。若提示临时客户端清理未完成，先按本机提示正常退出临时副本再开官方微信。

产物是私有 `all_keys.json` 和 `config.json`。仅在逐库通过校验后生成归档用配置。回复只给数量、状态和路径，切勿读取并展示密钥值。继续用 `wechat-agent` 中的 `doctor --wx-config PATH`、`sync --wx-config PATH` 和 `check`。已有密钥保持独立保存。

此捕获入口面向原生 ARM64 macOS 和官方签名的 `/Applications/WeChat.app`，依赖 Apple LLDB。退出官方微信是避免同时访问同一账号资料的操作前提。Windows 取钥继续走可移植版的对应入口。捕获源码在 `scripts/vendor`，附固定来源及 MIT 许可证。
