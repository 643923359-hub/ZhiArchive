"""仅在本机执行一次 Pin 诊断，默认使用合成数据。"""

import asyncio
import json
import os
import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from html.parser import HTMLParser
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from archive.services import AppServices

UNKNOWN = "unknown"
SOCKET = Path("/tmp/zhi-pin-local/once.sock")
Row = dict[str, str | int | bool]


class Media(HTMLParser):
    """只统计标签，不解析或访问资源地址。"""

    images = 0
    other = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        """按出现次数统计图片，标记其他媒体。"""
        if tag == "img":
            self.images += 1
        elif tag in {
            "video",
            "audio",
            "iframe",
            "embed",
            "object",
            "svg",
            "canvas",
            "source",
        }:
            self.other = True


def visible(value: Any) -> int | str:
    """按列表清洗规则估算文本长度，未知块不猜测。"""
    from archive.core.profile import clean_profile_text

    if isinstance(value, str):
        return len(clean_profile_text(value, None))
    if not isinstance(value, list):
        return UNKNOWN
    parts = []
    for block in value:
        if not isinstance(block, dict):
            return UNKNOWN
        if block.get("type") == "image":
            continue
        if block.get("type") != "text" or not isinstance(block.get("content"), str):
            return UNKNOWN
        parts.append(block["content"])
    return len(clean_profile_text(" ".join(parts), None))


def measure(item: dict[str, Any], number: int) -> Row:
    """只返回固定字段、枚举、数字和布尔值。

    Args:
        item: 解析前的单条想法。
        number: 本次调用内的临时序号。
    """
    from archive.core.profile import PROFILE_EXCERPT_MAX_CHARS, pin_text_field

    content = item.get("content")
    html = item.get("content_html")
    field = pin_text_field(item)
    selected = item.get(field)
    clean = visible(selected) if isinstance(selected, str) else UNKNOWN
    kinds = {
        str: "string",
        list: "array",
        dict: "object",
        int: "number",
        float: "number",
        bool: "boolean",
        type(None): "null",
    }
    media = Media()
    markup = html if isinstance(html, str) else content
    if isinstance(markup, str):
        media.feed(markup)
        media.close()
    other = media.other
    if isinstance(content, str) and isinstance(html, str) and content != html:
        alternate = Media()
        alternate.feed(content)
        alternate.close()
        other |= alternate.other
    images: int | str = UNKNOWN
    if isinstance(content, list):
        images = 0
        for block in content:
            kind = block.get("type") if isinstance(block, dict) else None
            if kind == "image":
                images += 1
            elif kind != "text":
                other = True
    if isinstance(content, dict) or any(
        k in item for k in ("video", "audio", "attachments", "media")
    ):
        other = True
    flags = {
        item[k] for k in ("is_truncated", "truncated") if isinstance(item.get(k), bool)
    }
    return {
        "sample": number,
        "content_present": "content" in item,
        "content_type": kinds.get(type(content), UNKNOWN)
        if "content" in item
        else UNKNOWN,
        "content_size": len(content) if isinstance(content, (str, list)) else UNKNOWN,
        "content_visible": visible(content),
        "html_present": "content_html" in item,
        "html_size": len(html) if isinstance(html, str) else UNKNOWN,
        "html_visible": visible(html) if isinstance(html, str) else UNKNOWN,
        "selected": field if isinstance(selected, str) else UNKNOWN,
        "clean_length": clean,
        "local_clip": clean > PROFILE_EXCERPT_MAX_CHARS
        if isinstance(clean, int)
        else UNKNOWN,
        "platform_truncated": flags.pop() if len(flags) == 1 else UNKNOWN,
        "html_images": media.images if isinstance(markup, str) else UNKNOWN,
        "block_images": images,
        "unknown_media": True
        if other
        else (False if isinstance(content, list) else UNKNOWN),
        "text_review": "pending",
        "media_review": "pending",
    }


