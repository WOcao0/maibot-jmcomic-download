"""多源漫画下载（MaiBot 插件）。

把拷贝漫画、MangaDex、JM 等源的漫画按章节下载并转成 PDF 发送，
同时向 LLM 暴露搜索/详情/下载工具。

移植自 AstrBot 插件 `astrbot_plugin_comic_download`
（作者 Aurora-xaa，https://github.com/Aurora-xaa/astrbot_plugin_comic_download）。

模块划分：
    plugin.py     入口、配置模型、生命周期、Tool/Command 组件、文件发送
    common.py     公共 PDF 合成/加密、章节表达式解析、文件清理
    jm_client.py  JM 同步内核（jmcomic 登录、搜索、详情、章节选择、下载）
    manga/        统一漫画源接口与拷贝漫画、MangaDex、JM 适配器
"""

from .plugin import JMComicPlugin, create_plugin

__all__ = ["JMComicPlugin", "create_plugin"]
