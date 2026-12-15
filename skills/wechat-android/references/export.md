# Android 可读导出 v1

## 谁准备输入

使用者在有权限的本地环境准备一致的明文 SQLite 导出。工具只读该目录，无法从未授权的客户端目录或加密库生成它。遇到不兼容的表结构，请让自己的导出程序映射下列字段，在**新建导出库**中写入。不要改原库。可直接参考 [example.py](../scripts/example.py) 的建表、批次和清单生成逻辑，替换合成数据来源。

一次导出只含一个可核实的内部账号。应从已确认归属的导出环境取得该账号，在各库独立核实身份后写入。不要使用昵称、目录后缀或根据命令参数反填身份。导入器比对清单、三库、命令和目标归档，无法鉴别上游伪造或标错的身份。

## 文件与字段

导出目录含下列三个固定文件、可选配对的同名 `-wal`、`manifest.json` 和可选 `media/`。仅提交给自己本地的导入命令。三库都要有 `export_info(account TEXT,generation INTEGER)`，各一行。每批使用同一个递增正整数，重放沿用原值，旧批次会被拒绝。每份 SQLite 独立验证，批次一致不证明跨库的事务同时发生。

| 文件 | 表和字段 |
| --- | --- |
| EnMicroMsg.db | `message(msgId INTEGER PRIMARY KEY,msgSvrId TEXT,talker TEXT,createTime INTEGER,isSend INTEGER,type INTEGER,content TEXT)` 和 `rcontact(username TEXT PRIMARY KEY,nickname TEXT,conRemark TEXT,verifyFlag INTEGER)` |
| enFavorite.db | `FavItemInfo(localId INTEGER PRIMARY KEY,type INTEGER,updateTime INTEGER,xml TEXT)` |
| WxFileIndex.db | `attachment(msgId INTEGER,category TEXT,slot INTEGER,path TEXT,expectedSize INTEGER,sha256 TEXT,PRIMARY KEY(msgId,category,slot))` |

- 保持原始毫秒时间、正整数本地消息 ID 和精确十进制服务器 ID（无 ID 明确填 `0`，不要经过浮点数）。建议每批同一会话每个非零服务器 ID 只给一个当前版本。同键多行按本地 ID 升序处理，重复附件槽位会拒绝整批。每批至少含一条普通消息。方向为收到 0、发出 1。群入站正文可带 `发送者ID:\n` 前缀。类型 49 的卡片读取常见 XML 子类型，其他类型原样保存。原字段写入版本表，群前缀仅在查询正文中拆分。
- 对适用的导出，联系人标志位 8 标识公众号，入站推送单列。不同版本需先核对映射。联系人和收藏每次替换本来源快照，未同步的空表只能代表这批没有数据。要保留历史请先备份。不要伪造空表来跳过缺失的库。
- 从获准读取的图片、视频、语音、文件和文件索引记录（例如 ImgInfo2、videoinfo2、voiceinfo、appattach、WxFileIndex3）按稳定消息身份联结成 `attachment`。只列本批普通消息。按本地消息 ID、种类、非负槽号区分多件附件，跨批保持槽号稳定。不得只凭同名文件推断关联。没有下载记录时路径填空字符串。对已知图片、语音、视频、表情和文件卡片，缺主件索引时自动补一条待核对状态。
- 类别为 `file`、`image_full`、`image_hd`、`image_thumb`、`voice`、`video_full`、`video_thumb`、`emoji`、`record`、`other`。缩略图独立登记。路径为 `media/` 下使用正斜杠的相对路径。按导出授权范围整理内部媒体、下载和外部存储，保留子目录避免重名。程序只读已列出的路径，不扫描其它文件。
- 支持以 `⌖` 结尾的指针文件，内容恰为带连字符的 36 字节 ASCII UUID。按导出约定将对应实体放在 `media/.ref/d/UUID`。导出者若已核对索引中的 linkUUID，也可直接填写该相对实体路径。禁止绝对路径、上跳、软链接和多硬链接。程序不会递归跟随指针。
- 预期大小填原件或该预览自身的正整数字节数，预期摘要填对应实体的 64 位小写十六进制 SHA-256，未知项用 SQL NULL。两项都未知会标为 `unverified`。请使用独立的预期值，无法仅靠文件自身长度判断下载完毕。

## 一致性要求

由导出方冻结副本并生成 UTF-8 JSON 清单，顶层键为 `version`（整数 1）、`account`、`generation`、`sha256`。最后一项是从三个数据库文件名及每个实际存在的 WAL 文件名到完整文件 SHA-256 小写十六进制的映射。不要包含绝对路径或媒体摘要。参见 [seal 函数](../scripts/example.py)。

优先让导出方用 SQLite 一致性备份生成独立数据库。若保留 WAL，需要完整配对且截至最后一帧都已提交，不允许回滚日志。取前取后核对文件集合、大小和摘要，变化时重新导出。需要 WAL 的库若上游漏交日志再生成清单，读者无法证明缺失历史。不要自行丢弃 WAL、截断或对坏副本重算清单。

导入时两遍校验文件和清单，在受限临时副本上检查非空 WAL 帧长度，核对 SQLite 实际识别和完成检查点的帧数，再逐库执行 `integrity_check` 与身份核验。未通过就停止。清单用于发现损坏，不提供来源认证。只接受可信的本地导出，避免让其他进程同时修改输入或输出。
