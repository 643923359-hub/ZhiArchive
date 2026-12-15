"""仅在本机执行一次 Pin 诊断，默认使用合成数据。"""

import asyncio
import json
import os
import socket
import stat
import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from html.parser import HTMLParser
from pathlib import Path
from typing import TYPE_CHECKING, Any

from tools.pin_protocol import MAX_BYTES, STOPPED, validate_response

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
                # 类型可计数，缺少可识别引用时仍标为未知。
                if not any(
                    isinstance(block.get(k), str) and block[k].strip()
                    for k in ("url", "src")
                ):
                    other = True
            elif kind != "text" or not isinstance(block.get("content"), str):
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


COMMAND = b"pin-once\n"
HANDSHAKE_SECONDS = 3
DIAGNOSIS_SECONDS = 315
WRITE_SECONDS = 2
CLEANUP_SECONDS = 1
CLIENT_SECONDS = 325


def check_directory() -> None:
    """只信任当前 UID 独占的真实目录。"""
    info = SOCKET.parent.lstat()
    if (
        not stat.S_ISDIR(info.st_mode)
        or info.st_uid != os.getuid()
        or stat.S_IMODE(info.st_mode) != 0o700
    ):
        raise PermissionError


def socket_info() -> os.stat_result:
    """拒绝链接、非套接字、其他所有者及宽松权限。"""
    info = SOCKET.lstat()
    if (
        not stat.S_ISSOCK(info.st_mode)
        or info.st_uid != os.getuid()
        or stat.S_IMODE(info.st_mode) != 0o600
    ):
        raise PermissionError
    return info


async def read_command(peer: socket.socket) -> bool:
    """仅接收固定长度的单次请求。"""
    data = b""
    loop = asyncio.get_running_loop()
    while len(data) < len(COMMAND):
        chunk = await loop.sock_recv(peer, len(COMMAND) + 1 - len(data))
        if not chunk or not COMMAND.startswith(data + chunk):
            return False
        data += chunk
    return True


async def respond(peer: socket.socket, services: "AppServices") -> None:
    """并行等待 Reader 和断开信号，所有退出路径均回收子任务。"""
    loop = asyncio.get_running_loop()
    work = asyncio.create_task(diagnose(services), name="pin-diagnose")
    disconnect = asyncio.create_task(loop.sock_recv(peer, 1), name="pin-disconnect")
    try:
        done, _ = await asyncio.wait(
            (work, disconnect),
            timeout=DIAGNOSIS_SECONDS,
            return_when=asyncio.FIRST_COMPLETED,
        )
        if disconnect in done:
            return
        reply = STOPPED
        if work in done:
            try:
                reply = validate_response(json.dumps(work.result()).encode())
            except Exception:  # noqa: BLE001 - 不向诊断端暴露异常详情
                reply = STOPPED
    finally:
        for task in (work, disconnect):
            if not task.done():
                task.cancel()
        await asyncio.wait_for(
            asyncio.gather(work, disconnect, return_exceptions=True), CLEANUP_SECONDS
        )
    await asyncio.wait_for(
        loop.sock_sendall(peer, reply.encode() + b"\n"), WRITE_SECONDS
    )


def remove_owned_socket(identity_fd: int) -> None:
    """仅在目录与路径身份仍可信时移除当前监听文件。"""
    try:
        check_directory()
        if os.path.samestat(os.fstat(identity_fd), socket_info()):
            SOCKET.unlink()
    except OSError:
        pass


async def serve_once(
    listener: socket.socket, services: "AppServices", identity_fd: int
) -> None:
    """串行校验握手，接受首个有效指令后关闭监听，不再排队。"""
    loop = asyncio.get_running_loop()
    while True:
        peer, _ = await loop.sock_accept(listener)
        with peer:
            peer.setblocking(False)
            try:
                if not await asyncio.wait_for(read_command(peer), HANDSHAKE_SECONDS):
                    continue
            except (OSError, asyncio.TimeoutError):
                continue
            listener.close()
            remove_owned_socket(identity_fd)
            try:
                await respond(peer, services)
            except (OSError, asyncio.TimeoutError):
                pass
            return


@asynccontextmanager
async def local_bridge(services: "AppServices") -> AsyncIterator[None]:
    """仅在 Linux 显式启用，绑定失败时保留原文件和正常 API。"""
    if os.getenv("ZHI_PIN_DIAGNOSTIC") != "1" or sys.platform != "linux":
        yield
        return
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as listener:
        identity_fd = None
        service = None
        try:
            try:
                SOCKET.parent.mkdir(mode=0o700, exist_ok=True)
                check_directory()
                # 原生 bind 不会像部分 asyncio 版本一样移除现存套接字。
                listener.bind(str(SOCKET))
                # 保留 inode 引用，避免原路径被移除后编号复用。
                identity_fd = os.open(SOCKET, os.O_PATH | os.O_NOFOLLOW)
                identity = os.fstat(identity_fd)
                if (
                    not stat.S_ISSOCK(identity.st_mode)
                    or identity.st_uid != os.getuid()
                ):
                    raise PermissionError
                os.chmod(f"/proc/self/fd/{identity_fd}", 0o600)
                if not os.path.samestat(identity, socket_info()):
                    raise PermissionError
                listener.setblocking(False)
                listener.listen(32)
                service = asyncio.create_task(
                    serve_once(listener, services, identity_fd), name="pin-listener"
                )
            except OSError:
                listener.close()
            yield
        finally:
            try:
                if service is not None:
                    service.cancel()
                    try:
                        await asyncio.wait_for(
                            asyncio.gather(service, return_exceptions=True),
                            2 * CLEANUP_SECONDS,
                        )
                    except asyncio.TimeoutError:
                        listener.close()
            finally:
                if identity_fd is not None:
                    remove_owned_socket(identity_fd)
                    os.close(identity_fd)


async def exchange() -> str:
    """限定读取总字节数，等待 EOF，拒绝多余响应；同步关闭非阻塞套接字。"""
    check_directory()
    socket_info()
    loop = asyncio.get_running_loop()
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as peer:
        peer.setblocking(False)
        await loop.sock_connect(peer, str(SOCKET))
        await loop.sock_sendall(peer, COMMAND)
        data = bytearray()
        while len(data) <= MAX_BYTES:
            chunk = await loop.sock_recv(peer, MAX_BYTES + 1 - len(data))
            if not chunk:
                return validate_response(bytes(data))
            data.extend(chunk)
        return STOPPED


async def run_live() -> str:
    """连接、写入、读取和关闭共享一个期限，失败后不重试。"""
    try:
        return await asyncio.wait_for(exchange(), CLIENT_SECONDS)
    except (OSError, asyncio.TimeoutError):
        return STOPPED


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
