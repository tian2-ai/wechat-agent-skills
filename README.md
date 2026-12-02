# WeChat Agent Skills

用自己的桌面微信建一个本地归档。Agent 可以查询本机已同步的聊天和收藏，核对文件传输助手里的待处理资料，把能读到正文的公众号文章保存成 Obsidian 笔记。

从 [GitHub Releases](https://github.com/tian2-ai/wechat-agent-skills/releases/tag/v0.4.2) 下载完整安装包，按 [中文教程](docs/tutorial.zh-CN.md) 完成第一次接入。

| Skill | 用途 |
| --- | --- |
| [wechat-key-windows](skills/wechat-key-windows/SKILL.md) | Windows x64 取钥、校验和归档交接 |
| [wechat-key-local](skills/wechat-key-local/SKILL.md) | Apple Silicon Mac 本机取钥和校验 |
| [wechat-agent](skills/wechat-agent/SKILL.md) | 本地导入、只读查询、文章剪藏、附件归档及备份恢复 |

Windows x64 已通过真实账号首次取钥、消息回读和独立恢复。Apple Silicon 已验证现有密钥校验及归档，首次捕获请以本机预检为准。教程列出了使用独立样本验证的功能和还需要实机验证的场景。

安装包包含 skill、源码、教程及生成测试样本的脚本。只接入本人或明确授权的账号数据。密钥、聊天备份和 Obsidian 笔记保留在你指定的本地或备份位置。Mac 包内附 [上游来源和许可](skills/wechat-key-local/scripts/vendor/SOURCE.md)。Windows 使用 [固定版本的上游工具](https://github.com/TheRaptors/wechat-cli/releases/tag/v0.2.6)，安装包内不含该可执行文件。