async def diagnose(services: "AppServices") -> dict[str, Any]:
    """复用服务内 Reader，缓存命中时不再请求。"""
    from archive.core.profile import ProfileContentType
    from archive.mcp_server import resolve_profile_people

    rows: list[Row] = []
    observed = False

    def observe(items: list[Any]) -> None:
        """同步统计并丢弃原始引用。"""
        nonlocal observed
        observed = True
        for item in items:
            if isinstance(item, dict):
                rows.append(measure(item, len(rows) + 1))

    people = await resolve_profile_people(services, None)
    config = await services.mcp_config.get_config()
    if people == "someone" or not config["enabled"]:
        return {"status": "stopped_unknown"}
    await services.ensure_reader_started()
    page = await services.reader.submit_profile(
        content_type=ProfileContentType.PIN,
        people=people,
        offset=0,
        limit=3,
        collection_id=None,
        timeout=config["reader_timeout_seconds"],
        observe_pins=observe,
    )
    if not observed:
        return {"status": "cache_unknown"}
    for row, parsed in zip(rows, page.items, strict=False):
        row["excerpt_length"] = len(parsed.excerpt)
    return {"status": "pending" if rows else UNKNOWN, "samples": rows}


def check_directory() -> None:
    """确认进程间通信目录仅属于本用户。"""
    info = SOCKET.parent.lstat()
    if SOCKET.parent.is_symlink() or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise PermissionError("Unsafe IPC directory")


@asynccontextmanager
async def local_bridge(services: "AppServices") -> AsyncIterator[None]:
    """显式启用后只接受一次容器内固定指令，无网络监听。"""
    if os.getenv("ZHI_PIN_DIAGNOSTIC") != "1" or sys.platform != "linux":
        yield
        return
    SOCKET.parent.mkdir(mode=0o700, exist_ok=True)
    check_directory()
    used = False

    async def handle(
        reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        """拒绝其他指令，错误不回显异常详情。"""
        nonlocal used
        try:
            if await asyncio.wait_for(reader.readline(), 3) != b"pin-once\n" or used:
                return
            used = True
            try:
                report = await diagnose(services)
            except Exception:  # noqa: BLE001 - 隐私边界，禁止异常详情进入输出或日志
                report = {"status": "stopped_unknown"}
            writer.write(json.dumps(report).encode() + b"\n")
            await writer.drain()
        except (OSError, ValueError, asyncio.TimeoutError):
            return
        finally:
            writer.close()

    server = await asyncio.start_unix_server(handle, path=SOCKET)
    try:
        async with server:
            yield
    finally:
        SOCKET.unlink(missing_ok=True)


async def run_live() -> str:
    """向本机服务发送固定指令，不传递账号或凭据。"""
    check_directory()
    reader, writer = await asyncio.open_unix_connection(SOCKET)
    try:
        writer.write(b"pin-once\n")
        await writer.drain()
        return json.dumps(json.loads(await reader.readline()))
    finally:
        writer.close()


def self_test() -> str:
    """以合成边界样本检查实际摘要长度。"""
    from archive.core.profile import parse_pin_item

    item = {"content": "甲" * 801, "content_html": "<p>乙</p><img>"}
    row = measure(item, 1)
    row["excerpt_length"] = len(parse_pin_item(item).excerpt)
    if not row["local_clip"] or row["excerpt_length"] != 800 or row["html_images"] != 1:
        raise ValueError
    return json.dumps({"status": "synthetic_ok", "samples": [row]})


if __name__ == "__main__":
    try:
        if sys.argv[1:] == ["--live"]:
            print(asyncio.run(run_live()))
        elif sys.argv[1:] in ([], ["--self-test"]):
            from tempfile import TemporaryDirectory

            with TemporaryDirectory() as temporary:
                os.environ["LOG_DIR"] = temporary
                print(self_test())
        else:
            raise ValueError
    except Exception:  # noqa: BLE001 - 隐私边界，禁止异常详情进入输出或日志
        sys.exit('{"status":"stopped_unknown"}')
