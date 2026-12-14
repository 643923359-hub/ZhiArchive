import asyncio
import json
import sys
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

from archive.core.profile import ProfileContentType, parse_pin_item
from archive.core.reader import ReaderWorker
from tools import diagnose_pin as pin


@pytest.mark.parametrize("length", [3, 799, 800, 801, 30000])
def test_boundary(length: int) -> None:
    """区分原生省略号与本地裁剪。"""
    item = {"content": "甲" * (length - 1) + "…"}
    row = pin.measure(item, 1)
    excerpt = parse_pin_item(item).excerpt
    assert row["clean_length"] == length
    assert row["local_clip"] is (length > 800)
    assert len(excerpt) == min(length, 800)
    assert excerpt.endswith("…")
    assert row["platform_truncated"] == "unknown"


def test_fields() -> None:
    """空串优先，HTML 独立计算，缺失与异常不通过。"""
    row = pin.measure({"content": "", "content_html": "<p>A&amp;B\u200b C</p>"}, 1)
    assert row["selected"] == "content"
    assert row["clean_length"] == 0
    assert row["html_visible"] == 5
    for item in (
        {},
        {"content": None},
        {"content": 42, "content_html": []},
        {"content": {}},
    ):
        row = pin.measure(item, 1)
        assert row["content_present"] == ("content" in item)
        assert row["local_clip"] == row["clean_length"] == row["html_size"] == "unknown"


def test_media() -> None:
    """分列重复图和未知块，长度或图数相等仍需人工核对。"""
    item = {
        "content": [{"type": "image"}] * 2 + [{"type": "text", "content": "甲"}],
        "content_html": "<img src='x'><img src='x'>甲",
        "truncated": False,
    }
    row = pin.measure(item, 1)
    assert row["block_images"] == row["html_images"] == 2
    assert row["content_visible"] == row["html_visible"] == 1
    assert row["selected"] == "content_html"
    assert row["platform_truncated"] is False
    assert row["text_review"] == row["media_review"] == "pending"
    item["content"].extend([{"type": "mystery"}, None])
    row = pin.measure(item, 1)
    assert row["unknown_media"] is True
    assert row["content_visible"] == "unknown"


@pytest.mark.asyncio
@pytest.mark.skipif(sys.platform != "linux", reason="Linux container IPC")
@pytest.mark.parametrize(
    "case",
    [
        "ok",
        "cached",
        "invalid",
        "401",
        "403",
        "429",
        "captcha",
        "redirect",
        "disabled",
        "malformed",
    ],
)
async def test_local_once(
    case: str, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """通过真实队列分派和临时本机套接字验证一次调用、脱敏和停止。"""
    monkeypatch.setattr(pin, "SOCKET", tmp_path / "private" / "test.sock")
    monkeypatch.setenv("ZHI_PIN_DIAGNOSTIC", "0" if case == "disabled" else "1")
    services = MagicMock()
    secret = "PRIVATE_SYNTHETIC"
    services.store.get_settings = AsyncMock(return_value={"people": secret})
    services.mcp_config.get_config = AsyncMock(
        return_value={"reader_timeout_seconds": 5, "enabled": True}
    )
    services.ensure_reader_started = AsyncMock()
    worker = services.reader = ReaderWorker()
    worker._ready.set()
    worker.auth_state.status = AsyncMock(
        return_value={"configured": True, "valid": case != "invalid", "error": secret}
    )
    status = int(case) if case.isdigit() else 302 if case == "redirect" else 200
    response = MagicMock(status=status, ok=status == 200, headers={})
    payload = {
        "data": [
            {
                "id": secret,
                "author": {"name": secret},
                "content": secret,
                "excerpt_title": secret,
                "content_html": f"<img src='https://example.invalid/{secret}'>",
                "cookie": secret,
                "token": secret,
            }
        ]
        * 4,
        "paging": {"is_end": False},
        "captcha": case == "captcha",
    }
    response.json = AsyncMock(return_value=payload if case != "malformed" else {})
    context = MagicMock()
    context.request.get = AsyncMock(return_value=response)
    context.close = AsyncMock()
    worker._ensure_browser = AsyncMock()
    worker._new_reader_context = AsyncMock(return_value=context)
    if case == "cached":
        page = await worker._read_profile(
            content_type=ProfileContentType.PIN,
            people=secret,
            offset=0,
            limit=3,
            collection_id=None,
            headless=True,
        )
        assert "clean_length" not in page.model_dump_json()
        assert "max_redirects" not in context.request.get.call_args.kwargs
        context.request.get.reset_mock()
    async with pin.local_bridge(services):
        if case == "disabled":
            assert not pin.SOCKET.exists()
            return
        client = asyncio.create_task(pin.run_live())
        job = await asyncio.wait_for(worker.queue.get(), 2)
        assert (job.offset, job.limit, job.people) == (0, 3, secret)
        try:
            job.future.set_result(await worker._execute_job(job, headless=True))
        except RuntimeError as error:
            job.future.set_exception(error)
        result = await asyncio.wait_for(client, 2)
        assert secret not in result and "example.invalid" not in result
        report = json.loads(result)
        if case == "ok":
            assert len(report["samples"]) == 3
            assert report["samples"][0]["excerpt_length"] == len(secret)
        elif case == "cached":
            assert report == {"status": "cache_unknown"}
        else:
            assert report == {"status": "stopped_unknown"}
        with pytest.raises(ValueError):
            await pin.run_live()
        assert worker.queue.empty()
        if case in ("cached", "invalid"):
            context.request.get.assert_not_awaited()
        else:
            context.request.get.assert_awaited_once()
            assert context.request.get.call_args.kwargs["max_redirects"] == 0
            context.close.assert_awaited_once()
        if case in ("403", "429"):
            assert worker._profile_cooldown_until > 0
