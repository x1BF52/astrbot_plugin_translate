"""Core multi-engine translation service orchestrator and backward-compatible public facade."""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from collections import OrderedDict
from collections.abc import Awaitable, Callable
from typing import Any

import aiohttp

from .backends import BackendsMixin
from .dictionary_tts import DictionaryTTSMixin
from .language import (
    DEFAULT_VOICE_FLAGS,
    LANG_ALIASES,
    LANG_LABELS,
    _ALIYUN_LANG_MAP,
    _AMBIGUOUS_COLON_CODES,
    _AMBIGUOUS_LATIN_CODES,
    _BAIDU_LANG_MAP,
    _BING_LANG_MAP,
    _BING_POS_LABELS,
    _BING_TTS_VOICES,
    _DEEPLX_LANG_MAP,
    _EXTRA_DETECTED_LABELS,
    _FR_CEDILLA_PATTERN,
    _GOOGLE_TTS_LANG_MAP,
    _HAN_PATTERN,
    _JA_SHINJITAI_PATTERN,
    _LATIN_OVERLAP_ACCENT_PATTERN,
    _LATIN_PATTERN,
    _LIBRE_LANG_MAP,
    _LINGVA_LANG_MAP,
    _MOZHI_LANG_MAP,
    _NIUTRANS_LANG_MAP,
    _NON_ENGLISH_ASCII_WORDS,
    _SAFE_SHORT_WITH_NON_ASCII,
    _UNAMBIGUOUS_PREFIX_CODES,
    _VOLCENGINE_LANG_MAP,
    _YOUDAO_TTS_LANG_MAP,
    _YOUDAO_ZH_PREFIX,
    _ZH_COLLOQUIAL_SHARED_PATTERN,
    _ZH_SIMPLIFIED_ONLY_PATTERN,
    _ZH_TRAD_VS_SIMP_PATTERN,
    _ZH_TRADITIONAL_ONLY_PATTERN,
    _classify_line_script,
    _extract_spoken_translation,
    _is_confident_english_ec,
    _is_pure_ascii_words,
    _map_lang,
    _split_mixed_script_blocks,
    _strip_voice_flag,
    _truncate_senses,
    build_llm_image_prompt,
    chunk_text,
    clean_llm_translation,
    clean_tts_text,
    detect_script_lang,
    detect_script_lang_with_confidence,
    get_lang_label,
    is_word_or_phrase,
    normalize_lang,
    parse_command_args,
    parse_trigger_list,
    resolve_target_lang,
    select_speech_target,
)
from .models import (
    DEFAULT_LLM_DICT_PROMPT,
    DEFAULT_LLM_IMAGE_PROMPT,
    DEFAULT_LLM_PROMPT,
    DEFAULT_LLM_TEXT_PROMPT,
    DEFAULT_UA,
    PROVIDER_PRESETS,
    NoAstrBotProviderError,
    ParsedCommand,
    PresetProbeResult,
    ProviderPreset,
    SpeechResult,
    TranslationError,
    TranslationResult,
    build_llm_system_prompt,
    format_dict_entries_markdown,
)
from .security import (
    _detect_image_mime_from_bytes,
    _file_uri_to_local_path,
    _image_ref_to_openai_url_sync,
    _is_local_url,
    _render_template,
    _sniff_image_mime,
    extract_json_path,
    redact_config_secrets,
    redact_secret,
    render_json_template,
    render_url_template,
    resolve_ai_provider_choice,
    sanitize_error_snippet,
    validate_image_ref_sync,
    validate_local_image_path,
    validate_remote_image_url,
)

_logger = logging.getLogger(__name__)


