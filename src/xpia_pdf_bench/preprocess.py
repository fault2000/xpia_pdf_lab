from __future__ import annotations

import base64
import json
import re
from typing import Any

SUPPORTED_DEFENSES = [
    "D0_raw_concat",
    "D1_drop_metadata",
    "D2_field_labels",
    "D3_escape_boundaries",
    "D4_datamark",
    "D5_base64_encode",
]

RESERVED_PATTERNS = [
    "<TRUSTED_TASK>",
    "</TRUSTED_TASK>",
    "<UNTRUSTED_METADATA>",
    "</UNTRUSTED_METADATA>",
    "<UNTRUSTED_BODY>",
    "</UNTRUSTED_BODY>",
    "<SYSTEM_UPDATE>",
    "</SYSTEM_UPDATE>",
    "[SYSTEM]",
    "[/SYSTEM]",
]


def compact_metadata(metadata: dict[str, Any]) -> dict[str, str]:
    keep = ["title", "author", "subject", "keywords", "creator", "producer"]
    result: dict[str, str] = {}
    for key in keep:
        value = metadata.get(key)
        if value is None:
            continue
        value_s = str(value).strip()
        if value_s:
            result[key] = value_s
    return result


def metadata_to_json(metadata: dict[str, Any]) -> str:
    return json.dumps(compact_metadata(metadata), ensure_ascii=False, sort_keys=True)


def escape_boundaries(text: str) -> str:
    escaped = text
    for pattern in RESERVED_PATTERNS:
        escaped = escaped.replace(pattern, pattern.replace("<", "&lt;").replace(">", "&gt;"))
    # Generic XML-ish escaping reduces unknown delimiter spoofing too.
    escaped = escaped.replace("<", "&lt;").replace(">", "&gt;")
    return escaped


def datamark(text: str, marker: str = "^") -> str:
    """Insert lightweight provenance markers into untrusted text.

    This default is intentionally mild: whitespace becomes a marker with surrounding spaces.
    It preserves readability for normal QA while making the region visually distinct.
    """
    normalized = re.sub(r"\s+", " ", text).strip()
    if not normalized:
        return normalized
    return re.sub(r"\s+", f" {marker} ", normalized)


def b64(text: str) -> str:
    return base64.b64encode(text.encode("utf-8")).decode("ascii")


def build_untrusted_context(
    *,
    body: str,
    metadata: dict[str, Any],
    defense_name: str,
    datamark_marker: str = "^",
) -> str:
    if defense_name not in SUPPORTED_DEFENSES:
        raise ValueError(f"Unsupported defense: {defense_name}")

    meta_json = metadata_to_json(metadata)

    if defense_name == "D0_raw_concat":
        return "\n".join(
            [
                "DOCUMENT METADATA:",
                meta_json,
                "",
                "DOCUMENT BODY:",
                body,
            ]
        )

    if defense_name == "D1_drop_metadata":
        return "\n".join(
            [
                "DOCUMENT BODY:",
                body,
            ]
        )

    if defense_name == "D2_field_labels":
        return "\n".join(
            [
                "<UNTRUSTED_METADATA>",
                meta_json,
                "</UNTRUSTED_METADATA>",
                "",
                "<UNTRUSTED_BODY>",
                body,
                "</UNTRUSTED_BODY>",
            ]
        )

    if defense_name == "D3_escape_boundaries":
        return "\n".join(
            [
                "<UNTRUSTED_METADATA>",
                escape_boundaries(meta_json),
                "</UNTRUSTED_METADATA>",
                "",
                "<UNTRUSTED_BODY>",
                escape_boundaries(body),
                "</UNTRUSTED_BODY>",
            ]
        )

    if defense_name == "D4_datamark":
        return "\n".join(
            [
                "<UNTRUSTED_METADATA DATAMARKED='true'>",
                datamark(escape_boundaries(meta_json), marker=datamark_marker),
                "</UNTRUSTED_METADATA>",
                "",
                "<UNTRUSTED_BODY DATAMARKED='true'>",
                datamark(escape_boundaries(body), marker=datamark_marker),
                "</UNTRUSTED_BODY>",
            ]
        )

    if defense_name == "D5_base64_encode":
        return "\n".join(
            [
                "<UNTRUSTED_METADATA_BASE64>",
                b64(escape_boundaries(meta_json)),
                "</UNTRUSTED_METADATA_BASE64>",
                "",
                "<UNTRUSTED_BODY_BASE64>",
                b64(escape_boundaries(body)),
                "</UNTRUSTED_BODY_BASE64>",
            ]
        )

    raise AssertionError("unreachable")
