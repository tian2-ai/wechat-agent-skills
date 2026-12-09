# 在个人微信里发任务给 Agent

## 先验证手机往返

安装有可用模型的 Hermes Agent，选一个专门接微信的 profile。已有可信的个人机器人渠道可先验证它的往返。新配对时用独立 profile，避免在两个网关同时运行同一个机器人凭据。

```sh
hermes profile create wechat-tasks
hermes -p wechat-tasks setup model
hermes -p wechat-tasks gateway setup
hermes -p wechat-tasks gateway run
```

选择 Weixin，按提示用自己的微信扫码，设置私聊配对或白名单，关闭群聊和全体用户访问。首次测试可在机器人私聊里发「请计算 17×23，只回复结果」，等收到 `391` 再确认往返成功。之后就可以发总结、资料整理等普通任务。需要持续运行时，按 Hermes 文档给该 profile 注册网关服务。扫码、配对、兼容性及诊断见 [官方 Weixin 文档](https://hermesagent.com/docs/user-guide/messaging/weixin)。

这里的微信会话是机器人私聊。查看桌面端已经同步的历史消息，走下方的归档接口。

## 可选接入已归档的微信资料

在同一个 Python 3.12 虚拟环境安装两个 skill 的依赖。从安装包解压根目录运行。

```sh
python -m pip install -r skills/wechat-agent/requirements.txt -r skills/wechat-task-bridge/requirements.txt
```

用 [wechat-agent](../../wechat-agent/SKILL.md) 建好归档并通过 `check`。把下面这段合入指定 profile 的 `config.yaml`。将示例替换为你的 Python、脚本和一个账号归档的绝对路径。两个 skill 没有并排安装时，在 `args` 内补 `--agent-script` 及归档 CLI 脚本绝对路径。

```yaml
mcp_servers:
  wechat_archive:
    command: "/path/to/venv/bin/python"
    args:
      - "/path/to/skills/wechat-task-bridge/scripts/wechat_mcp.py"
      - "--archive"
      - "/path/to/one-account-archive"
    timeout: 20
platform_toolsets:
  weixin:
    - wechat_archive
```

上例适用于允许按平台选择 MCP 工具集的 Hermes。在当前版本中核对微信平台实际可调用的工具。配置单独用于已配对或白名单限定的个人 profile。归档服务用本机 stdio，启动后固定读取一个归档。默认不回传消息正文。如确需通过微信查正文，可由使用者在启动项加 `--include-text`。收藏和待处理工具会返回标题和链接，消息查询会返回会话标识、时间和消息 ID。模型提供商能看到实际传给模型的工具结果。

```sh
hermes -p wechat-tasks mcp test wechat_archive
hermes -p wechat-tasks tools list --platform weixin
```

让当前配置生效后，在机器人私聊发「请用微信归档工具查归档收到了多少条消息，只回数量和最后导入时间」。检查回复中的数字和 `wechat-agent --home PATH status` 一致。测试工具发现和测试手机回执是两个环节。配置参考见 [Hermes MCP 文档](https://hermesagent.com/docs/user-guide/features/mcp)。

## 相关实现

- 官方 Weixin 渠道负责传输、配对和回复。独立使用 OpenClaw 时，可查看 [腾讯 OpenClaw 微信渠道](https://github.com/Tencent/openclaw-weixin/blob/main/README.zh_CN.md)。
- 含义和边界类似的本机只读查询项目见 [Wechat-MCP](https://github.com/xerlxzx/Wechat-MCP)。此 skill 直接复用随包的 SQLite 归档及读取 CLI。
- 选择别的 MCP 客户端时可复用同一个 stdio 服务。入口只有读取命令，发布消息由已配置的机器人通道处理。
