"""HTTP translation backend implementations for TranslationService."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import html
import json
import logging
import random
import re
import time
import urllib.parse
import uuid
from datetime import datetime, timezone
from typing import Any

import aiohttp

from .language import (
    _ALIYUN_LANG_MAP,
    _BAIDU_LANG_MAP,
    _BING_LANG_MAP,
    _DEEPLX_LANG_MAP,
    _LIBRE_LANG_MAP,
    _LINGVA_LANG_MAP,
    _MOZHI_LANG_MAP,
    _NIUTRANS_LANG_MAP,
    _VOLCENGINE_LANG_MAP,
    _YOUDAO_ZH_PREFIX,
    _map_lang,
    clean_llm_translation,
    detect_script_lang,
    detect_script_lang_with_confidence,
    get_lang_label,
    normalize_lang,
)
from .models import DEFAULT_UA, ProviderPreset, TranslationError, build_llm_system_prompt
from .security import (
    _render_template,
    extract_json_path,
    render_json_template,
    render_url_template,
    sanitize_error_snippet,
)

_logger = logging.getLogger(__name__)


class BackendsMixin:
    """Mixin providing all built-in HTTP/API translation backends."""

    async def _fetch_bing_token(
        self,
        base_origin: str,
        config: dict[str, Any],
        force_refresh: bool = False,
    ) -> dict[str, Any]:
        lock = self._bing_locks.setdefault(base_origin, asyncio.Lock())
        async with lock:
            cached = self._bing_tokens.get(base_origin)
            now = time.monotonic()
            if not force_refresh and cached and now < cached["expires_at"]:
                cached["sfx"] += 1
                return dict(cached)

            page_url = f"{base_origin}/translator"
            session = await self._get_session()
            async with session.get(
                page_url,
                headers={"User-Agent": DEFAULT_UA},
                proxy=self._request_proxy(page_url, config),
                timeout=self._timeout(config),
                allow_redirects=True,
            ) as resp:
                if resp.status != 200:
                    raise TranslationError(f"获取 Bing 会话令牌失败 (HTTP {resp.status})")
                body = await resp.text(errors="ignore")
                parsed_final = urllib.parse.urlparse(str(resp.url))
                if parsed_final.scheme and parsed_final.netloc:
                    final_origin = f"{parsed_final.scheme}://{parsed_final.netloc}"
                else:
                    final_origin = f"{resp.url.scheme}://{resp.url.host}"

            helper = re.search(
                r"params_AbusePreventionHelper\s*=\s*\[(\d+)\s*,\s*['\"]([^'\"]+)['\"]",
                body,
            )
            ig_match = re.search(r"IG\s*[:=]\s*['\"]([A-Za-z0-9]{16,64})['\"]", body)
            if not helper or not ig_match:
                raise TranslationError("解析 Bing 翻译页面令牌失败")
            iid_match = re.search(r"data-iid=['\"]([^'\"]+)['\"]", body)

            entry = {
                "origin": final_origin,
                "key": helper.group(1),
                "token": helper.group(2),
                "ig": ig_match.group(1),
                "iid": iid_match.group(1) if iid_match else "translator.5023",
                "sfx": 1,
                "expires_at": now + 2700,
            }
            self._bing_tokens[base_origin] = entry
            return dict(entry)

    async def _translate_bing(
        self,
        url: str,
        text: str,
        source_lang: str,
        target_lang: str,
        config: dict[str, Any],
        **_: Any,
    ) -> tuple[str, str]:
        parsed = urllib.parse.urlparse(url)
        base_origin = f"{parsed.scheme}://{parsed.netloc}"
        src = _map_lang(source_lang, _BING_LANG_MAP)
        tgt = _map_lang(target_lang, _BING_LANG_MAP)

        session = await self._get_session()
        explicit_ep = url if parsed.path.endswith("ttranslatev3") else ""
        return await self._translate_chunked(
            text,
            900,
            lambda part: self._bing_single_request(
                session=session,
                base_origin=base_origin,
                explicit_endpoint=explicit_ep,
                text=part,
                src=src,
                tgt=tgt,
                config=config,
            ),
        )

    async def _bing_single_request(
        self,
        session: aiohttp.ClientSession,
        base_origin: str,
        explicit_endpoint: str,
        text: str,
        src: str,
        tgt: str,
        config: dict[str, Any],
    ) -> tuple[str, str]:
        for attempt in range(2):
            tok = await self._fetch_bing_token(
                base_origin, config, force_refresh=(attempt > 0)
            )
            api_base = (
                f"{tok['origin']}/ttranslatev3"
                if tok["origin"] != base_origin
                else (explicit_endpoint or f"{tok['origin']}/ttranslatev3")
            )

            req_url = (
                f"{api_base}?isVertical=1&IG={tok['ig']}"
                f"&IID={tok['iid']}&SFX={tok['sfx']}"
            )
            headers = {
                "User-Agent": DEFAULT_UA,
                "Origin": tok["origin"],
                "Referer": f"{tok['origin']}/translator",
                "Accept": "*/*",
            }
            form = {
                "fromLang": src,
                "to": tgt,
                "text": text,
                "token": tok["token"],
                "key": tok["key"],
                "tryFetchingGenderDebiasedTranslations": "true",
            }
            async with session.post(
                req_url,
                data=form,
                headers=headers,
                proxy=self._request_proxy(req_url, config),
                timeout=self._timeout(config),
            ) as resp:
                raw = await resp.text(errors="ignore")
                if resp.status != 200:
                    if attempt == 0:
                        continue
                    raise TranslationError(f"HTTP {resp.status}")

            try:
                data = json.loads(raw)
            except json.JSONDecodeError as exc:
                if attempt == 0:
                    continue
                raise TranslationError("Bing 返回了非 JSON 响应") from exc

            if isinstance(data, dict):
                if data.get("ShowCaptcha"):
                    raise TranslationError("触发 Bing 验证码限制")
                sc = data.get("statusCode")
                err_msg = data.get("errorMessage") or (
                    (data.get("error") or {}).get("message")
                    if isinstance(data.get("error"), dict)
                    else ""
                )
                if attempt == 0:
                    continue
                detail = f"{err_msg} (statusCode={sc})" if err_msg else f"statusCode={sc}"
                raise TranslationError(f"Bing 接口错误 ({detail})")

            if isinstance(data, list) and data:
                translations = data[0].get("translations") or []
                if translations:
                    translated = translations[0].get("text", "")
                    det = (data[0].get("detectedLanguage") or {}).get("language", "")
                    return translated, det

            raise TranslationError("Bing 返回结构异常")

        raise TranslationError("Bing 请求失败")

    async def _translate_youdao_web(
        self,
        url: str,
        text: str,
        source_lang: str,
        target_lang: str,
        config: dict[str, Any],
        **_: Any,
    ) -> tuple[str, str]:
        local_lang, local_conf = detect_script_lang_with_confidence(text)
        actual_src = local_lang if source_lang == "auto" else source_lang
        if target_lang == "zh-TW":
            raise TranslationError("有道网页免费版仅支持简体中文，暂不支持繁体中文目标语种")
        if target_lang == "zh-CN" and source_lang == "auto":
            if local_conf == "high" and local_lang not in _YOUDAO_ZH_PREFIX:
                raise TranslationError(
                    f"有道网页免费版暂不支持 {get_lang_label(local_lang)}，请切换或回退其他接口"
                )
            youdao_type = "AUTO"
        else:
            src_code = _YOUDAO_ZH_PREFIX.get(actual_src)
            tgt_code = _YOUDAO_ZH_PREFIX.get(target_lang)
            if not src_code or not tgt_code:
                raise TranslationError("有道网页免费版暂不支持该语种组合")
            if src_code == tgt_code:
                if actual_src == "zh-TW" and target_lang == "zh-CN":
                    raise TranslationError("有道网页免费版暂不支持繁体中文转简体中文")
                # Never send same-language text with type=AUTO (Youdao AUTO translates EN -> ZH!)
                return text, actual_src
            elif src_code == "ZH_CN" or tgt_code == "ZH_CN":
                youdao_type = f"{src_code}2{tgt_code}"
            else:
                raise TranslationError("有道网页免费版仅支持中文与外语互译")

        session = await self._get_session()
        headers = {
            "User-Agent": DEFAULT_UA,
            "Referer": url,
        }

        async def _send_youdao(chunk: str) -> tuple[str, str]:
            async with session.post(
                url,
                data={"inputtext": chunk, "type": youdao_type},
                headers=headers,
                proxy=self._request_proxy(url, config),
                timeout=self._timeout(config),
            ) as resp:
                if resp.status != 200:
                    raise TranslationError(f"HTTP {resp.status}")
                body = await resp.text(errors="ignore")

            ul_match = re.search(
                r'<ul[^>]*id=["\']translateResult["\'][^>]*>(.*?)</ul>',
                body,
                flags=re.S | re.I,
            )
            if not ul_match:
                raise TranslationError("未解析到有道翻译结果")
            items = re.findall(r"<li[^>]*>(.*?)</li>", ul_match.group(1), flags=re.S | re.I)
            lines = [html.unescape(re.sub(r"<[^>]+>", "", item)).strip() for item in items]
            result = "\n".join(line for line in lines if line)
            if not result:
                raise TranslationError("有道翻译结果为空")
            if source_lang == "auto":
                local_lang, local_conf = detect_script_lang_with_confidence(chunk)
                return result, (local_lang if local_conf == "high" or youdao_type != "AUTO" else "")
            return result, ""

        return await self._translate_chunked(text, 900, _send_youdao)

    async def _translate_mymemory(
        self,
        url: str,
        text: str,
        source_lang: str,
        target_lang: str,
        config: dict[str, Any],
        **_: Any,
    ) -> tuple[str, str]:
        actual_src = detect_script_lang(text) if source_lang == "auto" else source_lang
        if actual_src == target_lang:
            if source_lang != "auto":
                return text, actual_src
            actual_src = "en" if target_lang in {"zh-CN", "zh-TW"} else "zh-CN"

        adv = config.get("advanced") or {}
        email = str(adv.get("mymemory_email") or "").strip()
        session = await self._get_session()

        async def _send_mymemory(chunk: str) -> tuple[str, str]:
            params: dict[str, str] = {
                "q": chunk,
                "langpair": f"{actual_src}|{target_lang}",
            }
            if email:
                params["de"] = email
            async with session.get(
                url,
                params=params,
                headers={"User-Agent": DEFAULT_UA},
                proxy=self._request_proxy(url, config),
                timeout=self._timeout(config),
            ) as resp:
                if resp.status == 429:
                    raise TranslationError("MyMemory 触发速率限制 (429)")
                data = await self._read_json_response(resp, "MyMemory")

            status = data.get("responseStatus")
            if status != 200:
                detail = data.get("responseDetails") or f"status={status}"
                raise TranslationError(f"MyMemory 错误: {detail}")
            if data.get("quotaFinished") is True:
                raise TranslationError("MyMemory 每日免费额度已用尽")
            translated = (data.get("responseData") or {}).get("translatedText", "")
            if "MYMEMORY WARNING" in translated.upper():
                raise TranslationError("MyMemory 每日免费额度已用尽")
            return html.unescape(translated), actual_src if source_lang == "auto" else ""

        return await self._translate_chunked(text, 450, _send_mymemory)

    async def _translate_google_gtx(
        self,
        url: str,
        text: str,
        source_lang: str,
        target_lang: str,
        config: dict[str, Any],
        **_: Any,
    ) -> tuple[str, str]:
        session = await self._get_session()

        async def _send_gtx(chunk: str) -> tuple[str, str]:
            params = {
                "client": "gtx",
                "sl": source_lang,
                "tl": target_lang,
                "dt": "t",
                "q": chunk,
            }
            async with session.get(
                url,
                params=params,
                headers={"User-Agent": DEFAULT_UA},
                proxy=self._request_proxy(url, config),
                timeout=self._timeout(config),
            ) as resp:
                data = await self._read_json_response(resp, "Google GTX")

            if not isinstance(data, list) or not data or not isinstance(data[0], list):
                raise TranslationError("Google GTX 返回结构异常")
            translated = "".join(
                str(seg[0]) for seg in data[0] if isinstance(seg, list) and seg and seg[0]
            )
            detected = str(data[2]) if len(data) > 2 and isinstance(data[2], str) else ""
            return translated, detected

        return await self._translate_chunked(text, 900, _send_gtx)

    async def _translate_google_clients5(
        self,
        url: str,
        text: str,
        source_lang: str,
        target_lang: str,
        config: dict[str, Any],
        **_: Any,
    ) -> tuple[str, str]:
        session = await self._get_session()

        async def _send_c5(chunk: str) -> tuple[str, str]:
            params = {
                "client": "dict-chrome-ex",
                "sl": source_lang,
                "tl": target_lang,
                "dt": "t",
                "q": chunk,
            }
            async with session.get(
                url,
                params=params,
                headers={"User-Agent": DEFAULT_UA},
                proxy=self._request_proxy(url, config),
                timeout=self._timeout(config),
            ) as resp:
                data = await self._read_json_response(resp, "Google Clients5")

            if isinstance(data, list) and data:
                if isinstance(data[0], list):
                    seg_texts: list[str] = []
                    detected = ""
                    for item in data:
                        if isinstance(item, list) and item:
                            seg_texts.append(str(item[0]))
                            if not detected and len(item) > 1 and isinstance(item[1], str):
                                cand = normalize_lang(item[1], allow_auto=False)
                                if cand:
                                    detected = cand
                    return "".join(seg_texts), detected
                if isinstance(data[0], str):
                    return "".join(str(x) for x in data), ""
            if isinstance(data, dict) and "sentences" in data:
                return "".join(s.get("trans", "") for s in data["sentences"]), ""
            raise TranslationError("Google Clients5 返回结构异常")

        return await self._translate_chunked(text, 900, _send_c5)

    async def _translate_mozhi(
        self,
        preset: ProviderPreset,
        url: str,
        text: str,
        source_lang: str,
        target_lang: str,
        config: dict[str, Any],
        **_: Any,
    ) -> tuple[str, str]:
        adv = config.get("advanced") or {}
        engine = str(adv.get("mozhi_engine") or "auto").strip()
        if engine == "auto":
            engine = preset.default_sub_engine or "duckduckgo"

        req_url = url.rstrip("/")
        if not req_url.endswith("/api/translate"):
            req_url = f"{req_url}/api/translate"

        lang_map = (
            {"zh-CN": "zh-CN", "zh-TW": "zh-TW"}
            if engine == "google"
            else _MOZHI_LANG_MAP
        )
        session = await self._get_session()

        async def _send_mozhi(chunk: str) -> tuple[str, str]:
            params = {
                "engine": engine,
                "from": _map_lang(source_lang, lang_map),
                "to": _map_lang(target_lang, lang_map),
                "text": chunk,
            }
            async with session.get(
                req_url,
                params=params,
                headers={"User-Agent": DEFAULT_UA, "Accept": "application/json"},
                proxy=self._request_proxy(req_url, config),
                timeout=self._timeout(config),
            ) as resp:
                data = await self._read_json_response(
                    resp, "Mozhi", allow_error_json=True
                )

            translated = str(data.get("translated-text") or "")
            detected = str(data.get("detected") or "")
            if not translated:
                raise TranslationError("Mozhi 未返回译文")
            return translated, detected

        return await self._translate_chunked(text, 800, _send_mozhi)

    async def _translate_lingva(
        self,
        url: str,
        text: str,
        source_lang: str,
        target_lang: str,
        config: dict[str, Any],
        **_: Any,
    ) -> tuple[str, str]:
        base = url.rstrip("/")
        if not base.endswith("/api/v1"):
            base = f"{base}/api/v1"

        src = _map_lang(source_lang, _LINGVA_LANG_MAP)
        tgt = _map_lang(target_lang, _LINGVA_LANG_MAP)
        session = await self._get_session()

        async def _send_lingva(chunk: str) -> tuple[str, str]:
            encoded = urllib.parse.quote(chunk, safe="")
            req_url = f"{base}/{src}/{tgt}/{encoded}"
            async with session.get(
                req_url,
                headers={"User-Agent": DEFAULT_UA, "Accept": "application/json"},
                proxy=self._request_proxy(req_url, config),
                timeout=self._timeout(config),
            ) as resp:
                data = await self._read_json_response(
                    resp, "Lingva", allow_error_json=True
                )

            if data.get("error"):
                raise TranslationError(str(data["error"]))
            info = data.get("info") or {}
            detected = str(info.get("detectedSource") or "") if isinstance(info, dict) else ""
            return str(data.get("translation") or ""), detected

        return await self._translate_chunked(text, 1000, _send_lingva)

    async def _translate_libretranslate(
        self,
        url: str,
        text: str,
        source_lang: str,
        target_lang: str,
        api_key: str,
        config: dict[str, Any],
        **_: Any,
    ) -> tuple[str, str]:
        req_url = url.rstrip("/")
        if not req_url.endswith("/translate"):
            req_url = f"{req_url}/translate"

        payload: dict[str, Any] = {
            "q": text,
            "source": _map_lang(source_lang, _LIBRE_LANG_MAP),
            "target": _map_lang(target_lang, _LIBRE_LANG_MAP),
            "format": "text",
        }
        if api_key:
            payload["api_key"] = api_key

        session = await self._get_session()
        async with session.post(
            req_url,
            json=payload,
            headers={"User-Agent": DEFAULT_UA, "Accept": "application/json"},
            proxy=self._request_proxy(req_url, config),
            timeout=self._timeout(config),
        ) as resp:
            data = await self._read_json_response(
                resp, "LibreTranslate", allow_error_json=True
            )

        translated = str(data.get("translatedText") or "")
        detected = str((data.get("detectedLanguage") or {}).get("language") or "")
        return translated, detected

    async def _translate_deeplx(
        self,
        url: str,
        text: str,
        source_lang: str,
        target_lang: str,
        api_key: str,
        config: dict[str, Any],
        **_: Any,
    ) -> tuple[str, str]:
        req_url = url.rstrip("/")
        if not req_url.endswith("/translate"):
            req_url = f"{req_url}/translate"

        tgt = _map_lang(target_lang, _DEEPLX_LANG_MAP, target_lang.split("-")[0].upper())
        payload: dict[str, Any] = {
            "text": text,
            "target_lang": tgt,
        }
        if source_lang != "auto":
            payload["source_lang"] = _map_lang(
                source_lang, _DEEPLX_LANG_MAP, source_lang.split("-")[0].upper()
            )
        else:
            payload["source_lang"] = "auto"

        headers = {"User-Agent": DEFAULT_UA, "Accept": "application/json"}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"

        session = await self._get_session()
        async with session.post(
            req_url,
            json=payload,
            headers=headers,
            proxy=self._request_proxy(req_url, config),
            timeout=self._timeout(config),
        ) as resp:
            data = await self._read_json_response(resp, "DeepLX", allow_error_json=True)

        if data.get("code") not in (None, 200):
            raise TranslationError(str(data.get("message") or f"code={data.get('code')}"))
        translated = str(data.get("data") or "")
        if not translated:
            raise TranslationError("DeepLX 未返回译文")
        return translated, str(data.get("source_lang") or "")

    async def _translate_niutrans(
        self,
        url: str,
        text: str,
        source_lang: str,
        target_lang: str,
        api_key: str,
        config: dict[str, Any],
        **_: Any,
    ) -> tuple[str, str]:
        if not api_key:
            raise TranslationError("请先在配置页填写小牛翻译 API Key")

        req_url = url.rstrip("/")
        parsed = urllib.parse.urlparse(req_url)
        if not parsed.path:
            req_url = f"{req_url}/NiuTransServer/translation"

        src = _map_lang(source_lang, _NIUTRANS_LANG_MAP)
        tgt = _map_lang(target_lang, _NIUTRANS_LANG_MAP)
        session = await self._get_session()

        async def _send_niutrans(chunk: str) -> tuple[str, str]:
            payload = {
                "from": src,
                "to": tgt,
                "apikey": api_key,
                "src_text": chunk,
            }
            async with session.post(
                req_url,
                json=payload,
                headers={"User-Agent": DEFAULT_UA, "Accept": "application/json"},
                proxy=self._request_proxy(req_url, config),
                timeout=self._timeout(config),
            ) as resp:
                data = await self._read_json_response(
                    resp, "小牛翻译", allow_error_json=True
                )

            if data.get("error_code"):
                msg = data.get("error_msg") or data.get("error_code")
                raise TranslationError(f"小牛翻译错误 ({data.get('error_code')}): {msg}")
            translated = str(data.get("tgt_text") or "")
            if not translated:
                raise TranslationError("小牛翻译未返回译文")
            detected = str(data.get("from") or "") if source_lang == "auto" else ""
            return translated, detected

        return await self._translate_chunked(text, 1500, _send_niutrans)

    @staticmethod
    def _volc_hmac_sha256(key: bytes, msg: str) -> bytes:
        return hmac.new(key, msg.encode("utf-8"), hashlib.sha256).digest()

    async def _translate_volcengine(
        self,
        url: str,
        text: str,
        source_lang: str,
        target_lang: str,
        api_key: str,
        config: dict[str, Any],
        **_: Any,
    ) -> tuple[str, str]:
        secret_key = str(config.get("volcengine_secret_key") or "").strip()
        if not api_key or not secret_key:
            raise TranslationError("请先在配置页填写火山引擎 AccessKey ID 与 Secret AccessKey")

        parsed = urllib.parse.urlparse(url.rstrip("/"))
        host = parsed.netloc
        path = parsed.path or "/"
        base_url = f"{parsed.scheme}://{host}{path}"
        region = "cn-north-1"
        service = "translate"
        query_params = {"Action": "TranslateText", "Version": "2020-06-01"}
        canonical_query = "&".join(
            f"{urllib.parse.quote(k, safe='-_.~')}={urllib.parse.quote(v, safe='-_.~')}"
            for k, v in sorted(query_params.items())
        )
        tgt = _map_lang(target_lang, _VOLCENGINE_LANG_MAP)
        src = _map_lang(source_lang, _VOLCENGINE_LANG_MAP) if source_lang != "auto" else ""
        session = await self._get_session()

        async def _send_volc(chunk: str) -> tuple[str, str]:
            body_obj: dict[str, Any] = {
                "TargetLanguage": tgt,
                "TextList": [chunk],
            }
            if src:
                body_obj["SourceLanguage"] = src
            body_bytes = json.dumps(body_obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8")

            x_date = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
            short_date = x_date[:8]
            content_type = "application/json"
            payload_hash = hashlib.sha256(body_bytes).hexdigest()
            signed_headers = "content-type;host;x-content-sha256;x-date"
            canonical_headers = (
                f"content-type:{content_type}\n"
                f"host:{host}\n"
                f"x-content-sha256:{payload_hash}\n"
                f"x-date:{x_date}\n"
            )
            canonical_req = "\n".join(
                [
                    "POST",
                    path,
                    canonical_query,
                    canonical_headers,
                    signed_headers,
                    payload_hash,
                ]
            )
            credential_scope = f"{short_date}/{region}/{service}/request"
            string_to_sign = "\n".join(
                [
                    "HMAC-SHA256",
                    x_date,
                    credential_scope,
                    hashlib.sha256(canonical_req.encode("utf-8")).hexdigest(),
                ]
            )
            k_date = self._volc_hmac_sha256(secret_key.encode("utf-8"), short_date)
            k_region = self._volc_hmac_sha256(k_date, region)
            k_service = self._volc_hmac_sha256(k_region, service)
            k_signing = self._volc_hmac_sha256(k_service, "request")
            signature = self._volc_hmac_sha256(k_signing, string_to_sign).hex()

            headers = {
                "Host": host,
                "Content-Type": content_type,
                "X-Date": x_date,
                "X-Content-Sha256": payload_hash,
                "Authorization": (
                    f"HMAC-SHA256 Credential={api_key}/{credential_scope}, "
                    f"SignedHeaders={signed_headers}, Signature={signature}"
                ),
            }
            req_url = f"{base_url}?{canonical_query}"
            async with session.post(
                req_url,
                data=body_bytes,
                headers=headers,
                proxy=self._request_proxy(req_url, config),
                timeout=self._timeout(config),
            ) as resp:
                data = await self._read_json_response(
                    resp, "火山引擎机器翻译", allow_error_json=True
                )

            meta_err = (data.get("ResponseMetadata") or {}).get("Error")
            if isinstance(meta_err, dict) and (meta_err.get("Code") or meta_err.get("Message")):
                raise TranslationError(
                    f"火山引擎错误 ({meta_err.get('Code', '')}): {meta_err.get('Message', '')}"
                )
            items = data.get("TranslationList") or []
            if not items or not isinstance(items[0], dict):
                raise TranslationError("火山引擎未返回译文")
            translated = str(items[0].get("Translation") or "")
            detected = str(items[0].get("DetectedSourceLanguage") or "")
            return translated, detected

        return await self._translate_chunked(text, 1500, _send_volc)

    async def _translate_baidu_fanyi(
        self,
        url: str,
        text: str,
        source_lang: str,
        target_lang: str,
        api_key: str,
        config: dict[str, Any],
        **_: Any,
    ) -> tuple[str, str]:
        app_id = str(config.get("baidu_app_id") or "").strip()
        if not app_id or not api_key:
            raise TranslationError("请先在配置页填写百度翻译 APP ID 与密钥")

        src = _map_lang(source_lang, _BAIDU_LANG_MAP)
        tgt = _map_lang(target_lang, _BAIDU_LANG_MAP)
        session = await self._get_session()

        async def _send_baidu(chunk: str) -> tuple[str, str]:
            salt = str(random.randint(100000, 999999))
            sign = hashlib.md5(f"{app_id}{chunk}{salt}{api_key}".encode("utf-8")).hexdigest()
            form = {
                "q": chunk,
                "from": src,
                "to": tgt,
                "appid": app_id,
                "salt": salt,
                "sign": sign,
            }
            async with session.post(
                url,
                data=form,
                headers={"User-Agent": DEFAULT_UA, "Accept": "application/json"},
                proxy=self._request_proxy(url, config),
                timeout=self._timeout(config),
            ) as resp:
                data = await self._read_json_response(
                    resp, "百度翻译", allow_error_json=True
                )

            if data.get("error_code"):
                raise TranslationError(
                    f"百度翻译错误 ({data.get('error_code')}): {data.get('error_msg', '')}"
                )
            items = data.get("trans_result") or []
            if not items:
                raise TranslationError("百度翻译未返回译文")
            translated = "\n".join(str(item.get("dst") or "") for item in items if isinstance(item, dict))
            detected = str(data.get("from") or "") if source_lang == "auto" else ""
            return translated, detected

        return await self._translate_chunked(text, 1500, _send_baidu)

    @staticmethod
    def _aliyun_quote(val: str) -> str:
        return urllib.parse.quote(val, safe="-_.~")

    async def _translate_aliyun_mt(
        self,
        url: str,
        text: str,
        source_lang: str,
        target_lang: str,
        api_key: str,
        config: dict[str, Any],
        **_: Any,
    ) -> tuple[str, str]:
        access_secret = str(config.get("aliyun_access_secret") or "").strip()
        if not api_key or not access_secret:
            raise TranslationError("请先在配置页填写阿里云 AccessKey ID 与 AccessKey Secret")

        req_url = url.rstrip("/") + "/"
        src = _map_lang(source_lang, _ALIYUN_LANG_MAP)
        tgt = _map_lang(target_lang, _ALIYUN_LANG_MAP)
        session = await self._get_session()

        async def _send_aliyun(chunk: str) -> tuple[str, str]:
            params = {
                "Action": "TranslateGeneral",
                "Version": "2018-10-12",
                "Format": "JSON",
                "FormatType": "text",
                "Scene": "general",
                "SourceLanguage": src,
                "TargetLanguage": tgt,
                "SourceText": chunk,
                "AccessKeyId": api_key,
                "Timestamp": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                "SignatureMethod": "HMAC-SHA1",
                "SignatureVersion": "1.0",
                "SignatureNonce": uuid.uuid4().hex,
            }
            canonical = "&".join(
                f"{self._aliyun_quote(k)}={self._aliyun_quote(v)}"
                for k, v in sorted(params.items())
            )
            string_to_sign = f"POST&%2F&{self._aliyun_quote(canonical)}"
            digest = hmac.new(
                f"{access_secret}&".encode("utf-8"),
                string_to_sign.encode("utf-8"),
                hashlib.sha1,
            ).digest()
            params["Signature"] = base64.b64encode(digest).decode("utf-8")

            async with session.post(
                req_url,
                data=params,
                headers={"User-Agent": DEFAULT_UA, "Accept": "application/json"},
                proxy=self._request_proxy(req_url, config),
                timeout=self._timeout(config),
            ) as resp:
                data = await self._read_json_response(
                    resp, "阿里云机器翻译", allow_error_json=True
                )

            code = str(data.get("Code") or "")
            if code and code != "200":
                raise TranslationError(f"阿里云翻译错误 ({code}): {data.get('Message', '')}")
            translated = str(((data.get("Data") or {}).get("Translated")) or "")
            if not translated:
                raise TranslationError("阿里云机器翻译未返回译文")
            detected = str(((data.get("Data") or {}).get("DetectedLanguage")) or "")
            return translated, detected

        return await self._translate_chunked(text, 1500, _send_aliyun)

    async def _post_openai_chat(
        self,
        *,
        preset: ProviderPreset,
        url: str,
        api_key: str,
        config: dict[str, Any],
        messages: list[dict[str, Any]],
    ) -> str:
        """Send an OpenAI-compatible chat completion request and return cleaned text."""
        req_url = url.rstrip("/")
        if not req_url.endswith("/chat/completions"):
            if re.search(r"/(?:v\d+(?:alpha|beta)?|openai)$", req_url, re.IGNORECASE):
                req_url = f"{req_url}/chat/completions"
            else:
                req_url = f"{req_url}/v1/chat/completions"

        model_key = preset.model_config_key or "openai_model"
        model = str(config.get(model_key) or preset.default_model or "gpt-4o-mini").strip()

        headers = {"Content-Type": "application/json"}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"

        payload = {
            "model": model,
            "temperature": 0.2,
            "messages": messages,
        }

        session = await self._get_session()
        async with session.post(
            req_url,
            json=payload,
            headers=headers,
            proxy=self._request_proxy(req_url, config),
            timeout=self._timeout(config),
        ) as resp:
            data = await self._read_json_response(
                resp, "OpenAI 兼容接口", allow_error_json=True
            )

        content = extract_json_path(data, "choices.0.message.content")
        if isinstance(content, list):
            content = "".join(
                str(part.get("text") or "")
                for part in content
                if isinstance(part, dict)
            )
        if not isinstance(content, str) or not content.strip():
            raise TranslationError("OpenAI 兼容接口未返回有效译文")
        return clean_llm_translation(content)

    async def _translate_openai_compat(
        self,
        preset: ProviderPreset,
        url: str,
        text: str,
        source_lang: str,
        target_lang: str,
        api_key: str,
        config: dict[str, Any],
        dict_mode: bool = False,
        **_: Any,
    ) -> tuple[str, str]:
        custom_prompt = (
            str(config.get("openai_system_prompt") or "").strip()
            if preset.key == "openai_compat"
            else ""
        )
        adv = config.get("advanced") or {}
        use_markdown = bool(adv.get("output_markdown", False))
        system_prompt = build_llm_system_prompt(
            custom_prompt,
            get_lang_label(source_lang),
            get_lang_label(target_lang),
            dict_mode=dict_mode,
            use_markdown=use_markdown,
        )
        out = await self._post_openai_chat(
            preset=preset,
            url=url,
            api_key=api_key,
            config=config,
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": text},
            ],
        )
        return out, ""

    async def _translate_custom_http(
        self,
        url: str,
        text: str,
        source_lang: str,
        target_lang: str,
        api_key: str,
        config: dict[str, Any],
        **_: Any,
    ) -> tuple[str, str]:
        variables = {
            "text": text,
            "source": source_lang,
            "target": target_lang,
            "api_key": api_key,
        }
        req_url = render_url_template(url, variables)
        method = str(config.get("custom_http_method") or "POST").upper()

        headers: dict[str, str] = {"User-Agent": DEFAULT_UA}
        raw_headers = str(config.get("custom_http_headers") or "").strip()
        if raw_headers:
            try:
                parsed_headers = json.loads(raw_headers)
                if not isinstance(parsed_headers, dict):
                    raise TranslationError("自定义请求头必须是 JSON 对象")
                for k, v in parsed_headers.items():
                    headers[str(k)] = str(v).replace("{{api_key}}", api_key)
            except json.JSONDecodeError as exc:
                raise TranslationError("自定义请求头 JSON 格式错误") from exc

        body_data: Any = None
        if method != "GET":
            body_tpl = str(config.get("custom_http_body") or "")
            content_type = next(
                (v for k, v in headers.items() if k.lower() == "content-type"), ""
            ).lower()
            if "application/x-www-form-urlencoded" in content_type:
                body_str = _render_template(
                    body_tpl,
                    variables,
                    urllib.parse.quote_plus,
                )
                body_data = body_str.encode("utf-8")
            else:
                body_data = render_json_template(body_tpl, variables).encode("utf-8")
                if not content_type:
                    headers["Content-Type"] = "application/json"

        session = await self._get_session()
        req_kwargs: dict[str, Any] = {
            "headers": headers,
            "proxy": self._request_proxy(req_url, config),
            "timeout": self._timeout(config),
        }
        if body_data is not None:
            req_kwargs["data"] = body_data

        async with session.request(method, req_url, **req_kwargs) as resp:
            raw = await resp.text(errors="ignore")
            if resp.status not in range(200, 300):
                snippet = sanitize_error_snippet(raw, config, max_len=120)
                detail = f": {snippet}" if snippet else ""
                raise TranslationError(f"HTTP {resp.status}{detail}")

        resp_path = str(config.get("custom_http_response_path") or "").strip()
        if not resp_path:
            return raw, ""

        try:
            payload = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise TranslationError("自定义 API 返回了非 JSON 内容") from exc

        extracted = extract_json_path(payload, resp_path)
        if extracted is None:
            raise TranslationError(f"响应中未找到路径: {resp_path}")
        if isinstance(extracted, list):
            extracted = "".join(str(x) for x in extracted)
        return str(extracted), ""
