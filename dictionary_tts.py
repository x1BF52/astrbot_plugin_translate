"""Dictionary lookup, multimodal image translation, and cloud/AstrBot TTS synthesis."""

from __future__ import annotations

import asyncio
import html
import json
import logging
import re
import time
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

import aiohttp

from .language import (
    _BING_LANG_MAP,
    _BING_POS_LABELS,
    _BING_TTS_VOICES,
    _GOOGLE_TTS_LANG_MAP,
    _YOUDAO_TTS_LANG_MAP,
    _map_lang,
    _truncate_senses,
    build_llm_image_prompt,
    clean_llm_translation,
    clean_tts_text,
    detect_script_lang,
    normalize_lang,
)
from .models import (
    DEFAULT_UA,
    PROVIDER_PRESETS,
    SpeechResult,
    TranslationError,
    TranslationResult,
)
from .security import (
    _image_ref_to_openai_url_sync,
    redact_config_secrets,
    resolve_ai_provider_choice,
    validate_image_ref_sync,
)

_logger = logging.getLogger(__name__)


class DictionaryTTSMixin:
    """Mixin providing dictionary lookup, multimodal image OCR translation, and TTS."""

    async def _lookup_dictionary(
        self,
        text: str,
        source_lang: str,
        target_lang: str,
        detected_lang: str,
        config: dict[str, Any],
        prefetched_youdao: dict[str, Any] | None = None,
    ) -> list[str]:
        """Fetch multi-POS dictionary senses for words/phrases without failing main translation."""
        src_hint = (
            source_lang
            if source_lang != "auto"
            else (normalize_lang(detected_lang, allow_auto=False) or detect_script_lang(text))
        )
        if src_hint == target_lang:
            return []

        prefer_youdao = target_lang == "zh-CN" and src_hint in {"en", "ja", "fr"}
        try:
            if prefer_youdao:
                if prefetched_youdao is not None and src_hint == "en":
                    entries = self._format_youdao_dict_payload(
                        prefetched_youdao, text, src_hint, target_lang
                    )
                else:
                    entries = await self._fetch_youdao_dict(text, src_hint, target_lang, config)
                if entries:
                    return entries
                return await self._fetch_bing_dict(text, src_hint, target_lang, config)

            entries = await self._fetch_bing_dict(text, src_hint, target_lang, config)
            if entries:
                return entries
            if target_lang == "zh-CN" or (src_hint == "zh-CN" and target_lang == "en"):
                if prefetched_youdao is not None and src_hint == "en":
                    return self._format_youdao_dict_payload(
                        prefetched_youdao, text, src_hint, target_lang
                    )
                return await self._fetch_youdao_dict(text, src_hint, target_lang, config)
        except Exception as exc:
            _logger.debug("词典查询回退失败: %s", redact_config_secrets(str(exc), config))
            return []
        return []

    async def _fetch_youdao_json(
        self,
        text: str,
        src_hint: str,
        config: dict[str, Any],
    ) -> dict[str, Any] | None:
        params: dict[str, str] = {"q": text}
        if src_hint == "ja":
            params["le"] = "jap"
        elif src_hint == "fr":
            params["le"] = "fr"

        url = "https://dict.youdao.com/jsonapi"
        session = await self._get_session()
        try:
            async with session.get(
                url,
                params=params,
                headers={"User-Agent": DEFAULT_UA, "Accept": "application/json"},
                proxy=self._request_proxy(url, config),
                timeout=aiohttp.ClientTimeout(total=5),
            ) as resp:
                if resp.status != 200:
                    return None
                data = json.loads(await resp.text(errors="ignore"))
            return data if isinstance(data, dict) else None
        except Exception as exc:
            _logger.debug("有道词典 JSON 查询失败: %s", redact_config_secrets(str(exc), config))
            return None

    async def _fetch_youdao_dict(
        self,
        text: str,
        src_hint: str,
        target_lang: str,
        config: dict[str, Any],
    ) -> list[str]:
        if target_lang not in {"zh-CN", "en"}:
            return []
        data = await self._fetch_youdao_json(text, src_hint, config)
        if not data:
            return []
        return self._format_youdao_dict_payload(data, text, src_hint, target_lang)

    def _format_youdao_dict_payload(
        self,
        data: dict[str, Any],
        text: str,
        src_hint: str,
        target_lang: str,
    ) -> list[str]:
        if target_lang not in {"zh-CN", "en"} or not isinstance(data, dict):
            return []

        lines: list[str] = []
        if target_lang == "zh-CN" and src_hint == "en" and isinstance(data.get("ec"), dict):
            word_list = data["ec"].get("word") or []
            if word_list and isinstance(word_list[0], dict):
                entry = word_list[0]
                phones: list[str] = []
                if entry.get("ukphone"):
                    phones.append(f"英 /{entry['ukphone']}/")
                if entry.get("usphone"):
                    phones.append(f"美 /{entry['usphone']}/")
                if phones:
                    lines.append("  ".join(phones))

                for tr_item in (entry.get("trs") or [])[:6]:
                    inner = (tr_item.get("tr") or [{}])[0] if isinstance(tr_item, dict) else {}
                    vals = (inner.get("l") or {}).get("i") or []
                    text_val = " ".join(str(x) for x in vals if isinstance(x, str)).strip()
                    if text_val:
                        lines.append(f"• {_truncate_senses(text_val)}")

            phrs_block = (data.get("phrs") or {}).get("phrs") or []
            phrase_items: list[str] = []
            for p_item in phrs_block[:3]:
                phr = p_item.get("phr") if isinstance(p_item, dict) else None
                if not isinstance(phr, dict):
                    continue
                head = ((phr.get("headword") or {}).get("l") or {}).get("i")
                trs = phr.get("trs") or []
                meaning = ((trs[0].get("tr") or {}).get("l") or {}).get("i") if trs else None
                if isinstance(head, str) and isinstance(meaning, str) and head and meaning:
                    phrase_items.append(f"{head} ({_truncate_senses(meaning, max_senses=2, max_len=28)})")
            if phrase_items and len(lines) > 0:
                lines.append("常见搭配：" + "、".join(phrase_items))
            return lines if lines else []

        if target_lang == "zh-CN" and src_hint in {"ja", "fr"}:
            section_key = "jc" if src_hint == "ja" else "fc"
            sec = data.get(section_key)
            word_list = sec.get("word") or [] if isinstance(sec, dict) else []
            if word_list and isinstance(word_list[0], dict):
                entry = word_list[0]
                reading = ((entry.get("return-phrase") or {}).get("l") or {}).get("i")
                phone = entry.get("phone")
                header_parts: list[str] = []
                if isinstance(reading, str) and reading and reading != text:
                    sup = entry.get("phonesup") or ""
                    header_parts.append(f"{reading}{sup}")
                if isinstance(phone, str) and phone:
                    header_parts.append(f"/{phone}/")
                if header_parts:
                    lines.append("  ".join(header_parts))

                for tr_grp in (entry.get("trs") or [])[:6]:
                    if not isinstance(tr_grp, dict):
                        continue
                    pos = str(tr_grp.get("pos") or "").strip()
                    meanings: list[str] = []
                    for sub in tr_grp.get("tr") or []:
                        vals = ((sub.get("l") or {}).get("i") or []) if isinstance(sub, dict) else []
                        meanings.extend(str(v).strip() for v in vals if isinstance(v, str) and v.strip())
                    if meanings:
                        prefix = f"[{pos}] " if pos else ""
                        lines.append(f"• {prefix}{_truncate_senses('；'.join(meanings))}")
                return lines

        if target_lang == "en" and src_hint == "zh-CN" and isinstance(data.get("ce"), dict):
            word_list = data["ce"].get("word") or []
            if word_list and isinstance(word_list[0], dict):
                entry = word_list[0]
                if entry.get("phone"):
                    lines.append(f"/{entry['phone']}/")
                for tr_item in (entry.get("trs") or [])[:5]:
                    inner = (tr_item.get("tr") or [{}])[0] if isinstance(tr_item, dict) else {}
                    l_obj = inner.get("l") or {}
                    pos = str(l_obj.get("pos") or "").strip()
                    words = [
                        str(tok.get("#text")).strip()
                        for tok in (l_obj.get("i") or [])
                        if isinstance(tok, dict) and tok.get("#text")
                    ]
                    tran = str(l_obj.get("#tran") or "").strip()
                    if words:
                        prefix = f"{pos} " if pos else ""
                        gloss = f"（{_truncate_senses(tran, max_senses=2, max_len=30)}）" if tran else ""
                        lines.append(f"• {prefix}{', '.join(words)}{gloss}")
                return lines

        return []

    async def _fetch_bing_dict(
        self,
        text: str,
        src_hint: str,
        target_lang: str,
        config: dict[str, Any],
    ) -> list[str]:
        src = _map_lang(src_hint, _BING_LANG_MAP)
        tgt = _map_lang(target_lang, _BING_LANG_MAP)
        if not src or src == "auto-detect" or src == tgt:
            return []

        tok = await self._fetch_bing_token("https://cn.bing.com", config)
        req_url = (
            f"{tok['origin']}/tlookupv3?isVertical=1&IG={tok['ig']}"
            f"&IID={tok['iid']}&SFX={tok['sfx']}"
        )
        headers = {
            "User-Agent": DEFAULT_UA,
            "Origin": tok["origin"],
            "Referer": f"{tok['origin']}/translator",
            "Accept": "*/*",
        }
        form = {"from": src, "to": tgt, "text": text, "token": tok["token"], "key": tok["key"]}

        session = await self._get_session()
        async with session.post(
            req_url,
            data=form,
            headers=headers,
            proxy=self._request_proxy(req_url, config),
            timeout=aiohttp.ClientTimeout(total=5),
        ) as resp:
            if resp.status != 200:
                return []
            data = json.loads(await resp.text(errors="ignore"))

        if not isinstance(data, list) or not data or not isinstance(data[0], dict):
            return []
        translations = data[0].get("translations") or []
        if not translations:
            return []

        grouped: dict[str, list[str]] = {}
        for item in translations:
            if not isinstance(item, dict):
                continue
            target_word = str(item.get("displayTarget") or item.get("normalizedTarget") or "").strip()
            if not target_word:
                continue
            raw_pos = str(item.get("posTag") or "OTHER").upper()
            pos_label = _BING_POS_LABELS.get(raw_pos, raw_pos.lower())
            bucket = grouped.setdefault(pos_label, [])
            if target_word not in bucket and len(bucket) < 6:
                bucket.append(target_word)

        return [f"• {pos} {'；'.join(words)}" for pos, words in list(grouped.items())[:6]]

    async def translate_images(
        self,
        *,
        image_urls: list[str],
        user_text: str,
        config: dict[str, Any],
        source_lang: str = "auto",
        target_lang: str | None = None,
        astrbot_image_callback: Callable[..., Awaitable[str]] | None = None,
    ) -> TranslationResult:
        """Translate visible text in image(s) via multimodal LLM."""
        if not image_urls:
            raise TranslationError("未检测到可识别的图片")

        ai_cfg = config.get("ai_settings") or {}
        legacy_cfg = config.get("image_translation") or {}
        enable_img = ai_cfg.get(
            "enable_image_translation",
            legacy_cfg.get("enable_image_translation", True),
        )
        if not bool(enable_img):
            raise TranslationError("图片翻译功能已在配置中关闭")

        adv = config.get("advanced") or {}
        use_markdown = bool(adv.get("output_markdown", False))
        default_target = str(config.get("default_target_lang") or "auto_zh_en")
        custom_prompt = str(
            ai_cfg.get("image_system_prompt")
            or legacy_cfg.get("image_system_prompt")
            or ""
        ).strip()
        system_prompt = build_llm_image_prompt(
            source_lang=source_lang,
            target_lang=target_lang,
            default_target=default_target,
            use_markdown=use_markdown,
            custom_prompt=custom_prompt,
        )
        prompt_text = (
            user_text.strip()
            if user_text and user_text.strip()
            else "请识别并翻译图片中的全部可见文字。"
        )
        display_target = (
            target_lang
            or (
                "auto_zh_en"
                if default_target == "auto_zh_en"
                else (normalize_lang(default_target, allow_auto=False) or "zh-CN")
            )
        )

        ai_choice = resolve_ai_provider_choice(config)
        legacy_source = str(legacy_cfg.get("image_llm_source") or "auto").strip()
        primary = str(config.get("api_provider") or "bing_cn")
        explicit_openai = ai_choice.lower() in {"openai_compat", "openai"}
        provider_id_override = "" if explicit_openai else ai_choice

        # Validate ALL image references upfront (SSRF, local sandbox, data/base64 magic) for every vision path
        safe_image_urls: list[str] = []
        for ref in image_urls:
            safe_image_urls.append(await asyncio.to_thread(validate_image_ref_sync, ref))

        per_step_timeout = max(self._timeout_seconds(config), 20.0)
        total_budget = max(self._fallback_total_budget(config), per_step_timeout)
        deadline = time.monotonic() + total_budget

        def _step_timeout() -> float:
            rem = deadline - time.monotonic()
            if rem <= 0.25:
                raise TranslationError(f"图片翻译已达总超时上限 ({total_budget:.0f}s)")
            return min(per_step_timeout, rem)

        async def _via_astrbot() -> tuple[str, str, str]:
            if astrbot_image_callback is None:
                raise TranslationError("当前环境不支持 AstrBot 内置视觉大模型调用")
            step_timeout = _step_timeout()
            try:
                out = await asyncio.wait_for(
                    astrbot_image_callback(
                        prompt_text,
                        system_prompt,
                        safe_image_urls,
                        provider_id_override=provider_id_override,
                    ),
                    timeout=step_timeout,
                )
            except asyncio.TimeoutError as exc:
                raise TranslationError(f"图片翻译请求超时 ({step_timeout:.0f}s)") from exc
            cleaned = clean_llm_translation(out)
            if not cleaned:
                raise TranslationError("大模型未返回有效图片翻译结果")
            return cleaned, "astrbot_llm", "AstrBot 内置大模型 (视觉)"

        async def _via_openai() -> tuple[str, str, str]:
            step_timeout = _step_timeout()
            try:
                out = await asyncio.wait_for(
                    self._translate_images_openai_compat(
                        image_urls=safe_image_urls,
                        user_prompt=prompt_text,
                        system_prompt=system_prompt,
                        config=config,
                    ),
                    timeout=step_timeout,
                )
            except asyncio.TimeoutError as exc:
                raise TranslationError(f"图片翻译请求超时 ({step_timeout:.0f}s)") from exc
            return out, "openai_compat", "OpenAI 兼容接口 (视觉)"

        try_openai_first = explicit_openai or (
            not ai_choice
            and (
                legacy_source == "openai_compat"
                or (legacy_source == "auto" and primary == "openai_compat")
            )
        )
        if try_openai_first:
            try:
                translated, pkey, pname = await _via_openai()
                return TranslationResult(
                    translated_text=translated,
                    provider_key=pkey,
                    provider_name=pname,
                    source_lang="image",
                    target_lang=display_target,
                    detected_lang="image",
                )
            except Exception as first_exc:
                _logger.debug(
                    "OpenAI 兼容视觉翻译失败，检查是否可回退 AstrBot: %s",
                    redact_config_secrets(str(first_exc), config),
                )
                if not explicit_openai and legacy_source == "auto" and astrbot_image_callback is not None:
                    try:
                        translated, pkey, pname = await _via_astrbot()
                        return TranslationResult(
                            translated_text=translated,
                            provider_key=pkey,
                            provider_name=pname,
                            source_lang="image",
                            target_lang=display_target,
                            detected_lang="image",
                            fallback_used=True,
                            errors=[redact_config_secrets(str(first_exc), config)],
                        )
                    except Exception as fb_exc:
                        _logger.debug(
                            "AstrBot 视觉回退同样失败: %s",
                            redact_config_secrets(str(fb_exc), config),
                        )
                raise

        translated, pkey, pname = await _via_astrbot()
        return TranslationResult(
            translated_text=translated,
            provider_key=pkey,
            provider_name=pname,
            source_lang="image",
            target_lang=display_target,
            detected_lang="image",
        )

    async def _translate_images_openai_compat(
        self,
        *,
        image_urls: list[str],
        user_prompt: str,
        system_prompt: str,
        config: dict[str, Any],
    ) -> str:
        preset = PROVIDER_PRESETS["openai_compat"]
        url = str(config.get("custom_api_url") or "").strip() or preset.default_url
        api_key = str(config.get("api_key") or "").strip()
        if not url or not re.match(r"^https?://", url, re.IGNORECASE):
            raise TranslationError("未配置有效的 OpenAI 兼容 API 地址")

        content_parts: list[dict[str, Any]] = [{"type": "text", "text": user_prompt}]
        for ref in image_urls:
            resolved_url = await asyncio.to_thread(_image_ref_to_openai_url_sync, ref)
            content_parts.append({"type": "image_url", "image_url": {"url": resolved_url}})

        return await self._post_openai_chat(
            preset=preset,
            url=url,
            api_key=api_key,
            config=config,
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": content_parts},
            ],
        )

    @staticmethod
    def _validate_audio_bytes(data: bytes, provider_name: str) -> str:
        if not data or len(data) < 128:
            raise TranslationError(f"{provider_name} 返回音频数据过短或为空")
        head = data.lstrip()[:24].lower()
        if head.startswith((b"<html", b"<!doc", b"<?xml", b"<error", b"{", b"[")):
            raise TranslationError(f"{provider_name} 返回了非音频错误响应")
        if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WAVE":
            return "audio/wav"
        if data[:4] == b"OggS":
            return "audio/ogg"
        return "audio/mpeg"

    async def _read_bytes_response(self, resp: Any, provider_name: str) -> tuple[bytes, str]:
        if resp.status not in range(200, 300):
            raise TranslationError(f"{provider_name} HTTP {resp.status}")
        if hasattr(resp, "read"):
            raw = await resp.read()
        elif hasattr(resp, "_body") and isinstance(resp._body, (bytes, bytearray)):
            raw = bytes(resp._body)
        else:
            raw = (await resp.text(errors="ignore")).encode("latin1")
        data = bytes(raw)
        mime_type = self._validate_audio_bytes(data, provider_name)
        return data, mime_type

    async def synthesize_speech(
        self,
        *,
        text: str,
        lang: str,
        config: dict[str, Any],
        astrbot_tts_callback: Callable[[str], Awaitable[SpeechResult | bytes | str]] | None = None,
    ) -> SpeechResult:
        """Synthesize pronunciation audio using Bing/Youdao/Google free TTS or AstrBot TTS."""
        voice_cfg = config.get("voice_settings") or {}
        if not bool(voice_cfg.get("enable_voice", True)):
            raise TranslationError("语音发音功能已在配置中关闭")

        try:
            max_chars = int(voice_cfg.get("tts_max_chars", 300))
        except (TypeError, ValueError):
            max_chars = 300
        cleaned = clean_tts_text(text, max_chars=max_chars)
        if not cleaned:
            raise TranslationError("没有可用于语音合成的文本内容")

        norm_lang = normalize_lang(lang, allow_auto=False) if lang else None
        if not norm_lang:
            norm_lang = detect_script_lang(cleaned)

        selected = str(voice_cfg.get("tts_provider") or "auto").strip()
        allow_fallback = bool(config.get("enable_auto_fallback", True))

        if selected == "auto":
            chain = ["bing_tts", "youdao_tts", "google_tts"]
            if astrbot_tts_callback is not None:
                chain.append("astrbot_tts")
        elif selected in {"bing_tts", "youdao_tts", "google_tts", "astrbot_tts"}:
            chain = [selected]
            if allow_fallback:
                for fb in ("bing_tts", "youdao_tts", "google_tts", "astrbot_tts"):
                    if fb != selected and (fb != "astrbot_tts" or astrbot_tts_callback is not None):
                        chain.append(fb)
        else:
            chain = ["bing_tts", "youdao_tts", "google_tts"]

        errors: list[str] = []
        for engine in chain:
            try:
                if engine == "bing_tts":
                    return await self._tts_bing(cleaned, norm_lang, config)
                if engine == "youdao_tts":
                    return await self._tts_youdao(cleaned, norm_lang, config)
                if engine == "google_tts":
                    return await self._tts_google(cleaned, norm_lang, config)
                if engine == "astrbot_tts":
                    return await self._tts_astrbot(cleaned, norm_lang, astrbot_tts_callback)
            except Exception as exc:
                errors.append(f"{engine}: {redact_config_secrets(str(exc), config)}")

        raise TranslationError("；".join(errors) if errors else "语音合成失败")

    async def _tts_bing(
        self,
        text: str,
        lang: str,
        config: dict[str, Any],
    ) -> SpeechResult:
        voice_info = _BING_TTS_VOICES.get(lang)
        if not voice_info:
            raise TranslationError(f"Bing 语音暂不支持语种 {lang}")
        xml_lang, gender, voice_name = voice_info
        escaped = html.escape(text, quote=False)
        ssml = (
            f"<speak version='1.0' xml:lang='{xml_lang}'>"
            f"<voice xml:lang='{xml_lang}' xml:gender='{gender}' name='{voice_name}'>"
            f"{escaped}</voice></speak>"
        )
        session = await self._get_session()
        last_exc: Exception | None = None
        for attempt in range(2):
            tok = await self._fetch_bing_token(
                "https://cn.bing.com", config, force_refresh=(attempt > 0)
            )
            req_url = (
                f"{tok['origin']}/tfettts?isVertical=1&IG={tok['ig']}"
                f"&IID={tok['iid']}&SFX={tok['sfx']}"
            )
            headers = {
                "User-Agent": DEFAULT_UA,
                "Origin": tok["origin"],
                "Referer": f"{tok['origin']}/translator",
            }
            form = {
                "ssml": ssml,
                "token": tok["token"],
                "key": tok["key"],
            }
            try:
                async with session.post(
                    req_url,
                    data=form,
                    headers=headers,
                    proxy=self._request_proxy(req_url, config),
                    timeout=self._timeout(config),
                ) as resp:
                    audio_bytes, mime_type = await self._read_bytes_response(resp, "Bing 语音")
                    return SpeechResult(
                        audio_bytes=audio_bytes,
                        mime_type=mime_type,
                        lang=lang,
                        source_name="Bing 微软语音",
                    )
            except Exception as exc:
                last_exc = exc
                if attempt == 0:
                    continue
        raise last_exc or TranslationError("Bing 语音请求失败")

    async def _tts_youdao(
        self,
        text: str,
        lang: str,
        config: dict[str, Any],
    ) -> SpeechResult:
        params_base = _YOUDAO_TTS_LANG_MAP.get(lang)
        if not params_base:
            raise TranslationError(f"有道语音暂不支持语种 {lang}")
        req_url = "https://dict.youdao.com/dictvoice"
        params = {"audio": text, **params_base}
        session = await self._get_session()
        async with session.get(
            req_url,
            params=params,
            headers={"User-Agent": DEFAULT_UA},
            proxy=self._request_proxy(req_url, config),
            timeout=self._timeout(config),
        ) as resp:
            audio_bytes, mime_type = await self._read_bytes_response(resp, "有道语音")
            return SpeechResult(
                audio_bytes=audio_bytes,
                mime_type=mime_type,
                lang=lang,
                source_name="有道语音",
            )

    async def _tts_google(
        self,
        text: str,
        lang: str,
        config: dict[str, Any],
    ) -> SpeechResult:
        tl = _GOOGLE_TTS_LANG_MAP.get(lang, lang)
        req_url = "https://translate.googleapis.com/translate_tts"
        params = {
            "ie": "UTF-8",
            "client": "gtx",
            "tl": tl,
            "q": text,
        }
        session = await self._get_session()
        async with session.get(
            req_url,
            params=params,
            headers={"User-Agent": DEFAULT_UA},
            proxy=self._request_proxy(req_url, config),
            timeout=self._timeout(config),
        ) as resp:
            audio_bytes, mime_type = await self._read_bytes_response(resp, "Google 语音")
            return SpeechResult(
                audio_bytes=audio_bytes,
                mime_type=mime_type,
                lang=lang,
                source_name="Google 语音",
            )

    async def _tts_astrbot(
        self,
        text: str,
        lang: str,
        astrbot_tts_callback: Callable[[str], Awaitable[SpeechResult | bytes | str]] | None,
    ) -> SpeechResult:
        if astrbot_tts_callback is None:
            raise TranslationError("当前环境未配置 AstrBot 内置 TTS")
        raw_res = await astrbot_tts_callback(text)
        if isinstance(raw_res, SpeechResult):
            return raw_res
        if isinstance(raw_res, (bytes, bytearray)):
            data = bytes(raw_res)
            mime_type = self._validate_audio_bytes(data, "AstrBot 内置 TTS")
            return SpeechResult(
                audio_bytes=data,
                mime_type=mime_type,
                lang=lang,
                source_name="AstrBot 内置 TTS",
            )
        if isinstance(raw_res, str) and raw_res.strip():
            path = Path(raw_res.strip())
            if not path.is_file():
                raise TranslationError("AstrBot 内置 TTS 未生成有效音频文件")
            data = await asyncio.to_thread(path.read_bytes)
            mime_type = self._validate_audio_bytes(data, "AstrBot 内置 TTS")
            return SpeechResult(
                audio_bytes=data,
                mime_type=mime_type,
                lang=lang,
                source_name="AstrBot 内置 TTS",
            )
        raise TranslationError("AstrBot 内置 TTS 返回空结果")
