"""Shared data models, exceptions, presets, and LLM prompt templates."""

from __future__ import annotations

import re
from dataclasses import dataclass

DEFAULT_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36 Edg/131.0.0.0"
)

DEFAULT_LLM_PROMPT = (
    "You are a professional translator. Translate the user's text into "
    "{target_lang} accurately and naturally, preserving paragraph breaks and "
    "formatting. Output ONLY the translated text without explanations."
)

DEFAULT_LLM_TEXT_PROMPT = (
    f"{DEFAULT_LLM_PROMPT} If the input mixes multiple languages or pairs native "
    "script with romanized lines (such as Japanese Kanji and Romaji addresses), "
    "translate all parts naturally into {target_lang} without leaving romanized "
    "tokens untranslated or partially converted."
)

DEFAULT_LLM_DICT_PROMPT = (
    "你是一位简洁专业的双语词典与翻译助手。用户提供了一个单词或短语，请将其翻译为 {target_lang}。\n"
    "请严格遵守以下排版与语言规范：\n"
    "1. 全文所有标题、标签和说明必须使用中文，严禁出现 Primary translation、Meanings、Examples、Usage 等英文标题。\n"
    "2. 第 1 行：直接给出最核心、最自然的译文（不要给简体中文额外标注汉语拼音）。\n"
    "3. 第 2 行：如有外语读音或音标，标注原词读音（如：发音：英 /.../  美 /.../，或日语假名/罗马音）；若无则省略。\n"
    "4. 词性释义部分标题写「词典释义：」，同一词性的多个义项合并在同一行并用分号「；」隔开，切勿把词性缩写单独占一行（示例：• n. 释义1；释义2）。\n"
    "5. 如有常见搭配或例句，标题写「常见搭配：」或「例句：」，仅保留 1-2 条实用短句（格式：• 原句 — 译文）。\n"
    "6. 若输入为无重音符号的纯 ASCII 单词/短语且源语言为自动检测，默认按英语处理（明显的外来语问候词如 bonjour、gracias、danke 除外）。\n"
    "7. 整体紧凑清晰、无多余空行，不要输出寒暄、免责声明或多余解释。"
)

DEFAULT_LLM_IMAGE_PROMPT = (
    "你是一位专业的多模态 OCR 与翻译专家。请仔细识别图片中的所有可见文字（路牌、菜单、截图、标签、漫画、文档等），"
    "并准确、自然地翻译为 {target_rule}。\n"
    "若用户在发送图片时附带了额外要求或补充指令，请优先按其要求处理。\n"
    "请保持输出简洁整齐、全部使用中文标签（例如「原文」「译文」，不要使用英文标题），不要编造无法辨认的文字。"
)


class TranslationError(Exception):
    """Raised when a translation provider fails or returns invalid data."""


class NoAstrBotProviderError(TranslationError):
    """Raised when AstrBot has no usable built-in LLM provider configured."""


@dataclass(frozen=True)
class ProviderPreset:
    """Metadata describing a built-in translation API preset."""

    key: str
    name: str
    default_url: str
    kind: str
    requires_key: bool = False
    default_sub_engine: str = ""
    default_model: str = ""
    model_config_key: str = ""


@dataclass
class ParsedCommand:
    """Result of parsing a /fy or /翻译 command invocation."""

    action: str  # "translate" | "help" | "status" | "check" | "langs"
    source_lang: str = "auto"
    target_lang: str | None = None
    text: str = ""
    voice: bool = False


@dataclass
class TranslationResult:
    """Normalized response returned by a translation backend."""

    translated_text: str
    provider_key: str
    provider_name: str
    source_lang: str
    target_lang: str
    detected_lang: str = ""
    fallback_used: bool = False
    errors: list[str] | None = None
    dict_entries: list[str] | None = None
    low_confidence_hint: str = ""


@dataclass
class SpeechResult:
    """Synthesized pronunciation audio payload."""

    audio_bytes: bytes
    mime_type: str
    lang: str
    source_name: str


