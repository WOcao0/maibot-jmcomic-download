"""离线自检：不启动 MaiBot，只验证导入、组件注册与纯函数逻辑。

用法：
    python _selftest.py
    JM_TEST_ALBUM=<本子ID> python _selftest.py   # 额外跑详情与章节实测

说明：本脚本按「包」方式加载同目录代码，因此不依赖仓库目录叫什么名字。
"""

import importlib.util
import json
import os
import sys
import tempfile
from pathlib import Path

PKG_DIR = Path(__file__).resolve().parent
PKG_NAME = "_jmcomic_under_test"

_spec = importlib.util.spec_from_file_location(
    PKG_NAME,
    PKG_DIR / "__init__.py",
    submodule_search_locations=[str(PKG_DIR)],
)
if _spec is None or _spec.loader is None:
    raise RuntimeError(f"无法加载插件包：{PKG_DIR}")
_pkg = importlib.util.module_from_spec(_spec)
sys.modules[PKG_NAME] = _pkg
_spec.loader.exec_module(_pkg)

from _jmcomic_under_test import create_plugin  # noqa: E402
from _jmcomic_under_test.plugin import (  # noqa: E402
    is_r18_allowed,
    split_id_set,
)
from _jmcomic_under_test.jm_client import (  # noqa: E402
    JMComicService,
    build_pdf_from_images,
    encrypt_pdf_file,
    format_album_detail,
    generate_pdf_password,
    parse_album_id,
    parse_chapter_spec,
    parse_target,
    sanitize_filename,
)
from _jmcomic_under_test.common import MangaError  # noqa: E402
from _jmcomic_under_test.manga import (  # noqa: E402
    Chapter,
    CopyMangaSource,
    MangaDexSource,
    detect_source_id,
    resolve_source_id,
    select_chapters,
)

failures = []


def check(name, actual, expected):
    if actual != expected:
        failures.append(f"{name}: 期望 {expected!r}，实际 {actual!r}")
        print(f"  FAIL {name}: 期望 {expected!r}，实际 {actual!r}")
    else:
        print(f"  ok   {name}")


print("\n== 1. 导入与实例化 ==")
plugin = create_plugin()
print(f"  ok   插件实例: {type(plugin).__name__}")
check("config_model", plugin.config_model.__name__, "JMConfig")
check(
    "配置默认值",
    (plugin.config_model().download.max_album_chapters, plugin.config_model().download.max_file_mb),
    (5, 45),
)
check("PDF 默认加密", plugin.config_model().download.encrypt_pdf, True)
check("JPEG 质量默认 70", plugin.config_model().download.jpeg_quality, 70)
check("登录用户名为空", plugin.config_model().login.username, "")
check("默认启用三源", plugin.config_model().sources.enabled, "copymanga,mangadex,jm")
check("R18 默认关闭", plugin.config_model().r18.allow, False)
check("默认 R18 模式", plugin.config_model().r18.mode, "blacklist")
check("MangaDex 默认语言", plugin.config_model().mangadex.languages, "zh,zh-hk,en")
check("MangaDex 默认不含 suggestive", plugin.config_model().mangadex.include_suggestive, False)
manifest = json.loads((PKG_DIR / "_manifest.json").read_text(encoding="utf-8"))
check("manifest 声明 send.forward", "send.forward" in manifest.get("capabilities", []), True)
check("manifest 依赖 requests", any(d.get("name") == "requests" for d in manifest.get("dependencies", [])), True)

print("\n== 2. 组件注册 ==")
components = []
for attr_name, attr in vars(type(plugin)).items():
    info = getattr(attr, "__maibot_component_info__", None)
    if info is not None:
        components.append((type(info).__name__, getattr(info, "name", attr_name), attr_name))
for kind, name, attr_name in components:
    print(f"  ok   {kind:<22} name={name:<22} 方法={attr_name}")
tool_names = {n for k, n, _ in components if "Tool" in k}
command_names = {n for k, n, _ in components if "Command" in k}
check("Tool 数量", len(tool_names), 3)
check("Command 数量", len(command_names), 6)
check("Tool 名称", sorted(tool_names), ["manga_detail", "manga_download", "manga_search"])
check("Command 名称", sorted(command_names), [
    "jm_command_detail", "jm_command_download", "jm_command_search",
    "manga_command_detail", "manga_command_download", "manga_command_search",
])
check("Tool/Command 不重名", bool(tool_names & command_names), False)

