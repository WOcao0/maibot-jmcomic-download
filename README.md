# 多源漫画下载（MaiBot 插件）

把漫画按章节下载、转成 PDF 发到聊天，并把「搜索 / 详情 / 下载」暴露成 LLM 可调用的工具。
在原有 JM 下载内核上增加漫画源层：

| 源 | 内容 | 默认可用性 |
| --- | --- | --- |
| `copymanga`（拷贝漫画） | 中文全年龄漫画 | 默认开启 |
| `mangadex` | 按 `contentRating` 分级过滤（`safe` / `suggestive` / `erotica` / `pornographic`） | 默认只取 `safe` + `zh,zh-hk,en` |
| `jm`（禁漫天堂） | R18 源，`jmcomic` 内核 | 默认关闭，需要 R18 总开关放行 |

移植自 AstrBot 插件 [`astrbot_plugin_comic_download`](https://github.com/Aurora-xaa/astrbot_plugin_comic_download)
（作者 Aurora-xaa），JM 内核仍是 [jmcomic](https://github.com/hect0x7/JMComic-Crawler-Python)。

## 功能

- 多源搜索 / 详情 / 按章节下载；工具为 `manga_search`、`manga_detail`、`manga_download`。
- 章节选择支持 `3`、`1-5`、`1,3,5`，留空为整本（受单次上限限制）。
- R18 总开关 + 黑/白名单模式 + 用户（QQ）名单 / 群号名单；默认关闭。
  - 关闭时：JM 源不可用；MangaDex 只返回 `safe`（可配置加上 `suggestive`）。
  - 搜索、详情、下载三处都做分级拦截，不只是隐藏指令。
- PDF 加密：同一批下载的 PDF 共用一个随机字母数字密码，密码节点单独放一条，和全部 PDF 一起放进同一个合并转发。
- 防膨胀：WebP 等非 PDF 原生图片先转 JPEG 再嵌入；默认 JPEG 质量 70。
- 单 PDF 体积上限保护；临时文件按运行时目录隔离并自动清理。
- 可选 JM 账号登录；拷贝漫画可选 Token、MangaDex 可配置语言。

## 安装

**方式一：WebUI 导入 ZIP（推荐）**

插件页 → 从 ZIP 安装 → 选 `maibot-jmcomic-download.zip` → 重启麦麦。

**方式二：手动放目录**

把 `maibot-jmcomic-download` 目录整体放进 MaiBot 的 `plugins/`：

```
plugins/
└── maibot-jmcomic-download/
    ├── _manifest.json
    ├── __init__.py
    ├── plugin.py
    ├── common.py
    ├── jm_client.py
    ├── manga/
    │   ├── base.py
    │   ├── hub.py
    │   ├── jm.py
    │   ├── copymanga.py
    │   └── mangadex.py
    └── requirements.txt
```

依赖已在 `_manifest.json` 的 `dependencies` 里声明（`jmcomic`、`img2pdf`、`Pillow`、`pikepdf`、`requests`）。
装不上就手动补到 MaiBot 的 Python 环境：

```bash
pip install jmcomic img2pdf Pillow pikepdf requests
```

> **必须开启「能力 → 文件功能」**。不开的话 PDF 发不出去，插件会把文件存到
> `data/plugins/<插件>/exports/<时间戳>/` 并回路径。

## 配置

WebUI 插件配置页编辑，或改插件目录下的 `config.toml`：

```toml
[plugin]
enabled = true
config_version = "2.0.0"

[download]
proxy = ""                   # http://127.0.0.1:7890
max_album_chapters = 5       # 单次最多下载几话
max_file_mb = 45             # 单个 PDF 体积上限（MiB）
encrypt_pdf = true
jpeg_quality = 70
pdf_password_length = 12
image_threads = 8
photo_threads = 4
download_timeout_s = 840
cleanup_seconds = 1800
detail_chapter_limit = 60
enable_commands = true

[sources]
enabled = "copymanga,mangadex,jm"   # 启用的漫画源，逗号分隔

[r18]
allow = false                # R18 总开关
mode = "blacklist"           # blacklist=名单内禁用；whitelist=仅名单内允许
user_id_list = ""            # QQ 号，逗号/空格/换行分隔
group_id_list = ""           # 群号

[copymanga]
api_base = "https://api.copy202601.com"
image_quality = 1500         # 800 或 1500
timeout_s = 20
token = ""                   # 可选 Token

[mangadex]
api_base = "https://api.mangadex.org"
languages = "zh,zh-hk,en"
include_suggestive = false   # R18 关闭时是否包含 suggestive
timeout_s = 20

[login]                      # 仅 JM 源使用；两项都填才启用
username = ""
password = ""
```

### R18 控制说明

- `r18.allow = false`：JM 源完全不可用；MangaDex 只返回 `safe`（`include_suggestive=true` 时加 `suggestive`）。
- `r18.allow = true` + `mode = "blacklist"`：默认允许，名单内的用户/群禁止。
- `r18.allow = true` + `mode = "whitelist"`：默认禁止，仅名单内的用户/群允许。
- 名单匹配规则：用户 QQ 在 `user_id_list` 中，或群号在 `group_id_list` 中即算「命中名单」。
- 用户/群信息由 MaiBot 命令/工具上下文传入，不来自模型参数。

## 给 LLM 的工具

| 工具 | 作用 | 参数 |
| --- | --- | --- |
| `manga_search` | 搜索漫画（默认全部已启用全年龄源） | `keyword`、`source`（可空）、`page` |
| `manga_detail` | 标题/作者/标签/简介/章节表 | `target`、`source`（可空） |
| `manga_download` | 下载并发送合并转发 PDF | `target`、`chapters`（可空）、`source`（可空） |

`source` 可填：`copymanga` / `mangadex` / `jm`（别名：`拷贝`、`md`、`禁漫`）。
省略时：搜索会搜全部已启用源；详情/下载会按目标格式自动识别源。
`manga_download` 明确要求模型**只在用户明确要求下载时调用**。

## 指令

| 指令 | 作用 |
| --- | --- |
| `/漫画搜 [源] <关键词>` | 搜索（缺省搜索全部已启用源） |
| `/漫画详 [源] <ID或链接>` | 查详情和章节 |
| `/漫画 [源] <ID或链接> [章节]` | 下载并转 PDF |
| `/jm <ID或链接> [p<话数>]` | JM 源下载（需开启 R18） |
| `/jmv <ID或链接>` | JM 源详情（需开启 R18） |
| `/jm搜 <关键词>` | JM 源搜索（需开启 R18） |

示例：
```
/漫画搜 海贼王
/漫画搜 copymanga 芙莉莲
/漫画 copymanga:zangsongdefulilianwaizhuan 1-3
/漫画 mangadex:77bee52c-d2d6-44ad-a33a-1734c1fe696a 75
/漫画 123456 p1-3
```

源前缀可写成 `copymanga 目标` 或 `copymanga:目标`；章节可写 `3`、`1-5`、`1,3,5` 或 `p3`。
目标自动识别规则：MangaDex 的 UUID / mangadex 链接 → `mangadex`；`/album/`、纯数字、
`a123`、`p123` → `jm`；含 copymanga/mangacopy 的链接或字母数字路径 → `copymanga`。

## 已知限制

1. **拷贝漫画 API 为逆向接口**，可能换域名、改签名或触发风控（210）；失败时错误信息会提示，稍后重试或修改 `copymanga.api_base`。
2. **MangaDex 中文翻译有限**，可在 `mangadex.languages` 中增减语言（默认 `zh,zh-hk,en`）。
3. **单次下载耗时**：下载必须在工具调用内完成；工具超时 15 分钟，插件自身 `download_timeout_s` 默认 840 秒。
4. **合并转发依赖平台**；发送失败会退回逐个文件上传，全部失败会保留到本地 exports 目录并回路径。
5. 遵守所在地法律法规与平台规则，只下载你有权访问的内容。

## 致谢与许可

- 原始 AstrBot 插件：[Aurora-xaa/astrbot_plugin_comic_download](https://github.com/Aurora-xaa/astrbot_plugin_comic_download)
- 本移植版源码与发布：[WOcao0/maibot-jmcomic-download](https://github.com/WOcao0/maibot-jmcomic-download)
- JM 下载内核：[hect0x7/JMComic-Crawler-Python](https://github.com/hect0x7/JMComic-Crawler-Python)（MIT）
- 图片转 PDF：[josch/img2pdf](https://github.com/josch/img2pdf)（LGPL）
- 拷贝漫画接口与签名规则参考：[bandcomic/RESTful-copymanga-api](https://github.com/bandcomic/RESTful-copymanga-api)、[misaka10843/copymanga-downloader](https://github.com/misaka10843/copymanga-downloader)

**许可证：AGPL-3.0**。上游 `astrbot_plugin_comic_download` 采用 AGPL-3.0，本移植版是其衍生作品，沿用同一许可证（见 `LICENSE`）。