@dataclass
class PresetProbeResult:
    """Connectivity probe result for one built-in preset."""

    key: str
    name: str
    category: str  # "keyless" | "key_required" | "self_hosted" | "builtin_llm"
    status: str  # "ok" | "fail" | "needs_key" | "key_configured" | "self_hosted" | "builtin"
    latency_ms: int = 0
    detail: str = ""


PROVIDER_PRESETS: dict[str, ProviderPreset] = {
    "bing_cn": ProviderPreset(
        key="bing_cn",
        name="Bing 翻译 (国内版)",
        default_url="https://cn.bing.com/ttranslatev3",
        kind="bing",
    ),
    "bing_global": ProviderPreset(
        key="bing_global",
        name="Bing 翻译 (国际版)",
        default_url="https://www.bing.com/ttranslatev3",
        kind="bing",
    ),
    "youdao_web": ProviderPreset(
        key="youdao_web",
        name="有道网页翻译",
        default_url="https://m.youdao.com/translate",
        kind="youdao_web",
    ),
    "mymemory": ProviderPreset(
        key="mymemory",
        name="MyMemory",
        default_url="https://api.mymemory.translated.net/get",
        kind="mymemory",
    ),
    "google_free": ProviderPreset(
        key="google_free",
        name="Google 翻译 (GTX)",
        default_url="https://translate.googleapis.com/translate_a/single",
        kind="google_gtx",
    ),
    "google_clients5": ProviderPreset(
        key="google_clients5",
        name="Google 翻译 (Chrome)",
        default_url="https://clients5.google.com/translate_a/t",
        kind="google_clients5",
    ),
    "mozhi_adminforge": ProviderPreset(
        key="mozhi_adminforge",
        name="Mozhi (AdminForge)",
        default_url="https://mozhi.adminforge.de/api/translate",
        kind="mozhi",
        default_sub_engine="duckduckgo",
    ),
    "mozhi_aryak": ProviderPreset(
        key="mozhi_aryak",
        name="Mozhi (Aryak)",
        default_url="https://mozhi.aryak.me/api/translate",
        kind="mozhi",
        default_sub_engine="yandex",
    ),
    "mozhi_pussthecat": ProviderPreset(
        key="mozhi_pussthecat",
        name="Mozhi (PussTheCat)",
        default_url="https://mozhi.pussthecat.org/api/translate",
        kind="mozhi",
        default_sub_engine="duckduckgo",
    ),
    "lingva_ml": ProviderPreset(
        key="lingva_ml",
        name="Lingva",
        default_url="https://lingva.ml/api/v1",
        kind="lingva",
    ),
    "zhipu_free": ProviderPreset(
        key="zhipu_free",
        name="智谱 AI (免费模型)",
        default_url="https://open.bigmodel.cn/api/paas/v4/chat/completions",
        kind="openai_compat",
        requires_key=True,
        default_model="GLM-4-Flash-250414",
        model_config_key="zhipu_model",
    ),
    "siliconflow_free": ProviderPreset(
        key="siliconflow_free",
        name="硅基流动 (免费模型)",
        default_url="https://api.siliconflow.cn/v1/chat/completions",
        kind="openai_compat",
        requires_key=True,
        default_model="tencent/Hunyuan-MT-7B",
        model_config_key="siliconflow_model",
    ),
    "groq_free": ProviderPreset(
        key="groq_free",
        name="Groq (免费开源模型)",
        default_url="https://api.groq.com/openai/v1/chat/completions",
        kind="openai_compat",
        requires_key=True,
        default_model="openai/gpt-oss-120b",
        model_config_key="groq_model",
    ),
    "niutrans": ProviderPreset(
        key="niutrans",
        name="小牛翻译",
        default_url="https://api.niutrans.com/NiuTransServer/translation",
        kind="niutrans",
        requires_key=True,
    ),
    "volcengine": ProviderPreset(
        key="volcengine",
        name="火山引擎机器翻译",
        default_url="https://translate.volcengineapi.com",
        kind="volcengine",
        requires_key=True,
    ),
    "baidu_fanyi": ProviderPreset(
        key="baidu_fanyi",
        name="百度翻译开放平台",
        default_url="https://fanyi-api.baidu.com/api/trans/vip/translate",
        kind="baidu_fanyi",
        requires_key=True,
    ),
    "aliyun_mt": ProviderPreset(
        key="aliyun_mt",
        name="阿里云机器翻译",
        default_url="https://mt.cn-hangzhou.aliyuncs.com",
        kind="aliyun_mt",
        requires_key=True,
    ),
    "libretranslate": ProviderPreset(
        key="libretranslate",
        name="LibreTranslate",
        default_url="https://libretranslate.com/translate",
        kind="libretranslate",
    ),
    "deeplx": ProviderPreset(
        key="deeplx",
        name="DeepLX",
        default_url="http://127.0.0.1:1188/translate",
        kind="deeplx",
    ),
    "openai_compat": ProviderPreset(
        key="openai_compat",
        name="OpenAI 兼容接口",
        default_url="https://api.openai.com/v1/chat/completions",
        kind="openai_compat",
        default_model="gpt-4o-mini",
        model_config_key="openai_model",
    ),
    "astrbot_llm": ProviderPreset(
        key="astrbot_llm",
        name="AstrBot 内置 LLM",
        default_url="",
        kind="astrbot_llm",
    ),
    "custom_http": ProviderPreset(
        key="custom_http",
        name="自定义 HTTP API",
        default_url="",
        kind="custom_http",
    ),
}


