"""只使用临时目录、合成响应和模拟 Reader。"""

import asyncio
import json
import socket
import sys
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest

from archive.core.reader import ReaderRequestCancelledError, ReaderWorker
from tools import diagnose_pin as pin
from tools.pin_protocol import MAX_BYTES, STOPPED, validate_response


@pytest.fixture
def ipc(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """为每项测试隔离 Linux 容器入口。"""
    if sys.platform != "linux":
        pytest.skip("Linux IPC")
    path = tmp_path / "private" / "once.sock"
    monkeypatch.setattr(pin, "SOCKET", path)
    monkeypatch.setenv("ZHI_PIN_DIAGNOSTIC", "1")
    return path


def sample() -> dict[str, Any]:
    """构造符合协议的单条报告。"""
    row = pin.measure({"content": "x"}, 1)
    row["excerpt_length"] = 1
    return {"status": "pending", "samples": [row]}


@pytest.mark.parametrize(
    ("field", "bad"),
    [
        ("title", "PRIVATE_SYNTHETIC"),
        ("sample", True),
        ("sample", 2),
        ("content_type", "PRIVATE_SYNTHETIC"),
        ("html_size", False),
        ("clean_length", -1),
        ("excerpt_length", 801),
        ("content_size", 2**40),
        ("block_images", 1.5),
        ("content_visible", float("nan")),
        ("platform_truncated", 1),
        ("local_clip", "true"),
        ("text_review", "complete"),
        ("media_review", {"raw": "PRIVATE_SYNTHETIC"}),
        ("selected", ["content"]),
        ("html_present", 0),
        ("unknown_media", None),
    ],
)
def test_reject_field(field: str, bad: Any) -> None:
    """拒绝额外字段、非法值和隐式类型转换。"""
    report = sample()
    report["samples"][0][field] = bad
    assert validate_response(json.dumps(report).encode()) == STOPPED


def test_protocol() -> None:
    """只接受准确的结构和连续编号，禁止重复键和附加数据。"""
    report = sample()
    data = json.dumps(report).encode()
    assert json.loads(validate_response(data)) == report
    row = report["samples"][0]
    for raw in (
        data + data,
        b'{"status":"private","status":"cache_unknown"}',
        b'{"status":"cache_unknown","raw":"PRIVATE_SYNTHETIC"}',
        b"{}",
        b"\xff",
        b"[" * 1500,
        data + b" " * MAX_BYTES,
    ):
        assert validate_response(raw) == STOPPED
    for rows in ([], [row, row], [dict(row, sample=i) for i in range(1, 5)]):
        assert (
            validate_response(
                json.dumps({"status": "pending", "samples": rows}).encode()
            )
            == STOPPED
        )
    row.pop("html_present")
    assert validate_response(json.dumps(report).encode()) == STOPPED


@pytest.mark.parametrize(
    "block",
    [
        {},
        None,
        {"type": "image"},
        {"type": "text", "content": 42},
        {"type": "text"},
        {"type": "unknown"},
    ],
)
def test_partial_blocks(block: Any) -> None:
    """类型标记可计数，但不能证明媒体可用或者正文完整。"""
    image = {"type": "image", "url": "synthetic"}
    row = pin.measure({"content": [image, image, block]}, 1)
    incomplete = block == {"type": "image"}
    assert row["block_images"] == (3 if incomplete else 2)
    assert row["html_images"] == "unknown"
    assert row["unknown_media"] is True
    if not incomplete:
        assert row["content_visible"] == "unknown"
    assert row["text_review"] == row["media_review"] == "pending"


@pytest.mark.asyncio
@pytest.mark.parametrize("phase", ["sock_connect", "sock_sendall", "sock_recv"])
async def test_client_deadline(
    ipc: Path, monkeypatch: pytest.MonkeyPatch, phase: str
) -> None:
    """模拟三个阶段单独阻塞，确认只尝试一次且关闭文件描述符。"""
    loop = asyncio.get_running_loop()

    async def block(*args: Any) -> None:
        """阻塞直到超时取消。"""
        await asyncio.Event().wait()

    stalled = AsyncMock(side_effect=block)
    monkeypatch.setattr(pin, "CLIENT_SECONDS", 0.05)
    async with pin.local_bridge(MagicMock()):
        for method in ("sock_connect", "sock_sendall", "sock_recv"):
            monkeypatch.setattr(
                loop, method, stalled if method == phase else AsyncMock()
            )
            if method == phase:
                break
        assert await asyncio.wait_for(pin.run_live(), 1) == STOPPED
        stalled.assert_awaited_once()
        assert stalled.call_args.args[0].fileno() == -1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "raw", [b'{"status":"PRIVATE_SYNTHETIC"}', b" " * (MAX_BYTES + 1)]
)
async def test_untrusted_endpoint(
    ipc: Path, raw: bytes, capsys: pytest.CaptureFixture[str]
) -> None:
    """模拟返回敏感值或超大数据的端点，检查 stdout 和 stderr。"""
    ipc.parent.mkdir(mode=0o700)
    loop = asyncio.get_running_loop()
    with socket.socket(socket.AF_UNIX) as server:
        server.bind(str(ipc))
        ipc.chmod(0o600)
        server.listen()
        server.setblocking(False)
        client = asyncio.create_task(pin.run_live())
        peer, _ = await asyncio.wait_for(loop.sock_accept(server), 1)
        with peer:
            peer.setblocking(False)
            assert await loop.sock_recv(peer, 64) == pin.COMMAND
            await loop.sock_sendall(peer, raw)
            if len(raw) <= MAX_BYTES:
                peer.shutdown(socket.SHUT_WR)
            assert await asyncio.wait_for(client, 1) == STOPPED
    assert capsys.readouterr() == ("", "")