print("\n== 3. 目标解析 ==")
check("纯数字", parse_target("123456"), ("album", "123456"))
check("本子链接", parse_target("https://example.org/album/123456/title"), ("album", "123456"))
check("章节链接", parse_target("https://example.org/photo/654321"), ("photo", "654321"))
check("a 前缀", parse_target("a123456"), ("album", "123456"))
check("p 前缀", parse_target("p654321"), ("photo", "654321"))
check("query id", parse_target("https://example.org/x?id=9988"), ("album", "9988"))
check("夹字", parse_target("123谁还没看过456"), ("album", "123456"))
check("空输入", parse_target("   "), None)
check("无数字", parse_target("abc"), None)
check("详情只认本子", parse_album_id("p654321"), None)

print("\n== 4. 章节表达式 ==")
check("空=全部", parse_chapter_spec(""), None)
check("all=全部", parse_chapter_spec("ALL"), None)
check("单话", parse_chapter_spec("3"), [3])
check("区间", parse_chapter_spec("1-5"), [1, 2, 3, 4, 5])
check("倒序区间", parse_chapter_spec("5-1"), [1, 2, 3, 4, 5])
check("混合", parse_chapter_spec("1,3,5-7"), [1, 3, 5, 6, 7])
check("中文逗号", parse_chapter_spec("1，3"), [1, 3])
try:
    parse_chapter_spec("abc")
    failures.append("非法表达式未报错")
    print("  FAIL 非法表达式未报错")
except Exception as exc:
    print(f"  ok   非法表达式被拒: {type(exc).__name__}")

print("\n== 5. 文件名清洗 ==")
check("非法字符", sanitize_filename('a/b:c*?"<>|d'), "a_b_c______d")
check("空名", sanitize_filename("   "), "comic")
check("超长截断", len(sanitize_filename("x" * 100)), 60)

print("\n== 6. 密码、PDF 合成与加密 ==")
password = generate_pdf_password(12)
check("随机密码长度", len(password), 12)
check("随机密码只含字母数字", password.isalnum(), True)
check("随机密码含字母和数字", any(c.isalpha() for c in password) and any(c.isdigit() for c in password), True)
try:
    JMComicService(username="user", password="")._ensure_auth()
    failures.append("缺少密码时未报错")
    print("  FAIL 缺少密码时未报错")
except Exception as exc:
    print(f"  ok   登录配置不完整被拒: {type(exc).__name__}")

try:
    from PIL import Image
    import img2pdf
    import pikepdf

    with tempfile.TemporaryDirectory() as temp_dir:
        temp = Path(temp_dir)
        webp_path = temp / "page1.webp"
        jpg_path = temp / "page2.jpg"
        image = Image.new("RGB", (240, 360))
        pixels = image.load()
        for y in range(360):
            for x in range(240):
                pixels[x, y] = ((x * 5 + y) % 256, (y * 3) % 256, (x + y * 7) % 256)
        image.save(webp_path, "WEBP", quality=80)
        image.save(jpg_path, "JPEG", quality=85)
        direct = temp / "direct.pdf"
        direct.write_bytes(img2pdf.convert([str(webp_path)]))
        output = temp / "test.pdf"
        build_pdf_from_images([webp_path, jpg_path], output)
        check("PDF 生成成功", output.is_file() and output.stat().st_size > 0, True)
        print(
            f"  info WebP 直接转 PDF {direct.stat().st_size} 字节；"
            f"当前流程 2 页 {output.stat().st_size} 字节"
        )
        encrypt_pdf_file(output, password)
        try:
            pikepdf.open(output)
            opened_without_password = True
        except pikepdf.PasswordError:
            opened_without_password = False
        check("无密码打不开加密 PDF", opened_without_password, False)
        with pikepdf.open(output, password=password) as pdf:
            check("加密 PDF 页数", len(pdf.pages), 2)
except Exception as exc:
    failures.append(f"PDF 测试失败: {exc}")
    print(f"  FAIL PDF 测试: {type(exc).__name__}: {exc}")

