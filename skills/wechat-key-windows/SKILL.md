---
name: wechat-key-windows
description: 在 Windows x64 为本人已登录的桌面微信复用或初始化本地数据库密钥，校验后接入 wechat-agent 归档。
---

# Windows 微信取钥和归档

使用安装包里的 Python 环境执行本 skill 的 `scripts/wechat_keys_win.py`。优先使用一个命令完成取钥和建库。已有效的密钥直接复用。缺密钥时命令下载固定版本的 Windows 提取工具、验证 SHA-256、尝试取钥。

```powershell
python scripts/wechat_keys_win.py doctor
python scripts/wechat_keys_win.py onboard --request-uac
```

`python` 指普通 Python 或 `wechat-agent` 依赖已安装的虚拟环境。脚本会在同包 `wechat-agent` 目录寻找归档入口。如果两个 skill 安装在不同目录，传 `--agent-script PATH` 指向真实 `wechat_agent.py`。目标默认是该用户本机的数据目录。需要隔离不同账号时传 `--archive-home PATH`。只做取钥时加 `--keys-only`。

- `choose_account` 只在候选不唯一时提示用户选一个目录，选定后传 `--db-root PATH`。有明确的本人旧配置可加 `--config PATH`。`no_account_found` 可用微信存储设置定位 `db_storage`。
- `wechat_not_running` 表示没有可用的桌面微信进程，用户打开并登录后重跑。`wechat_process_not_verified` 需要确认是本人运行的官方微信。
- `needs_elevation` 表示当前会话不能进行该次 UAC 请求或未指定 `--request-uac`。可在本机有桌面的终端重试，确认 UAC 时使用当前账号。系统拒绝后保留状态，等用户下次授权再运行。整个 agent 无需用管理员权限持续运行。
- `key_coverage_incomplete` 表示本次没有覆盖全部本地数据库。先确认账号和微信登录状态，再重新尝试。仅凭取钥工具退出没有错误不能宣称成功。`archive_ready` 表示实际建库及 `check` 回读成功。

上游产出的密钥和报文留在本机。只汇报库数量、结果和配置路径。传配置路径给归档工具，不读取并展示密钥值。默认使用上游发布的固定 Windows x64 程序并验证下载摘要。无法直接访问 GitHub 时，传 `--provider-file PATH` 使用已下载的同一版本，摘要校验仍然执行。明文归档只存在用户选择的本机目录。

取钥兼容性以目标机实测为准。官方程序、同一 Windows 用户和可用的微信数据目录是捕获前提。已有密钥可离线校验复用。[固定的 Windows 上游发布](https://github.com/TheRaptors/wechat-cli/releases/tag/v0.2.6)