@pytest.mark.asyncio
async def test_concurrent(ipc: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """并发二十次也只允许一次诊断，完成后无法再连接。"""
    diagnose = AsyncMock(return_value=sample())
    monkeypatch.setattr(pin, "diagnose", diagnose)
    async with pin.local_bridge(MagicMock()):
        assert ipc.stat().st_mode & 0o777 == 0o600
        replies = await asyncio.wait_for(
            asyncio.gather(*(pin.run_live() for _ in range(20))), 2
        )
        assert replies.count(STOPPED) == 19
        assert not ipc.exists()
        assert await pin.run_live() == STOPPED
        diagnose.assert_awaited_once()
    assert not ipc.exists()


@pytest.mark.asyncio
@pytest.mark.parametrize("reason", ["timeout", "disconnect", "shutdown", "cancel"])
async def test_reader_cancel(
    ipc: Path, monkeypatch: pytest.MonkeyPatch, reason: str
) -> None:
    """从真实 Reader 队列派发阻塞的合成请求，验证取消传播至上下文。"""
    services = MagicMock()
    services.store.get_settings = AsyncMock(return_value={"people": "synthetic"})
    services.ensure_reader_started = AsyncMock()
    services.mcp_config.get_config = AsyncMock(
        return_value={"enabled": True, "reader_timeout_seconds": 5}
    )
    worker = services.reader = ReaderWorker()
    worker._ready.set()
    worker.auth_state.status = AsyncMock(
        return_value={"configured": True, "valid": True}
    )
    worker._ensure_browser = AsyncMock()
    context = MagicMock()
    context.close = AsyncMock()
    worker._new_reader_context = AsyncMock(return_value=context)
    started = asyncio.Event()
    ready = asyncio.Event()
    stop = asyncio.Event()

    async def blocked(*args: Any, **kwargs: Any) -> None:
        """模拟等待响应中的列表请求。"""
        started.set()
        await asyncio.Event().wait()

    context.request.get = AsyncMock(side_effect=blocked)

    async def bridge() -> None:
        """独立运行生命周期以测试外部取消。"""
        async with pin.local_bridge(services):
            ready.set()
            await stop.wait()

    if reason == "timeout":
        monkeypatch.setattr(pin, "DIAGNOSIS_SECONDS", 0.15)
    server = asyncio.create_task(bridge())
    await asyncio.wait_for(ready.wait(), 1)
    client = asyncio.create_task(pin.run_live())
    job = await asyncio.wait_for(worker.queue.get(), 1)
    execution = asyncio.create_task(worker._execute_job(job, headless=True))
    await asyncio.wait_for(started.wait(), 1)
    if reason == "disconnect":
        client.cancel()
    elif reason == "shutdown":
        stop.set()
    elif reason == "cancel":
        server.cancel()
    with pytest.raises(ReaderRequestCancelledError):
        await asyncio.wait_for(execution, 1)
    assert job.cancel_event.is_set() and job.future.cancelled()
    context.request.get.assert_awaited_once()
    context.close.assert_awaited_once()
    stop.set()
    results = await asyncio.wait_for(
        asyncio.gather(server, client, return_exceptions=True), 1
    )
    assert (
        isinstance(results[0], asyncio.CancelledError)
        if reason == "cancel"
        else results[0] is None
    )
    assert (
        isinstance(results[1], asyncio.CancelledError)
        if reason == "disconnect"
        else results[1] == STOPPED
    )
    assert not ipc.exists()
    assert not any(t.get_name().startswith("pin-") for t in asyncio.all_tasks())


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "kind",
    ["file", "symlink", "directory_link", "wide", "stale", "replace", "replace_socket"],
)
async def test_path(ipc: Path, kind: str) -> None:
    """未获所有权的路径和被替换的文件必须保留。"""
    target = ipc.parent.parent / "target"
    target.mkdir(mode=0o700)
    if kind == "directory_link":
        ipc.parent.symlink_to(target)
    else:
        ipc.parent.mkdir(mode=0o700)
    if kind == "wide":
        ipc.parent.chmod(0o755)
    if kind == "file":
        ipc.write_text("keep")
    if kind == "symlink":
        ipc.symlink_to(target)
    with socket.socket(socket.AF_UNIX) as other:
        if kind == "stale":
            other.bind(str(ipc))
            other.close()
        async with pin.local_bridge(MagicMock()):
            if kind.startswith("replace"):
                ipc.unlink()
                if kind == "replace":
                    ipc.write_text("keep")
                else:
                    other.bind(str(ipc))
                    ipc.chmod(0o600)
            if kind in ("wide", "directory_link"):
                assert not ipc.exists()
                return
            identity = ipc.lstat()
        assert ipc.lstat().st_ino == identity.st_ino