print("\n== 7. 多话共用密码 ==")
try:
    import types
    import jmcomic
    from PIL import Image

    with tempfile.TemporaryDirectory() as temp_dir:
        temp = Path(temp_dir)
        sample = Image.new("RGB", (160, 240), (60, 110, 160))
        fake_items = []
        for chapter_index in (1, 2):
            image_paths = []
            for page_index in (1, 2):
                image_path = temp / f"chapter{chapter_index}-{page_index}.webp"
                sample.save(image_path, "WEBP", quality=80)
                image_paths.append(str(image_path))
            photo = types.SimpleNamespace(
                photo_id=str(chapter_index),
                album_index=chapter_index,
                name=f"chapter{chapter_index}",
                indextitle="",
            )
            manifest = types.SimpleNamespace(image_filepath_list=image_paths)
            fake_items.append(
                types.SimpleNamespace(photo=photo, album=None, manifest=manifest, downloader=None)
            )

        class FakeBatch(list):
            failed = {}

        def fake_download_photo(photo_ids, option, check_exception=False):
            return FakeBatch(fake_items)

        original_download_photo = jmcomic.download_photo
        jmcomic.download_photo = fake_download_photo
        try:
            artifacts, warning = JMComicService().download(
                ["1", "2"],
                temp / "mock-work",
                encrypt_pdf=True,
                password_length=10,
            )
        finally:
            jmcomic.download_photo = original_download_photo
        check("多话产物数", len(artifacts), 2)
        check("多话共用一个密码", len({artifact.password for artifact in artifacts}), 1)
        check("密码非空", bool(artifacts and artifacts[0].password), True)
        print(f"  info 警告：{warning or '无'}")
except Exception as exc:
    failures.append(f"多话共用密码测试失败: {exc}")
    print(f"  FAIL 多话共用密码测试: {type(exc).__name__}: {exc}")

print("\n== 7b. R18 策略与源路由 ==")
check("R18 总开关关闭", is_r18_allowed(allow=False, mode="blacklist", user_ids={"1"}, group_ids={"9"}, user_id="1", group_id="9"), False)
check("R18 黑名单放行未命中用户", is_r18_allowed(allow=True, mode="blacklist", user_ids={"1"}, group_ids=set(), user_id="2", group_id=""), True)
check("R18 黑名单拦截命中用户", is_r18_allowed(allow=True, mode="blacklist", user_ids={"1"}, group_ids=set(), user_id="1", group_id=""), False)
check("R18 黑名单拦截命中群", is_r18_allowed(allow=True, mode="blacklist", user_ids=set(), group_ids={"9"}, user_id="2", group_id="9"), False)
check("R18 白名单默认拒绝", is_r18_allowed(allow=True, mode="whitelist", user_ids={"1"}, group_ids=set(), user_id="2", group_id=""), False)
check("R18 白名单命中用户", is_r18_allowed(allow=True, mode="whitelist", user_ids={"1"}, group_ids=set(), user_id="1", group_id=""), True)
check("R18 白名单命中群", is_r18_allowed(allow=True, mode="whitelist", user_ids=set(), group_ids={"9"}, user_id="2", group_id="9"), True)
check("名单拆分", split_id_set("1, 2，3\n4"), {"1", "2", "3", "4"})
check("别名拷贝", resolve_source_id("拷贝"), "copymanga")
check("别名 md", resolve_source_id("md"), "mangadex")
check("别名禁漫", resolve_source_id("禁漫"), "jm")
check("自动识别 mangadex", detect_source_id("https://mangadex.org/title/77bee52c-d2d6-44ad-a33a-1734c1fe696a"), "mangadex")
check("自动识别 mangadex uuid", detect_source_id("77bee52c-d2d6-44ad-a33a-1734c1fe696a"), "mangadex")
check("自动识别 jm 数字", detect_source_id("123456"), "jm")
check("自动识别 jm 链接", detect_source_id("https://example.org/album/123456"), "jm")
check("自动识别 copymanga", detect_source_id("zangsongdefulilianwaizhuan"), "copymanga")
check("自动识别 copymanga 链接", detect_source_id("https://www.mangacopy.com/comic/haizeiwang"), "copymanga")

print("\n== 7c. 通用章节选择 ==")
chapters = [
    Chapter(id="c1", index=1, title="第一话"),
    Chapter(id="c2", index=2, title="第二话"),
    Chapter(id="c3", index=3, title="第三话"),
]
selected, notice = select_chapters(chapters, "2-3", max_chapters=5)
check("选择 2-3", [c.id for c in selected], ["c2", "c3"])
check("选择 2-3 无截断提示", notice, "")
selected, notice = select_chapters(chapters, "", max_chapters=2)
check("全选受上限截断", [c.id for c in selected], ["c1", "c2"])
check("截断提示存在", "单次最多 2 话" in notice, True)
try:
    select_chapters(chapters, "9", max_chapters=5)
    failures.append("缺失章节未报错")
    print("  FAIL 缺失章节未报错")
except MangaError as exc:
    print(f"  ok   缺失章节被拒: {exc}")

