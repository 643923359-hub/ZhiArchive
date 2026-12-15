"""容器内 Pin 诊断的独立输出白名单。"""

import json
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field

MAX_BYTES = 4096
STOPPED = '{"status":"stopped_unknown"}'
Count = Annotated[int, Field(ge=0, le=2**31 - 1)]
Unknown = Literal["unknown"]
Review = Literal["pending", "unknown"]


class StrictMessage(BaseModel):
    """拒绝额外字段及隐式类型转换，包括布尔值转整数。"""

    model_config = ConfigDict(strict=True, extra="forbid", hide_input_in_errors=True)


class Sample(StrictMessage):
    """只允许计数、布尔值和预定义枚举。"""

    sample: int = Field(ge=1, le=3)
    content_present: bool
    content_type: Literal[
        "string", "array", "object", "number", "boolean", "null", "unknown"
    ]
    content_size: Count | Unknown
    content_visible: Count | Unknown
    html_present: bool
    html_size: Count | Unknown
    html_visible: Count | Unknown
    selected: Literal["content", "content_html", "unknown"]
    clean_length: Count | Unknown
    excerpt_length: int = Field(ge=0, le=800)
    local_clip: bool | Unknown
    platform_truncated: bool | Unknown
    html_images: Count | Unknown
    block_images: Count | Unknown
    unknown_media: bool | Unknown
    text_review: Review
    media_review: Review


class Report(StrictMessage):
    """限定有样本的返回格式。"""

    status: Literal["pending"]
    samples: list[Sample] = Field(min_length=1, max_length=3)


def unique_fields(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    """禁止重复键覆盖。"""
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError
    return fields


def validate_response(data: bytes) -> str:
    """从通过校验的模型重新生成输出，任何异常都不回显输入。"""
    try:
        if len(data) > MAX_BYTES:
            return STOPPED
        value = json.loads(data.decode("utf-8"), object_pairs_hook=unique_fields)
        if value == {"status": "cache_unknown"}:
            return '{"status":"cache_unknown"}'
        if value == {"status": "unknown", "samples": []}:
            return '{"status":"unknown","samples":[]}'
        report = Report.model_validate(value)
        for number, row in enumerate(report.samples, 1):
            if row.sample != number:
                return STOPPED
        return report.model_dump_json()
    except (ValueError, RecursionError):
        return STOPPED