def build_llm_system_prompt(
    custom_prompt: str,
    source_label: str,
    target_label: str,
    *,
    dict_mode: bool = False,
    use_markdown: bool = False,
) -> str:
    """Build LLM system prompt tailored to translation vs dictionary and Markdown mode."""
    cleaned_custom = (custom_prompt or "").strip()
    if cleaned_custom and cleaned_custom != DEFAULT_LLM_PROMPT:
        tpl = cleaned_custom
    elif dict_mode:
        style = (
            "排版格式：使用简洁的 Markdown（标题或词性加粗如 **词典释义**、- **n.** 释义1；释义2，音标与原词例句用行内代码 `...` 包裹）。"
            if use_markdown
            else "排版格式：使用纯文本与圆点前缀「• 」，严禁使用任何 Markdown 语法（不要出现 **、# 或反引号 `）。"
        )
        tpl = f"{DEFAULT_LLM_DICT_PROMPT}\n{style}"
    else:
        tpl = (
            DEFAULT_LLM_TEXT_PROMPT
            if use_markdown
            else f"{DEFAULT_LLM_TEXT_PROMPT} Output plain text without extra Markdown formatting."
        )
    return tpl.replace("{target_lang}", target_label).replace("{source_lang}", source_label)


def format_dict_entries_markdown(entries: list[str]) -> list[str]:
    """Format dictionary entry lines into readable Markdown list items."""
    out: list[str] = []
    for line in entries:
        if line.startswith("• "):
            body = line[2:].strip()
            match = re.match(r"^([A-Za-z]+\.|\[[^\]]+\]|【[^】]+】|释义)\s+([\s\S]+)$", body)
            if match:
                out.append(f"- **{match.group(1)}** {match.group(2)}")
            else:
                out.append(f"- {body}")
        elif line.startswith("常见搭配："):
            rest = line[len("常见搭配：") :].strip()
            rest = re.sub(
                r"([A-Za-z][A-Za-z0-9' -]*[A-Za-z0-9])\s*\(([^)]+)\)",
                r"`\1` (\2)",
                rest,
            )
            out.append(f"- **常见搭配**：{rest}")
        elif line.startswith(("例句：", "词典释义：", "发音：")):
            label, rest = line.split("：", 1)
            rest = rest.strip()
            if label == "发音":
                rest = re.sub(r"/([^/\n]+)/", r"`/\1/`", rest)
            out.append(f"- **{label}**：{rest}" if rest else f"**{label}**")
        elif re.search(r"/[^/\s][^/\n]{0,36}/", line):
            formatted = re.sub(r"/([^/\n]+)/", r"`/\1/`", line)
            out.append(f"- **发音**：{formatted}")
        else:
            out.append(f"- {line}")
    return out