print("\n== 7d. 各源解析与 R18 过滤（mock）==")
try:
    md = MangaDexSource(include_suggestive=False)
    captured = {}

    def fake_md_get(path, params):
        captured[path] = params
        return {
            "data": [
                {"id": "safe-id", "attributes": {"title": {"en": "Safe Title"}, "contentRating": "safe", "tags": []}, "relationships": []},
                {"id": "suggestive-id", "attributes": {"title": {"en": "Suggestive Title"}, "contentRating": "suggestive", "tags": []}, "relationships": []},
                {"id": "erotica-id", "attributes": {"title": {"en": "Erotica Title"}, "contentRating": "erotica", "tags": []}, "relationships": []},
            ]
        }

    md._get_json = fake_md_get  # type: ignore[method-assign]
    results = md.search("x", 1, 10, allow_r18=False)
    check("MangaDex 关闭 R18 只留 safe", [r.id for r in results], ["safe-id"])
    ratings_param = [value for key, value in captured["/manga"] if key == "contentRating[]"]
    check("MangaDex 请求只带 safe", ratings_param, ["safe"])
    results = md.search("x", 1, 10, allow_r18=True)
    check("MangaDex 开启 R18 含 erotica", [r.id for r in results], ["safe-id", "suggestive-id", "erotica-id"])

    md2 = MangaDexSource(include_suggestive=False)
    r18_uuid = "11111111-2222-3333-4444-555555555555"
    md2._get_json = lambda path, params: (  # type: ignore[method-assign]
        {"data": {"id": r18_uuid, "attributes": {"title": {"en": "R18"}, "contentRating": "pornographic", "tags": []}, "relationships": []}}
        if path == f"/manga/{r18_uuid}"
        else {"data": []}
    )
    try:
        md2.detail(r18_uuid, allow_r18=False)
        failures.append("MangaDex R18 详情未被拦截")
        print("  FAIL MangaDex R18 详情未被拦截")
    except MangaError as exc:
        check("MangaDex R18 详情拦截原因", "pornographic" in str(exc), True)
        print(f"  ok   MangaDex R18 详情被拦截: {exc}")
    detail = md2.detail(r18_uuid, allow_r18=True)
    check("MangaDex 开启 R18 可取详情", detail.rating, "pornographic")

    cm = CopyMangaSource()
    cm._get_json = lambda path, params: {  # type: ignore[method-assign]
        "list": [
            {"name": "海贼王", "path_word": "haizeiwang", "author": [{"name": "尾田荣一郎"}]},
            {"name": "", "path_word": "bad"},
        ],
        "total": 1,
    }
    cm_items = cm.search("海贼王", 1, 10)
    check("拷贝漫画搜索条数", len(cm_items), 1)
    check("拷贝漫画来源", cm_items[0].source, "copymanga")
    check("拷贝漫画 id", cm_items[0].id, "haizeiwang")
    check("拷贝漫画作者", cm_items[0].author, "尾田荣一郎")
    headers = cm._headers()
    check("拷贝漫画签名头", len(headers.get("x-auth-signature", "")), 64)
    check("拷贝漫画 device 轮换字段", bool(headers.get("device") and headers.get("pseudoid")), True)
except Exception as exc:
    failures.append(f"源解析测试失败: {exc}")
    print(f"  FAIL 源解析测试: {type(exc).__name__}: {exc}")

print("\n== 8. 真实接口（搜索 + 详情）==")
test_album = os.environ.get("JM_TEST_ALBUM", "").strip()
try:
    svc = JMComicService()
    items = svc.search("test", page=1, limit=3)
    print(f"  ok   搜索返回 {len(items)} 条, 首条字段: {sorted(items[0].keys()) if items else '空'}")

    if not test_album:
        print("  skip 未设置 JM_TEST_ALBUM，跳过详情与章节实测")
    else:
        detail = svc.album_detail(test_album)
        text = format_album_detail(detail, chapter_limit=5)
        print(f"  ok   详情格式化 {len(text)} 字符, 章节数 {len(JMComicService.chapter_entries(detail))}")
        pids, notice = svc.select_photos(detail, "", 5)
        print(f"  ok   章节选择 -> {pids} | 提示: {notice or '无'}")
except Exception as exc:
    failures.append(f"真实接口失败: {exc}")
    print(f"  FAIL 真实接口: {type(exc).__name__}: {exc}")

print("\n== 结果 ==")
if failures:
    print(f"{len(failures)} 项失败:")
    for item in failures:
        print("  -", item)
    sys.exit(1)
print("全部通过")
