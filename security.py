"""Security boundaries, secret redaction, template rendering, and media validation."""

from __future__ import annotations

import base64
import ipaddress
import json
import re
import socket
import urllib.parse
from collections.abc import Callable
from pathlib import Path
from typing import Any

from .models import TranslationError

_TEMPLATE_VAR_PATTERN = re.compile(r"\{\{([A-Za-z0-9_]+)\}\}")

_MAX_LOCAL_IMAGE_BYTES = 20 * 1024 * 1024
_MAX_BASE64_IMAGE_CHARS = ((_MAX_LOCAL_IMAGE_BYTES + 2) // 3) * 4

_FORBIDDEN_LOCAL_DIRS = (
    Path("/etc"),
    Path("/proc"),
    Path("/sys"),
    Path("/dev"),
    Path("/boot"),
    Path("/sbin"),
    Path("/usr/sbin"),
    Path("/var/run"),
    Path("/run"),
)
_FORBIDDEN_FILE_NAMES = {
    ".env",
    "passwd",
    "shadow",
    "id_rsa",
    "id_ed25519",
    "id_ecdsa",
    "authorized_keys",
}
_FORBIDDEN_FILE_SUFFIXES = {
    ".pem",
    ".key",
    ".p12",
    ".pfx",
    ".jks",
    ".env",
    ".sqlite",
    ".db",
}

_HEADER_SECRET_LINE_PATTERN = re.compile(
    r"""(["']?(?:[^"'\s]*(?:auth|token|key|secret|cookie)[^"'\s]*)["']?\s*:\s*["'])([^"']+)(["'])""",
    flags=re.IGNORECASE,
)
_BEARER_TOKEN_PATTERN = re.compile(r"(?i)\b(Bearer\s+)([^\s'\",;]+)")
_URL_USERINFO_PATTERN = re.compile(r"(?i)(https?://)([^/\s@]+)@")
_URL_SECRET_PARAM_PATTERN = re.compile(
    r"(?i)([?&](?:api[_-]?key|apikey|key|token|access[_-]?token|secret|appkey|appsecret|auth|accesskeyid|credential|sig|signature|sign|password|passwd)=)([^&\s'\"<>]+)"
)
_ALLOWED_DATA_IMAGE_MIMES = {
    "image/png",
    "image/jpeg",
    "image/jpg",
    "image/gif",
    "image/webp",
    "image/bmp",
}


def extract_json_path(payload: Any, path: str) -> Any:
    """Extract a value from nested dicts/lists via dot/bracket path like data.0.text."""
    if not path:
        return payload
    tokens = [tok for tok in re.split(r"\.|\[|\]", path) if tok != ""]
    curr = payload
    for tok in tokens:
        if isinstance(curr, list):
            if not tok.isdigit():
                return None
            idx = int(tok)
            if idx < 0 or idx >= len(curr):
                return None
            curr = curr[idx]
        elif isinstance(curr, dict):
            if tok not in curr:
                return None
            curr = curr[tok]
        else:
            return None
    return curr


def redact_secret(message: str, secret: str | None) -> str:
    """Mask any configured API key or its URL-encoded form in error text."""
    if not message or not secret:
        return message
    masked = message.replace(secret, "***")
    encoded = urllib.parse.quote(secret, safe="")
    if encoded and encoded != secret:
        masked = masked.replace(encoded, "***")
    return masked


def redact_config_secrets(message: str, config: dict[str, Any]) -> str:
    """Mask configured credentials, sensitive headers (even if malformed JSON), and URL secrets."""
    if not message:
        return message
    out = message
    for key in ("api_key", "volcengine_secret_key", "aliyun_access_secret"):
        val = str(config.get(key) or "").strip()
        if val:
            out = redact_secret(out, val)
    baidu_app_id = str(config.get("baidu_app_id") or "").strip()
    if len(baidu_app_id) >= 6:
        out = redact_secret(out, baidu_app_id)

    raw_headers = str(config.get("custom_http_headers") or "").strip()
    if raw_headers:
        parsed_ok = False
        try:
            parsed_headers = json.loads(raw_headers)
            if isinstance(parsed_headers, dict):
                parsed_ok = True
                for hk, hv in parsed_headers.items():
                    hk_low = str(hk).lower()
                    if any(w in hk_low for w in ("auth", "token", "key", "secret", "cookie")):
                        hv_str = str(hv or "").strip()
                        if hv_str and "{{api_key}}" not in hv_str:
                            out = redact_secret(out, hv_str)
                            parts = hv_str.split(None, 1)
                            if len(parts) == 2 and len(parts[1]) >= 6:
                                out = redact_secret(out, parts[1])
        except Exception:
            parsed_ok = False
        if not parsed_ok:
            for m in _HEADER_SECRET_LINE_PATTERN.finditer(raw_headers):
                val = m.group(2).strip()
                if val and "{{api_key}}" not in val:
                    out = redact_secret(out, val)
                    parts = val.split(None, 1)
                    if len(parts) == 2 and len(parts[1]) >= 6:
                        out = redact_secret(out, parts[1])

    out = _BEARER_TOKEN_PATTERN.sub(r"\1***", out)
    out = _URL_USERINFO_PATTERN.sub(r"\1***@", out)
    out = _URL_SECRET_PARAM_PATTERN.sub(r"\1***", out)
    return out


def sanitize_error_snippet(raw: str, config: dict[str, Any], max_len: int = 120) -> str:
    """Compact, redact, and truncate an upstream error payload before surfacing it."""
    compact = re.sub(r"\s+", " ", (raw or "")).strip()
    if not compact:
        return ""
    redacted = redact_config_secrets(compact, config)
    if len(redacted) <= max_len:
        return redacted
    return redacted[: max_len - 1].rstrip() + "…"


def _render_template(
    template: str,
    variables: dict[str, str],
    transform: Callable[[str], str],
) -> str:
    """Substitute {{var}} placeholders in a single pass to prevent chained expansion."""
    return _TEMPLATE_VAR_PATTERN.sub(
        lambda m: transform(variables[m.group(1)]) if m.group(1) in variables else m.group(0),
        template,
    )


def render_json_template(template: str, variables: dict[str, str]) -> str:
    """Substitute {{var}} placeholders safely for JSON or text payloads."""
    stripped = template.lstrip()
    is_json_shape = stripped.startswith("{") or stripped.startswith("[")
    return _render_template(
        template,
        variables,
        lambda val: json.dumps(val, ensure_ascii=False)[1:-1] if is_json_shape else val,
    )


def render_url_template(url: str, variables: dict[str, str]) -> str:
    """Substitute {{var}} placeholders safely in URLs using percent encoding."""
    return _render_template(
        url,
        variables,
        lambda val: urllib.parse.quote(val, safe=""),
    )


def _is_local_url(url: str) -> bool:
    host = urllib.parse.urlparse(url).hostname or ""
    return host in {"127.0.0.1", "localhost", "::1"}


def resolve_ai_provider_choice(config: dict[str, Any]) -> str:
    """Resolve user-selected AI provider ID (blank = active default)."""
    ai_cfg = config.get("ai_settings") or {}
    legacy_cfg = config.get("image_translation") or {}
    for raw in (
        ai_cfg.get("ai_provider_id"),
        ai_cfg.get("ai_provider_manual"),
        legacy_cfg.get("image_astrbot_provider_id"),
    ):
        val = str(raw or "").strip()
        if val:
            return val
    return ""


def _sniff_image_mime(header: bytes) -> str | None:
    """Strictly identify image MIME type from magic header bytes; return None if not an image."""
    if header.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if header.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if header.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif"
    if len(header) >= 12 and header[:4] == b"RIFF" and header[8:12] == b"WEBP":
        return "image/webp"
    if header.startswith(b"BM"):
        return "image/bmp"
    return None


def _detect_image_mime_from_bytes(header: bytes) -> str:
    """Sniff image MIME type from magic header bytes with JPEG fallback."""
    return _sniff_image_mime(header) or "image/jpeg"


def _file_uri_to_local_path(uri: str) -> str:
    parsed = urllib.parse.urlparse(uri)
    path = urllib.parse.unquote(parsed.path or "")
    if len(path) >= 3 and path[0] == "/" and path[2] == ":" and path[1].isalpha():
        path = path[1:]
    return path


def _parse_ip_literal(host: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    """Parse standard IPv4/IPv6 as well as legacy BSD/octal/hex/short IPv4 forms (e.g. 127.1, 0177.0.0.1)."""
    try:
        return ipaddress.ip_address(host)
    except ValueError:
        pass
    try:
        packed = socket.inet_aton(host)
        return ipaddress.IPv4Address(packed)
    except OSError:
        return None


def validate_remote_image_url(url: str) -> str:
    """Validate an untrusted remote image URL against SSRF, credential injection, and non-HTTP schemes."""
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme.lower() not in {"http", "https"}:
        raise TranslationError("仅支持 HTTP/HTTPS 图片链接")
    if parsed.username or parsed.password:
        raise TranslationError("不允许包含内嵌认证信息的图片链接")
    host = (parsed.hostname or "").strip().lower().rstrip(".")
    if not host:
        raise TranslationError("图片链接缺少有效主机名")
    if (
        host in {"localhost", "metadata.google.internal", "metadata.azure.internal", "metadata"}
        or host.endswith((".localhost", ".local", ".internal"))
    ):
        raise TranslationError("拒绝访问本地或内网图片地址")
    ip = _parse_ip_literal(host)
    if ip is not None:
        if (
            ip.is_loopback
            or ip.is_private
            or ip.is_link_local
            or ip.is_multicast
            or ip.is_reserved
            or ip.is_unspecified
        ):
            raise TranslationError("拒绝访问私有或保留网段图片地址")
    return url


def validate_local_image_path(local_path: str) -> Path:
    """Validate a local image path against sensitive file exfiltration and size limits."""
    try:
        resolved = Path(local_path).expanduser().resolve()
    except Exception as exc:
        raise TranslationError("本地图片路径无效") from exc

    if not resolved.is_file():
        raise TranslationError(f"无法读取本地图片文件: {local_path[:80]}")

    for forbidden_dir in _FORBIDDEN_LOCAL_DIRS:
        try:
            if resolved == forbidden_dir or forbidden_dir in resolved.parents:
                raise TranslationError("拒绝读取受保护系统目录中的文件")
        except TranslationError:
            raise
        except Exception:
            pass

    if (
        ".ssh" in resolved.parts
        or resolved.name.lower() in _FORBIDDEN_FILE_NAMES
        or resolved.suffix.lower() in _FORBIDDEN_FILE_SUFFIXES
    ):
        raise TranslationError("拒绝读取敏感文件")

    if resolved.stat().st_size > _MAX_LOCAL_IMAGE_BYTES:
        raise TranslationError("本地图片文件过大（超过 20MB 限制）")
    return resolved


def _decode_and_verify_base64_image(
    raw_b64: str,
    *,
    expected_mime: str | None = None,
    label: str = "Base64",
) -> tuple[str, str]:
    """Strictly decode full base64 image payload, enforce 20MB decoded cap, and verify raster magic."""
    b64 = "".join((raw_b64 or "").split())
    if not b64:
        raise TranslationError(f"{label} 图片内容为空")
    if len(b64) > _MAX_BASE64_IMAGE_CHARS:
        raise TranslationError(f"{label} 图片过大（超过 20MB 限制）")
    rem = len(b64) % 4
    if rem == 1:
        raise TranslationError(f"{label} 图片数据格式无效")
    padded = b64 + ("=" * ((4 - rem) % 4))
    try:
        decoded = base64.b64decode(padded, validate=True)
    except Exception as exc:
        raise TranslationError(f"{label} 图片数据格式无效") from exc
    if len(decoded) > _MAX_LOCAL_IMAGE_BYTES:
        raise TranslationError(f"{label} 图片过大（超过 20MB 限制）")
    actual_mime = _sniff_image_mime(decoded[:32])
    if actual_mime is None:
        raise TranslationError(f"{label} 内容不是受支持的图片格式（仅支持 PNG/JPEG/GIF/WEBP/BMP）")
    if expected_mime is not None:
        norm_expected = "image/jpeg" if expected_mime == "image/jpg" else expected_mime
        if actual_mime != norm_expected:
            raise TranslationError(f"{label} 声明的图片类型与实际内容不符")
    return actual_mime, b64


def _validate_data_image_url(val: str) -> str:
    """Validate data:image/*;base64,... URL against disallowed/spoofed MIME types and size."""
    if len(val) > _MAX_BASE64_IMAGE_CHARS + 128:
        raise TranslationError("Data URL 图片过大（超过 20MB 限制）")
    header_part, sep, payload = val.partition(",")
    if not sep:
        raise TranslationError("Data URL 图片格式无效")
    header_body = header_part[len("data:") :]
    parts = [p.strip().lower() for p in header_body.split(";") if p.strip()]
    mime_part = parts[0] if parts else ""
    if mime_part not in _ALLOWED_DATA_IMAGE_MIMES:
        raise TranslationError("仅支持 PNG/JPEG/GIF/WEBP/BMP 类型的 Data URL 图片")
    if "base64" not in parts[1:]:
        raise TranslationError("仅支持 Base64 编码的 Data URL 图片")
    _decode_and_verify_base64_image(payload, expected_mime=mime_part, label="Data URL")
    return val


def _validate_base64_image_ref(val: str) -> tuple[str, str]:
    """Strictly validate full base64:// payload and sniff its raster image MIME type."""
    return _decode_and_verify_base64_image(val[len("base64://") :], label="Base64")


def validate_image_ref_sync(ref: str) -> str:
    """Validate any image reference (HTTP/S, data:, base64://, file://, local path) without rewriting."""
    val = (ref or "").strip()
    if not val:
        raise TranslationError("图片引用为空")
    if val.startswith(("http://", "https://")):
        return validate_remote_image_url(val)
    if val.startswith("data:"):
        return _validate_data_image_url(val)
    if val.startswith("base64://"):
        _validate_base64_image_ref(val)
        return val
    if "://" in val and not val.startswith("file://"):
        raise TranslationError("不支持的图片链接协议")
    local_path = _file_uri_to_local_path(val) if val.startswith("file://") else val
    resolved = validate_local_image_path(local_path)
    with resolved.open("rb") as fh:
        head = fh.read(32)
    if _sniff_image_mime(head) is None:
        raise TranslationError("本地文件不是受支持的图片格式（仅支持 PNG/JPEG/GIF/WEBP/BMP）")
    return val


def _image_ref_to_openai_url_sync(ref: str) -> str:
    """Normalize and validate an image reference into a safe HTTP(S) or data:image/... URL."""
    val = (ref or "").strip()
    if not val:
        raise TranslationError("图片引用为空")
    if val.startswith(("http://", "https://")):
        return validate_remote_image_url(val)
    if val.startswith("data:"):
        return _validate_data_image_url(val)
    if val.startswith("base64://"):
        mime, b64 = _validate_base64_image_ref(val)
        return f"data:{mime};base64,{b64}"
    if "://" in val and not val.startswith("file://"):
        raise TranslationError("不支持的图片链接协议")

    local_path = _file_uri_to_local_path(val) if val.startswith("file://") else val
    resolved = validate_local_image_path(local_path)
    raw = resolved.read_bytes()
    mime = _sniff_image_mime(raw[:32])
    if mime is None:
        raise TranslationError("本地文件不是受支持的图片格式（仅支持 PNG/JPEG/GIF/WEBP/BMP）")
    return f"data:{mime};base64,{base64.b64encode(raw).decode('ascii')}"
