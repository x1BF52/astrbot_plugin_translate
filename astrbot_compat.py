"""Thin compatibility layer isolating AstrBot internal APIs and plugin instance registry."""

from __future__ import annotations

import logging
import re
import tempfile
import weakref
from pathlib import Path
from typing import Any

_logger = logging.getLogger(__name__)


class PluginRegistry:
    """Instance-safe weakref registry replacing module-level mutable plugin singletons."""

    def __init__(self) -> None:
        self._entries: dict[str, list[weakref.ref[Any]]] = {}

    def register(self, key: str, plugin: Any) -> None:
        bucket = [r for r in self._entries.get(key, []) if r() is not None and r() is not plugin]
        bucket.insert(0, weakref.ref(plugin))
        self._entries[key] = bucket

    def unregister(self, key: str, plugin: Any) -> None:
        bucket = [r for r in self._entries.get(key, []) if r() is not None and r() is not plugin]
        if bucket:
            self._entries[key] = bucket
        else:
            self._entries.pop(key, None)

    def get_active(self, key: str) -> Any | None:
        bucket = self._entries.get(key, [])
        alive = [r for r in bucket if r() is not None]
        if len(alive) != len(bucket):
            if alive:
                self._entries[key] = alive
            else:
                self._entries.pop(key, None)
        return alive[0]() if alive else None

    def active_count(self, key: str) -> int:
        bucket = [r for r in self._entries.get(key, []) if r() is not None]
        if bucket:
            self._entries[key] = bucket
        else:
            self._entries.pop(key, None)
        return len(bucket)


PLUGIN_REGISTRY = PluginRegistry()


def custom_filter_decorator(filter_mod: Any, filter_cls: type) -> Any:
    """Wrap AstrBot's filter.custom_filter across versions."""
    deco = getattr(filter_mod, "custom_filter", None)
    if callable(deco):
        return deco(filter_cls)
    return lambda fn: fn


def sync_command_filters(
    module_path: str,
    normal_bare_cmds: list[str],
    ai_bare_cmds: list[str],
) -> bool:
    """Synchronize configured custom command words onto AstrBot CommandFilter descriptors."""
    try:
        from astrbot.core.star.filter.command import CommandFilter
        from astrbot.core.star.star_handler import star_handlers_registry
    except Exception as exc:
        _logger.debug("跳过 CommandFilter 同步（当前环境无内部注册表）: %s", exc)
        return False

    target_map = {
        "translate_command": normal_bare_cmds,
        "translate_ai_command": ai_bare_cmds,
    }
    synced = False
    for handler in star_handlers_registry:
        if getattr(handler, "handler_module_path", None) != module_path:
            continue
        h_name = getattr(handler, "handler_name", "")
        if h_name not in target_map:
            continue
        cmds = target_map[h_name]
        for f in getattr(handler, "event_filters", []) or []:
            if isinstance(f, CommandFilter):
                if not cmds:
                    handler.enabled = False
                else:
                    handler.enabled = True
                    f.command_name = cmds[0]
                    f.alias = set(cmds[1:])
                    if hasattr(f, "_cmpl_cmd_names"):
                        f._cmpl_cmd_names = None
                synced = True
    return synced


def matches_registered_command(
    module_path: str,
    event: Any,
    cfg: Any = None,
    wake_prefixes: list[str] | None = None,
) -> bool:
    """Return True if our CommandFilter handlers already match this event (case & prefix safe)."""
    if not getattr(event, "is_at_or_wake_command", False):
        return False
    try:
        from astrbot.core.star.filter.command import CommandFilter
        from astrbot.core.star.star_handler import star_handlers_registry
    except Exception:
        return False

    msg_str = re.sub(r"\s+", " ", (event.get_message_str() or "").strip())
    if not msg_str:
        return False

    # Normalize candidate strings with and without leading wake_prefix (case-insensitive)
    candidates = {msg_str.lower()}
    for prefix in sorted({p for p in (wake_prefixes or ["/"]) if p}, key=len, reverse=True):
        if msg_str.startswith(prefix):
            tail = msg_str[len(prefix) :].lstrip()
            if tail:
                candidates.add(tail.lower())
            break

    for handler in star_handlers_registry:
        if getattr(handler, "handler_module_path", None) != module_path:
            continue
        if not getattr(handler, "enabled", True):
            continue
        if getattr(handler, "handler_name", "") not in {
            "translate_command",
            "translate_ai_command",
        }:
            continue
        for f in getattr(handler, "event_filters", []) or []:
            if isinstance(f, CommandFilter):
                try:
                    check_ok = getattr(f, "custom_filter_ok", None)
                    if callable(check_ok) and not check_ok(event, cfg):
                        continue
                    get_names = getattr(f, "get_complete_command_names", None)
                    if callable(get_names):
                        full_cmds = get_names()
                    else:
                        cmd_name = getattr(f, "command_name", "")
                        aliases = getattr(f, "alias", set()) or set()
                        full_cmds = [cmd_name, *aliases] if cmd_name else list(aliases)
                except Exception as exc:
                    _logger.debug("CommandFilter 去重检查异常: %s", exc)
                    continue
                for full_cmd in full_cmds:
                    cmd_low = str(full_cmd).strip().lower()
                    if not cmd_low:
                        continue
                    for cand in candidates:
                        if cand == cmd_low or cand.startswith(f"{cmd_low} "):
                            return True
    return False


async def extract_quoted_text_via_astrbot(event: Any, reply_seg: Any) -> str:
    """Best-effort quoted text extraction via AstrBot's internal parser."""
    try:
        from astrbot.core.utils.quoted_message_parser import extract_quoted_message_text

        extracted = await extract_quoted_message_text(event, reply_seg)
        if isinstance(extracted, str) and extracted.strip():
            return extracted.strip()
    except Exception as exc:
        _logger.debug("AstrBot quoted_message_parser 文本提取回退: %s", exc)
    return ""


async def extract_quoted_images_via_astrbot(event: Any, reply_seg: Any) -> list[str]:
    """Best-effort quoted image extraction via AstrBot's internal parser."""
    try:
        from astrbot.core.utils.quoted_message_parser import extract_quoted_message_images

        extracted = await extract_quoted_message_images(event, reply_seg)
        if isinstance(extracted, list):
            return [str(u).strip() for u in extracted if isinstance(u, str) and u.strip()]
    except Exception as exc:
        _logger.debug("AstrBot quoted_message_parser 图片提取回退: %s", exc)
    return []


def get_astrbot_temp_dir() -> Path:
    """Return AstrBot's temp directory when available, otherwise OS tempdir."""
    try:
        from astrbot.core.utils.astrbot_path import get_astrbot_temp_path

        base_dir = Path(get_astrbot_temp_path())
    except Exception:
        base_dir = Path(tempfile.gettempdir()) / "astrbot_plugin_translate"
    base_dir.mkdir(parents=True, exist_ok=True)
    return base_dir