@pytest.mark.asyncio
async def test_write_deadline(ipc: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """模拟响应写入阻塞，确保服务端主动关闭。"""
    loop = asyncio.get_running_loop()
    send = loop.sock_sendall
    cancelled = asyncio.Event()

    async def write(peer: socket.socket, data: bytes) -> None:
        """正常发指令，仅阻塞服务端写回。"""
        if data == pin.COMMAND:
            await send(peer, data)
            return
        try:
            await asyncio.Event().wait()
        finally:
            cancelled.set()

    monkeypatch.setattr(loop, "sock_sendall", write)
    monkeypatch.setattr(pin, "WRITE_SECONDS", 0.05)
    monkeypatch.setattr(pin, "diagnose", AsyncMock(return_value=sample()))
    async with pin.local_bridge(MagicMock()):
        assert await asyncio.wait_for(pin.run_live(), 1) == STOPPED
        assert cancelled.is_set()


@pytest.mark.asyncio
async def test_default_off(ipc: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """默认关闭时不创建入口或启动 Reader，保持 API 路由和 MCP 工具集合。"""
    from archive.api.app import app
    from archive.mcp_server import create_mcp_server

    monkeypatch.delenv("ZHI_PIN_DIAGNOSTIC")
    services = MagicMock()
    routes = list(app.routes)
    names = {tool.name for tool in await create_mcp_server().list_tools()}
    async with pin.local_bridge(services):
        assert not ipc.parent.exists()
        assert not services.mock_calls
        assert routes == app.routes
        assert len(names) == 15
        assert names == {tool.name for tool in await create_mcp_server().list_tools()}
        assert all("diagnos" not in name for name in names)