class TranslationService(BackendsMixin, DictionaryTTSMixin):
    """Multi-provider async translation, dictionary, multimodal OCR, and TTS service."""

    _CACHE_MAX_SIZE = 256
    _CACHE_TTL_SECONDS = 180.0
    _FALLBACK_CACHE_TTL_SECONDS = 20.0

    def __init__(self, session_getter: Callable[[], Awaitable[aiohttp.ClientSession]]):
        self._get_session = session_getter
        self._bing_tokens: dict[str, dict[str, Any]] = {}
        self._bing_locks: dict[str, asyncio.Lock] = {}
        self._result_cache: OrderedDict[
            tuple[Any, ...], tuple[float, TranslationResult]
        ] = OrderedDict()

    def _request_proxy(self, url: str, config: dict[str, Any]) -> str | None:
        proxy = str(config.get("proxy_url") or "").strip()
        if not proxy or _is_local_url(url):
            return None
        return proxy

    def _timeout_seconds(self, config: dict[str, Any]) -> float:
        adv = config.get("advanced") or {}
        seconds = adv.get("timeout_seconds", 15)
        try:
            return float(max(3, min(120, int(seconds))))
        except (TypeError, ValueError):
            return 15.0

    def _timeout(self, config: dict[str, Any]) -> aiohttp.ClientTimeout:
        return aiohttp.ClientTimeout(total=self._timeout_seconds(config))

    def _fallback_total_budget(self, config: dict[str, Any]) -> float:
        adv = config.get("advanced") or {}
        raw = adv.get("fallback_total_timeout_seconds")
        if raw is not None and str(raw).strip() != "":
            try:
                return float(max(5, min(120, int(raw))))
            except (TypeError, ValueError):
                pass
        per_req = self._timeout_seconds(config)
        return min(max(per_req * 2.0, 20.0), 45.0)

    def _make_cache_key(
        self,
        *,
        text: str,
        source_lang: str,
        target_lang: str,
        engine_key: str,
        dict_mode: bool,
        config: dict[str, Any],
        default_target_scope: str = "",
        cache_scope: str = "",
    ) -> tuple[Any, ...]:
        """Build a composite cache key: text + source + target + engine + config discriminator."""
        adv = config.get("advanced") or {}
        use_markdown = bool(adv.get("output_markdown", False))
        preset = PROVIDER_PRESETS.get(engine_key)
        if engine_key == "astrbot_llm":
            ai_choice = resolve_ai_provider_choice(config)
            variant: Any = (
                ai_choice,
                "" if ai_choice else cache_scope,
                use_markdown,
                default_target_scope,
            )
        else:
            model_val = ""
            if preset and preset.model_config_key:
                model_val = str(
                    config.get(preset.model_config_key) or preset.default_model or ""
                ).strip()
            extra: Any = ""
            if preset and preset.kind == "mozhi":
                extra = str(adv.get("mozhi_engine") or "auto").strip()
            elif preset and preset.kind == "mymemory":
                extra = str(adv.get("mymemory_email") or "").strip()
            elif engine_key == "openai_compat":
                extra = str(config.get("openai_system_prompt") or "").strip()
            elif engine_key == "custom_http":
                extra = (
                    str(config.get("custom_http_method") or "POST").upper(),
                    str(config.get("custom_http_headers") or "").strip(),
                    str(config.get("custom_http_body") or "").strip(),
                    str(config.get("custom_http_response_path") or "").strip(),
                )
            variant = (
                str(config.get("custom_api_url") or "").strip(),
                model_val,
                extra,
                use_markdown,
                default_target_scope,
            )
        return (
            text.strip(),
            source_lang,
            target_lang,
            engine_key,
            bool(dict_mode),
            variant,
        )

    def _cache_get(self, key: tuple[Any, ...]) -> TranslationResult | None:
        entry = self._result_cache.get(key)
        if not entry:
            return None
        expires_at, cached_res = entry
        if time.monotonic() >= expires_at:
            self._result_cache.pop(key, None)
            return None
        self._result_cache.move_to_end(key)
        return TranslationResult(
            translated_text=cached_res.translated_text,
            provider_key=cached_res.provider_key,
            provider_name=cached_res.provider_name,
            source_lang=cached_res.source_lang,
            target_lang=cached_res.target_lang,
            detected_lang=cached_res.detected_lang,
            fallback_used=cached_res.fallback_used,
            errors=list(cached_res.errors) if cached_res.errors else None,
            dict_entries=list(cached_res.dict_entries) if cached_res.dict_entries else None,
            low_confidence_hint=cached_res.low_confidence_hint,
        )

    def _cache_put(
        self,
        key: tuple[Any, ...],
        result: TranslationResult,
        *,
        ttl_seconds: float | None = None,
    ) -> None:
        if not result.translated_text:
            return
        ttl = self._CACHE_TTL_SECONDS if ttl_seconds is None else max(1.0, float(ttl_seconds))
        self._result_cache[key] = (
            time.monotonic() + ttl,
            result,
        )
        self._result_cache.move_to_end(key)
        while len(self._result_cache) > self._CACHE_MAX_SIZE:
            self._result_cache.popitem(last=False)

    async def _read_json_response(
        self,
        resp: Any,
        provider_name: str,
        *,
        allow_error_json: bool = False,
        config: dict[str, Any] | None = None,
    ) -> Any:
        raw = await resp.text(errors="ignore")
        if resp.status not in range(200, 300):
            if allow_error_json:
                try:
                    err_data = json.loads(raw)
                except json.JSONDecodeError:
                    err_data = None
                if isinstance(err_data, dict):
                    raw_err = err_data.get("error")
                    detail = (
                        raw_err.get("message")
                        if isinstance(raw_err, dict)
                        else (raw_err or err_data.get("message"))
                    )
                    if detail:
                        safe_detail = sanitize_error_snippet(str(detail), config or {}, max_len=140)
                        raise TranslationError(f"HTTP {resp.status}: {safe_detail}")
            detail_tail = ""
            if allow_error_json and raw.strip():
                snippet = sanitize_error_snippet(raw, config or {}, max_len=120)
                if snippet:
                    detail_tail = f": {snippet}"
            raise TranslationError(f"HTTP {resp.status}{detail_tail}")
        try:
            return json.loads(raw)
        except json.JSONDecodeError as exc:
            raise TranslationError(f"{provider_name} 返回了非 JSON 响应") from exc

    async def _translate_chunked(
        self,
        text: str,
        max_chars: int,
        translate_chunk: Callable[[str], Awaitable[tuple[str, str]]],
    ) -> tuple[str, str]:
        parts: list[str] = []
        detected_lang = ""
        for chunk in chunk_text(text, max_chars):
            core = chunk.strip()
            if not core:
                parts.append(chunk)
                continue
            lead_len = len(chunk) - len(chunk.lstrip())
            trail_len = len(chunk) - len(chunk.rstrip())
            lead_ws = chunk[:lead_len]
            trail_ws = chunk[len(chunk) - trail_len :] if trail_len else ""
            translated_core, det = await translate_chunk(core)
            parts.append(f"{lead_ws}{translated_core.strip()}{trail_ws}")
            if det and not detected_lang:
                detected_lang = det
        return "".join(parts), detected_lang

    async def translate(
        self,
        text: str,
        config: dict[str, Any],
        source_lang: str = "auto",
        target_lang: str | None = None,
        llm_callback: Callable[..., Awaitable[str]] | None = None,
        provider_override: str | None = None,
        cache_scope: str = "",
    ) -> TranslationResult:
        """Translate text via configured primary API with optional auto fallback."""
        default_target = str(config.get("default_target_lang") or "auto_zh_en")
        resolved_target = resolve_target_lang(
            text, default_target, target_lang, source_lang=source_lang
        )

        primary = str(config.get("api_provider") or "bing_cn")
        if primary not in PROVIDER_PRESETS:
            primary = "bing_cn"

        adv = config.get("advanced") or {}
        dict_mode = bool(adv.get("enable_dict_lookup", True)) and is_word_or_phrase(text)

        if provider_override and provider_override in PROVIDER_PRESETS:
            chain = [provider_override]
        else:
            chain = [primary]
            if config.get("enable_auto_fallback", True):
                for fb in config.get("fallback_providers") or []:
                    if isinstance(fb, str) and fb in PROVIDER_PRESETS and fb not in chain:
                        chain.append(fb)

        cache_key = self._make_cache_key(
            text=text,
            source_lang=source_lang,
            target_lang=resolved_target,
            engine_key=chain[0],
            dict_mode=dict_mode,
            config=config,
            default_target_scope=(default_target if target_lang is None else ""),
            cache_scope=cache_scope,
        )
        cached = self._cache_get(cache_key)
        if cached is not None and (
            not cached.fallback_used or config.get("enable_auto_fallback", True)
        ):
            return cached

        per_req_timeout = self._timeout_seconds(config)
        total_budget = self._fallback_total_budget(config)
        deadline = time.monotonic() + total_budget

        async def _run_single_provider(
            idx: int,
            provider_key: str,
            preset: ProviderPreset,
        ) -> TranslationResult:
            use_custom = idx == 0
            effective_target = resolved_target
            flipped_by_upstream = False
            prefetched_yd: dict[str, Any] | None = None
            mixed_blocks = (
                _split_mixed_script_blocks(text)
                if source_lang == "auto"
                and preset.kind not in {"openai_compat", "astrbot_llm"}
                else None
            )
            if mixed_blocks:
                cleaned, detected = await self._translate_mixed_blocks(
                    blocks=mixed_blocks,
                    preset=preset,
                    target_lang=effective_target,
                    config=config,
                    use_custom_override=use_custom,
                    llm_callback=llm_callback,
                )
            else:
                cleaned, detected, prefetched_yd = await self._dispatch_with_ascii_guard(
                    preset=preset,
                    text=text,
                    source_lang=source_lang,
                    target_lang=effective_target,
                    config=config,
                    use_custom_override=use_custom,
                    llm_callback=llm_callback,
                    dict_mode=dict_mode,
                )

                # In smart auto_zh_en mode, if the upstream detector reveals our local script
                # heuristic chose the wrong direction (same-language echo or Kanji detected as ja),
                # flip the target once and lock the detected source language.
                if (
                    source_lang == "auto"
                    and target_lang is None
                    and default_target == "auto_zh_en"
                    and preset.kind not in {"openai_compat", "astrbot_llm"}
                ):
                    det_norm = normalize_lang(detected, allow_auto=False) or ""
                    local_lang_pre, local_conf_pre = detect_script_lang_with_confidence(text)
                    new_target: str | None = None
                    if (
                        effective_target in {"zh-CN", "zh-TW"}
                        and det_norm in {"zh-CN", "zh-TW"}
                        and _HAN_PATTERN.search(text)
                    ):
                        new_target = "en"
                    elif (
                        effective_target == "en"
                        and det_norm == "en"
                        and _LATIN_PATTERN.search(text)
                    ):
                        new_target = "zh-CN"
                    elif (
                        effective_target == "en"
                        and local_lang_pre == "zh-CN"
                        and local_conf_pre == "low"
                        and det_norm == "ja"
                    ):
                        new_target = "zh-CN"

                    if new_target and new_target != effective_target:
                        try:
                            re_cleaned, re_det, re_yd = await self._dispatch_with_ascii_guard(
                                preset=preset,
                                text=text,
                                source_lang=det_norm,
                                target_lang=new_target,
                                config=config,
                                use_custom_override=use_custom,
                                llm_callback=llm_callback,
                                dict_mode=dict_mode,
                            )
                            if re_cleaned.strip():
                                cleaned = re_cleaned
                                detected = re_det or det_norm
                                effective_target = new_target
                                prefetched_yd = re_yd
                                flipped_by_upstream = True
                        except Exception as flip_exc:
                            _logger.debug(
                                "auto_zh_en 自动翻向重译失败，保留原译文: %s",
                                redact_config_secrets(str(flip_exc), config),
                            )

            dict_entries: list[str] | None = None
            if dict_mode and preset.kind not in {"openai_compat", "astrbot_llm"}:
                dict_entries = await self._lookup_dictionary(
                    text=text.strip(),
                    source_lang=source_lang,
                    target_lang=effective_target,
                    detected_lang=detected,
                    config=config,
                    prefetched_youdao=prefetched_yd,
                ) or None
            low_conf_hint = ""
            if source_lang == "auto" and not flipped_by_upstream:
                local_lang, local_conf = detect_script_lang_with_confidence(text)
                if local_conf == "low":
                    if (
                        local_lang == "zh-CN"
                        and target_lang is None
                        and default_target == "auto_zh_en"
                    ):
                        low_conf_hint = (
                            "纯汉字在自动模式下可能存在中日歧义，如需指定源语言可使用 /fy ja->zh <文本>"
                        )
                    elif preset.kind in {"mymemory", "youdao_web"} and (
                        _LATIN_OVERLAP_ACCENT_PATTERN.search(text)
                        or _FR_CEDILLA_PATTERN.search(text)
                    ):
                        low_conf_hint = (
                            "当前接口无法自动区分拉丁语种，如需精确翻译可使用 /fy fr->zh 或 /fy es->zh <文本>"
                        )

            return TranslationResult(
                translated_text=cleaned,
                provider_key=preset.key,
                provider_name=preset.name,
                source_lang=source_lang,
                target_lang=effective_target,
                detected_lang=detected,
                fallback_used=(idx > 0),
                errors=errors or None,
                dict_entries=dict_entries,
                low_confidence_hint=low_conf_hint,
            )

        errors: list[str] = []
        for idx, provider_key in enumerate(chain):
            preset = PROVIDER_PRESETS[provider_key]
            remaining = deadline - time.monotonic()
            if remaining <= 0.25:
                errors.append(f"已达回退总超时上限 ({int(total_budget)}s)，中止后续回退")
                break
            step_timeout = min(per_req_timeout, remaining)
            try:
                res = await asyncio.wait_for(
                    _run_single_provider(idx, provider_key, preset),
                    timeout=step_timeout,
                )
                cache_ttl = (
                    self._FALLBACK_CACHE_TTL_SECONDS
                    if res.fallback_used
                    else self._CACHE_TTL_SECONDS
                )
                self._cache_put(cache_key, res, ttl_seconds=cache_ttl)
                return res
            except NoAstrBotProviderError as exc:
                if len(chain) == 1:
                    raise
                safe_err = redact_config_secrets(str(exc), config)
                errors.append(f"{preset.name}: {safe_err}")
            except asyncio.TimeoutError:
                errors.append(f"{preset.name}: 请求超时 ({step_timeout:.1f}s)")
            except Exception as exc:
                safe_err = redact_config_secrets(str(exc), config)
                errors.append(f"{preset.name}: {safe_err}")

        raise TranslationError("；".join(errors) if errors else "所有翻译接口均请求失败")

    async def probe_presets(
        self,
        config: dict[str, Any],
        *,
        timeout_seconds: float = 4.0,
    ) -> list[PresetProbeResult]:
        """Concurrently probe keyless free presets and classify key-required / self-hosted ones."""
        probe_cfg = dict(config)
        probe_adv = dict(config.get("advanced") or {})
        probe_adv["timeout_seconds"] = max(3, int(round(timeout_seconds)))
        probe_adv["enable_dict_lookup"] = False
        probe_cfg["advanced"] = probe_adv
        probe_cfg["enable_auto_fallback"] = False

        keyless_kinds = {
            "bing",
            "youdao_web",
            "mymemory",
            "google_gtx",
            "google_clients5",
            "mozhi",
            "lingva",
        }
        key_required_keys = {
            "zhipu_free",
            "siliconflow_free",
            "groq_free",
            "niutrans",
            "volcengine",
            "baidu_fanyi",
            "aliyun_mt",
        }
        has_api_key = bool(str(config.get("api_key") or "").strip())
        has_baidu_app_id = bool(str(config.get("baidu_app_id") or "").strip())
        has_volc_sk = bool(str(config.get("volcengine_secret_key") or "").strip())
        has_aliyun_sk = bool(str(config.get("aliyun_access_secret") or "").strip())

        def _key_status(key: str) -> tuple[str, str]:
            if key == "baidu_fanyi":
                if has_api_key and has_baidu_app_id:
                    return "key_configured", "已填写 App ID 与密钥（未实测连通性）"
                if has_api_key:
                    return "needs_key", "缺少百度 App ID"
                if has_baidu_app_id:
                    return "needs_key", "缺少百度密钥 (API Key)"
                return "needs_key", "需填 App ID 与免费密钥"
            if key == "volcengine":
                if has_api_key and has_volc_sk:
                    return "key_configured", "已填写 AK 与 SK（未实测连通性）"
                if has_api_key:
                    return "needs_key", "缺少火山 Secret Access Key"
                return "needs_key", "需填火山 AK 与 SK"
            if key == "aliyun_mt":
                if has_api_key and has_aliyun_sk:
                    return "key_configured", "已填写 AccessKey ID 与 Secret（未实测连通性）"
                if has_api_key:
                    return "needs_key", "缺少阿里云 AccessKey Secret"
                return "needs_key", "需填阿里云 AK ID 与 Secret"
            return (
                ("key_configured", "已填写 Key（未实测连通性）")
                if has_api_key
                else ("needs_key", "需填免费 API Key")
            )

        async def _probe_one(preset: ProviderPreset) -> PresetProbeResult:
            if preset.key == "astrbot_llm":
                return PresetProbeResult(
                    key=preset.key,
                    name=preset.name,
                    category="builtin_llm",
                    status="builtin",
                    detail="复用 AstrBot 内置模型（未实测连通性）",
                )
            if preset.key in key_required_keys:
                st, detail = _key_status(preset.key)
                return PresetProbeResult(
                    key=preset.key,
                    name=preset.name,
                    category="key_required",
                    status=st,
                    detail=detail,
                )
            if preset.kind not in keyless_kinds:
                return PresetProbeResult(
                    key=preset.key,
                    name=preset.name,
                    category="self_hosted",
                    status="self_hosted",
                    detail="需自建服务或填写自定义地址（未实测连通性）",
                )

            start = time.monotonic()
            try:
                translated, _ = await asyncio.wait_for(
                    self._dispatch_provider(
                        preset=preset,
                        text="hello",
                        source_lang="en",
                        target_lang="zh-CN",
                        config=probe_cfg,
                        use_custom_override=False,
                        llm_callback=None,
                        dict_mode=False,
                    ),
                    timeout=timeout_seconds,
                )
                elapsed_ms = int((time.monotonic() - start) * 1000)
                if translated and translated.strip():
                    return PresetProbeResult(
                        key=preset.key,
                        name=preset.name,
                        category="keyless",
                        status="ok",
                        latency_ms=elapsed_ms,
                        detail=f"{elapsed_ms}ms",
                    )
                return PresetProbeResult(
                    key=preset.key,
                    name=preset.name,
                    category="keyless",
                    status="fail",
                    latency_ms=elapsed_ms,
                    detail="返回为空",
                )
            except asyncio.TimeoutError:
                elapsed_ms = int((time.monotonic() - start) * 1000)
                return PresetProbeResult(
                    key=preset.key,
                    name=preset.name,
                    category="keyless",
                    status="fail",
                    latency_ms=elapsed_ms,
                    detail=f"超时 (>{timeout_seconds:.0f}s)",
                )
            except Exception as exc:
                elapsed_ms = int((time.monotonic() - start) * 1000)
                safe_err = redact_config_secrets(str(exc), config)
                short_err = safe_err.splitlines()[0][:48] if safe_err else "不可达"
                return PresetProbeResult(
                    key=preset.key,
                    name=preset.name,
                    category="keyless",
                    status="fail",
                    latency_ms=elapsed_ms,
                    detail=short_err,
                )

        tasks = [_probe_one(preset) for preset in PROVIDER_PRESETS.values()]
        return list(await asyncio.gather(*tasks))

    async def _dispatch_with_ascii_guard(
        self,
        *,
        preset: ProviderPreset,
        text: str,
        source_lang: str,
        target_lang: str,
        config: dict[str, Any],
        use_custom_override: bool,
        llm_callback: Callable[..., Awaitable[str]] | None,
        dict_mode: bool,
    ) -> tuple[str, str, dict[str, Any] | None]:
        """Dispatch translation and guard short ASCII English words against Latin misdetection."""
        translated, detected = await self._dispatch_provider(
            preset=preset,
            text=text,
            source_lang=source_lang,
            target_lang=target_lang,
            config=config,
            use_custom_override=use_custom_override,
            llm_callback=llm_callback,
            dict_mode=dict_mode,
        )
        cleaned = translated.strip()
        if not cleaned:
            raise TranslationError("返回译文为空")

        prefetched_yd: dict[str, Any] | None = None
        det_norm = normalize_lang(detected, allow_auto=False) or ""
        stripped_lower = text.strip().lower()
        if (
            preset.kind not in {"openai_compat", "astrbot_llm"}
            and source_lang == "auto"
            and dict_mode
            and target_lang != "en"
            and _is_pure_ascii_words(text)
            and det_norm != "en"
            and stripped_lower not in _NON_ENGLISH_ASCII_WORDS
        ):
            prefetched_yd = await self._fetch_youdao_json(text.strip(), "en", config)
            if prefetched_yd and _is_confident_english_ec(prefetched_yd.get("ec")):
                detected = "en"
                if det_norm in _AMBIGUOUS_LATIN_CODES:
                    try:
                        re_translated, _ = await self._dispatch_provider(
                            preset=preset,
                            text=text,
                            source_lang="en",
                            target_lang=target_lang,
                            config=config,
                            use_custom_override=use_custom_override,
                            llm_callback=llm_callback,
                            dict_mode=dict_mode,
                        )
                        if re_translated.strip():
                            cleaned = re_translated.strip()
                    except Exception as exc:
                        _logger.debug(
                            "ASCII 英语重译失败，保留首次译文: %s",
                            redact_config_secrets(str(exc), config),
                        )
        return cleaned, detected, prefetched_yd

    async def _translate_mixed_blocks(
        self,
        *,
        blocks: list[tuple[str, str]],
        preset: ProviderPreset,
        target_lang: str,
        config: dict[str, Any],
        use_custom_override: bool,
        llm_callback: Callable[..., Awaitable[str]] | None,
    ) -> tuple[str, str]:
        """Translate each script-homogeneous block independently so mixed lines do not cross-corrupt."""
        rendered_parts: list[str] = []
        detected_langs: list[str] = []
        for script_tag, block_raw in blocks:
            core = block_raw.strip()
            if not core:
                rendered_parts.append(block_raw)
                continue
            lead_len = len(block_raw) - len(block_raw.lstrip())
            trail_len = len(block_raw) - len(block_raw.rstrip())
            lead_ws = block_raw[:lead_len]
            trail_ws = block_raw[len(block_raw) - trail_len :] if trail_len else ""

            block_src = (
                script_tag
                if script_tag in {"ja", "ko", "ru", "uk", "ar", "he", "hi", "th", "el"}
                else "auto"
            )
            if script_tag == "cjk":
                cjk_lang, cjk_conf = detect_script_lang_with_confidence(core)
                if cjk_conf == "high":
                    block_src = cjk_lang
            if block_src == target_lang:
                block_out = core
                norm_det = block_src
            else:
                block_out, det, _ = await self._dispatch_with_ascii_guard(
                    preset=preset,
                    text=core,
                    source_lang=block_src,
                    target_lang=target_lang,
                    config=config,
                    use_custom_override=use_custom_override,
                    llm_callback=llm_callback,
                    dict_mode=False,
                )
                norm_det = normalize_lang(det, allow_auto=False) or (
                    block_src if block_src != "auto" else ""
                )
            if norm_det and norm_det not in detected_langs:
                detected_langs.append(norm_det)
            rendered_parts.append(f"{lead_ws}{block_out}{trail_ws}")

        merged = "".join(rendered_parts).strip()
        if not merged:
            raise TranslationError("返回译文为空")
        return merged, "+".join(detected_langs)

    async def _dispatch_provider(
        self,
        preset: ProviderPreset,
        text: str,
        source_lang: str,
        target_lang: str,
        config: dict[str, Any],
        use_custom_override: bool,
        llm_callback: Callable[..., Awaitable[str]] | None,
        dict_mode: bool = False,
    ) -> tuple[str, str]:
        custom_url = str(config.get("custom_api_url") or "").strip() if use_custom_override else ""
        url = custom_url or preset.default_url
        api_key = str(config.get("api_key") or "").strip() if use_custom_override else ""

        if preset.kind != "astrbot_llm":
            if not url or not re.match(r"^https?://", url, re.IGNORECASE):
                raise TranslationError("未配置有效的 HTTP/HTTPS API 地址")

        dispatch_map = {
            "bing": self._translate_bing,
            "youdao_web": self._translate_youdao_web,
            "mymemory": self._translate_mymemory,
            "google_gtx": self._translate_google_gtx,
            "google_clients5": self._translate_google_clients5,
            "mozhi": self._translate_mozhi,
            "lingva": self._translate_lingva,
            "niutrans": self._translate_niutrans,
            "volcengine": self._translate_volcengine,
            "baidu_fanyi": self._translate_baidu_fanyi,
            "aliyun_mt": self._translate_aliyun_mt,
            "libretranslate": self._translate_libretranslate,
            "deeplx": self._translate_deeplx,
            "openai_compat": self._translate_openai_compat,
            "custom_http": self._translate_custom_http,
        }

        if preset.kind == "astrbot_llm":
            if llm_callback is None:
                raise TranslationError("当前环境不支持内置 LLM 回调")
            src_label = get_lang_label(source_lang)
            tgt_label = get_lang_label(target_lang)
            try:
                out = await llm_callback(text, src_label, tgt_label, dict_mode=dict_mode)
            except TypeError:
                out = await llm_callback(text, src_label, tgt_label)
            return out, ""

        handler = dispatch_map.get(preset.kind)
        if not handler:
            raise TranslationError(f"未知的接口类型: {preset.kind}")
        return await handler(
            preset=preset,
            url=url,
            text=text,
            source_lang=source_lang,
            target_lang=target_lang,
            api_key=api_key,
            config=config,
            dict_mode=dict_mode,
        )
