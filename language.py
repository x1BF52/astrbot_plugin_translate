"""Language maps, script detection, command argument parser, and text/speech helpers."""

from __future__ import annotations

import functools
import re
import unicodedata
from collections.abc import Sequence
from typing import Any

from .models import DEFAULT_LLM_IMAGE_PROMPT, ParsedCommand, TranslationResult

LANG_LABELS: dict[str, str] = {
    "auto": "自动检测",
    "zh-CN": "简体中文",
    "zh-TW": "繁体中文",
    "en": "英语",
    "ja": "日语",
    "ko": "韩语",
    "fr": "法语",
    "de": "德语",
    "es": "西班牙语",
    "ru": "俄语",
    "it": "意大利语",
    "pt": "葡萄牙语",
    "ar": "阿拉伯语",
    "th": "泰语",
    "vi": "越南语",
    "id": "印尼语",
    "nl": "荷兰语",
    "pl": "波兰语",
    "tr": "土耳其语",
    "uk": "乌克兰语",
    "he": "希伯来语",
    "hi": "印地语",
    "ms": "马来语",
    "sv": "瑞典语",
    "da": "丹麦语",
    "fi": "芬兰语",
    "no": "挪威语",
    "cs": "捷克语",
    "el": "希腊语",
    "hu": "匈牙利语",
    "ro": "罗马尼亚语",
}

LANG_ALIASES: dict[str, str] = {
    "auto": "auto",
    "auto-detect": "auto",
    "自动": "auto",
    "zh": "zh-CN",
    "zh-cn": "zh-CN",
    "zh_cn": "zh-CN",
    "zh-hans": "zh-CN",
    "zh_hans": "zh-CN",
    "zh-chs": "zh-CN",
    "chs": "zh-CN",
    "cn": "zh-CN",
    "zho": "zh-CN",
    "cmn": "zh-CN",
    "chinese": "zh-CN",
    "simplified": "zh-CN",
    "中文": "zh-CN",
    "简体": "zh-CN",
    "簡體": "zh-CN",
    "简体中文": "zh-CN",
    "簡體中文": "zh-CN",
    "简中": "zh-CN",
    "簡中": "zh-CN",
    "中": "zh-CN",
    "简": "zh-CN",
    "簡": "zh-CN",
    "汉": "zh-CN",
    "漢": "zh-CN",
    "汉语": "zh-CN",
    "漢語": "zh-CN",
    "汉文": "zh-CN",
    "普通话": "zh-CN",
    "国语": "zh-CN",
    "國語": "zh-CN",
    "zh-tw": "zh-TW",
    "zh_tw": "zh-TW",
    "zh-hk": "zh-TW",
    "zh_hk": "zh-TW",
    "zh-hant": "zh-TW",
    "zh_hant": "zh-TW",
    "zh-cht": "zh-TW",
    "cht": "zh-TW",
    "zt": "zh-TW",
    "tw": "zh-TW",
    "hk": "zh-TW",
    "traditional": "zh-TW",
    "繁": "zh-TW",
    "繁中": "zh-TW",
    "繁文": "zh-TW",
    "繁体": "zh-TW",
    "繁體": "zh-TW",
    "繁体中文": "zh-TW",
    "繁體中文": "zh-TW",
    "正体": "zh-TW",
    "正體": "zh-TW",
    "正体中文": "zh-TW",
    "正體中文": "zh-TW",
    "en": "en",
    "en-us": "en",
    "en-gb": "en",
    "eng": "en",
    "english": "en",
    "英": "en",
    "英文": "en",
    "英语": "en",
    "英語": "en",
    "ja": "ja",
    "jp": "ja",
    "jpn": "ja",
    "japanese": "ja",
    "日": "ja",
    "日文": "ja",
    "日语": "ja",
    "日語": "ja",
    "日本语": "ja",
    "日本語": "ja",
    "ko": "ko",
    "kr": "ko",
    "kor": "ko",
    "korean": "ko",
    "韩": "ko",
    "韓": "ko",
    "韩文": "ko",
    "韓文": "ko",
    "韩语": "ko",
    "韓語": "ko",
    "朝鲜语": "ko",
    "朝鮮語": "ko",
    "fr": "fr",
    "fra": "fr",
    "fre": "fr",
    "french": "fr",
    "法": "fr",
    "法文": "fr",
    "法语": "fr",
    "法語": "fr",
    "de": "de",
    "deu": "de",
    "ger": "de",
    "german": "de",
    "德": "de",
    "德文": "de",
    "德语": "de",
    "德語": "de",
    "es": "es",
    "sp": "es",
    "spa": "es",
    "spanish": "es",
    "西": "es",
    "西语": "es",
    "西文": "es",
    "西班牙语": "es",
    "西班牙文": "es",
    "ru": "ru",
    "rus": "ru",
    "russian": "ru",
    "俄": "ru",
    "俄文": "ru",
    "俄语": "ru",
    "it": "it",
    "ita": "it",
    "italian": "it",
    "意": "it",
    "意语": "it",
    "意文": "it",
    "意大利语": "it",
    "意大利文": "it",
    "pt": "pt",
    "pt-br": "pt",
    "pt-pt": "pt",
    "por": "pt",
    "portuguese": "pt",
    "葡": "pt",
    "葡语": "pt",
    "葡文": "pt",
    "葡萄牙语": "pt",
    "葡萄牙文": "pt",
    "ar": "ar",
    "ara": "ar",
    "arabic": "ar",
    "阿": "ar",
    "阿语": "ar",
    "阿拉伯语": "ar",
    "阿拉伯文": "ar",
    "th": "th",
    "tha": "th",
    "thai": "th",
    "泰": "th",
    "泰文": "th",
    "泰语": "th",
    "vi": "vi",
    "vie": "vi",
    "vietnamese": "vi",
    "越": "vi",
    "越语": "vi",
    "越南语": "vi",
    "越南文": "vi",
    "id": "id",
    "ind": "id",
    "indonesian": "id",
    "印尼语": "id",
    "印尼文": "id",
    "nl": "nl",
    "nld": "nl",
    "dut": "nl",
    "dutch": "nl",
    "荷兰语": "nl",
    "荷兰文": "nl",
    "pl": "pl",
    "pol": "pl",
    "polish": "pl",
    "波兰语": "pl",
    "波兰文": "pl",
    "tr": "tr",
    "tur": "tr",
    "turkish": "tr",
    "土耳其语": "tr",
    "土耳其文": "tr",
    "uk": "uk",
    "ukr": "uk",
    "ukrainian": "uk",
    "乌克兰语": "uk",
    "乌克兰文": "uk",
    "he": "he",
    "iw": "he",
    "heb": "he",
    "hebrew": "he",
    "希伯来语": "he",
    "希伯来文": "he",
    "hi": "hi",
    "hin": "hi",
    "hindi": "hi",
    "印地语": "hi",
    "印地文": "hi",
    "ms": "ms",
    "msa": "ms",
    "may": "ms",
    "malay": "ms",
    "马来语": "ms",
    "马来文": "ms",
    "sv": "sv",
    "swe": "sv",
    "swedish": "sv",
    "瑞典语": "sv",
    "瑞典文": "sv",
    "da": "da",
    "dan": "da",
    "danish": "da",
    "丹麦语": "da",
    "丹麦文": "da",
    "fi": "fi",
    "fin": "fi",
    "finnish": "fi",
    "芬兰语": "fi",
    "芬兰文": "fi",
    "no": "no",
    "nb": "no",
    "nn": "no",
    "nob": "no",
    "nor": "no",
    "norwegian": "no",
    "挪威语": "no",
    "挪威文": "no",
    "cs": "cs",
    "ces": "cs",
    "cze": "cs",
    "czech": "cs",
    "捷克语": "cs",
    "捷克文": "cs",
    "el": "el",
    "ell": "el",
    "gre": "el",
    "greek": "el",
    "希腊语": "el",
    "希腊文": "el",
    "hu": "hu",
    "hun": "hu",
    "hungarian": "hu",
    "匈牙利语": "hu",
    "匈牙利文": "hu",
    "ro": "ro",
    "ron": "ro",
    "rom": "ro",
    "romanian": "ro",
    "罗马尼亚语": "ro",
    "罗马尼亚文": "ro",
}

_EXTRA_DETECTED_LABELS: dict[str, str] = {
    "yue": "粤语",
    "lzh": "文言文",
    "wyw": "文言文",
    "fil": "菲律宾语",
    "tl": "菲律宾语",
    "la": "拉丁语",
    "bg": "保加利亚语",
    "bul": "保加利亚语",
    "et": "爱沙尼亚语",
    "est": "爱沙尼亚语",
    "sl": "斯洛文尼亚语",
    "slo": "斯洛文尼亚语",
    "sk": "斯洛伐克语",
    "hr": "克罗地亚语",
    "sr": "塞尔维亚语",
    "fa": "波斯语",
    "ur": "乌尔都语",
    "bn": "孟加拉语",
    "ta": "泰米尔语",
}

# Unambiguous language names, hyphenated tags, and non-English-word ISO codes allowed
# directly as the first space-separated token (even before pure ASCII text).
_UNAMBIGUOUS_PREFIX_CODES = {
    "zh",
    "zh-cn",
    "zh-tw",
    "zh-hk",
    "zh-hans",
    "zh-hant",
    "zh_cn",
    "zh_tw",
    "zh_hk",
    "zh_hans",
    "zh_hant",
    "chs",
    "cht",
    "cn",
    "tw",
    "hk",
    "zho",
    "cmn",
    "en-us",
    "en-gb",
    "pt-br",
    "pt-pt",
    "ja",
    "jp",
    "jpn",
    "kr",
    "kor",
    "eng",
    "fra",
    "fre",
    "deu",
    "ger",
    "spa",
    "ru",
    "rus",
    "ita",
    "por",
    "ara",
    "tha",
    "vie",
    "ind",
    "nld",
    "dut",
    "pol",
    "tur",
    "ukr",
    "heb",
    "hin",
    "msa",
    "swe",
    "dan",
    "fin",
    "nor",
    "ces",
    "cze",
    "ell",
    "gre",
    "hun",
    "ron",
    "rom",
    "chinese",
    "simplified",
    "traditional",
    "english",
    "japanese",
    "korean",
    "french",
    "german",
    "spanish",
    "russian",
    "italian",
    "portuguese",
    "arabic",
    "thai",
    "vietnamese",
    "indonesian",
    "dutch",
    "polish",
    "turkish",
    "ukrainian",
    "hebrew",
    "hindi",
    "malay",
    "swedish",
    "danish",
    "finnish",
    "norwegian",
    "czech",
    "greek",
    "hungarian",
    "romanian",
    "中文",
    "简体",
    "簡體",
    "简体中文",
    "簡體中文",
    "简中",
    "簡中",
    "汉语",
    "漢語",
    "汉文",
    "普通话",
    "国语",
    "國語",
    "繁中",
    "繁文",
    "繁体",
    "繁體",
    "繁体中文",
    "繁體中文",
    "正体",
    "正體",
    "正体中文",
    "正體中文",
    "英文",
    "英语",
    "英語",
    "日文",
    "日语",
    "日語",
    "日本语",
    "日本語",
    "韩文",
    "韓文",
    "韩语",
    "韓語",
    "朝鲜语",
    "朝鮮語",
    "法文",
    "法语",
    "法語",
    "德文",
    "德语",
    "德語",
    "西语",
    "西文",
    "西班牙语",
    "西班牙文",
    "俄文",
    "俄语",
    "意语",
    "意文",
    "意大利语",
    "意大利文",
    "葡语",
    "葡文",
    "葡萄牙语",
    "葡萄牙文",
    "阿语",
    "阿拉伯语",
    "阿拉伯文",
    "泰文",
    "泰语",
    "越语",
    "越南语",
    "越南文",
    "印尼语",
    "印尼文",
    "荷兰语",
    "荷兰文",
    "波兰语",
    "波兰文",
    "土耳其语",
    "土耳其文",
    "乌克兰语",
    "乌克兰文",
    "希伯来语",
    "希伯来文",
    "印地语",
    "印地文",
    "马来语",
    "马来文",
    "瑞典语",
    "瑞典文",
    "丹麦语",
    "丹麦文",
    "芬兰语",
    "芬兰文",
    "挪威语",
    "挪威文",
    "捷克语",
    "捷克文",
    "希腊语",
    "希腊文",
    "匈牙利语",
    "匈牙利文",
    "罗马尼亚语",
    "罗马尼亚文",
}
# Short 2-letter codes allowed before non-ASCII text only (excludes everyday English
# chat words/abbreviations like hi/no/it/he/id/de/da/es/uk/cs/pt/ms/ar/el to prevent
# hijacking messages such as "hi 大家好", "no 我不去", "it 很好看", "IT 支持").
_SAFE_SHORT_WITH_NON_ASCII = {
    "zh",
    "en",
    "ja",
    "jp",
    "ko",
    "kr",
    "fr",
    "ru",
    "th",
    "vi",
    "nl",
    "pl",
    "tr",
    "sv",
    "fi",
    "hu",
    "ro",
    "sp",
    "iw",
    "nb",
    "nn",
}
# Ambiguous 2-letter codes that frequently appear before ':' in everyday/technical text
# (e.g., "ID: 12345", "id: 12345", "it: support", "Hi: how are you", "no: 5").
_AMBIGUOUS_COLON_CODES = {"id", "it", "no", "hi", "he", "ms", "ar", "da", "de", "es", "uk", "cs", "pt"}

_BING_LANG_MAP = {
    "auto": "auto-detect",
    "zh-CN": "zh-Hans",
    "zh-TW": "zh-Hant",
    "no": "nb",
}

_MOZHI_LANG_MAP = {
    "zh-CN": "zh",
    "zh-TW": "zh-TW",
}

_LINGVA_LANG_MAP = {
    "zh-CN": "zh",
    "zh-TW": "zh_HANT",
}

_LIBRE_LANG_MAP = {
    "zh-CN": "zh",
    "zh-TW": "zt",
}

_DEEPLX_LANG_MAP = {
    "zh-CN": "ZH",
    "zh-TW": "ZH-HANT",
}

_YOUDAO_ZH_PREFIX = {
    "zh-CN": "ZH_CN",
    "zh-TW": "ZH_CN",
    "en": "EN",
    "ja": "JA",
    "ko": "KR",
    "fr": "FR",
    "ru": "RU",
    "es": "SP",
}

_NIUTRANS_LANG_MAP = {
    "zh-CN": "zh",
    "zh-TW": "cht",
}

_VOLCENGINE_LANG_MAP = {
    "zh-CN": "zh",
    "zh-TW": "zh-Hant",
}

_BAIDU_LANG_MAP = {
    "zh-CN": "zh",
    "zh-TW": "cht",
    "ja": "jp",
    "ko": "kor",
    "fr": "fra",
    "es": "spa",
    "ar": "ara",
    "vi": "vie",
    "ro": "rom",
    "da": "dan",
    "fi": "fin",
    "sv": "swe",
    "ms": "may",
    "no": "nor",
    "he": "heb",
    "uk": "ukr",
}

_ALIYUN_LANG_MAP = {
    "zh-CN": "zh",
    "zh-TW": "zh-tw",
}

_BING_POS_LABELS = {
    "NOUN": "n.",
    "VERB": "v.",
    "ADJ": "adj.",
    "ADV": "adv.",
    "PREP": "prep.",
    "CONJ": "conj.",
    "PRON": "pron.",
    "INTJ": "intj.",
    "DET": "det.",
    "OTHER": "释义",
}

_BING_TTS_VOICES: dict[str, tuple[str, str, str]] = {
    "zh-CN": ("zh-CN", "Female", "zh-CN-XiaoxiaoNeural"),
    "zh-TW": ("zh-TW", "Female", "zh-TW-HsiaoChenNeural"),
    "en": ("en-US", "Female", "en-US-AriaNeural"),
    "ja": ("ja-JP", "Female", "ja-JP-NanamiNeural"),
    "ko": ("ko-KR", "Female", "ko-KR-SunHiNeural"),
    "fr": ("fr-FR", "Female", "fr-FR-DeniseNeural"),
    "de": ("de-DE", "Female", "de-DE-KatjaNeural"),
    "es": ("es-ES", "Female", "es-ES-ElviraNeural"),
    "ru": ("ru-RU", "Female", "ru-RU-DariyaNeural"),
    "pt": ("pt-BR", "Female", "pt-BR-FranciscaNeural"),
    "it": ("it-IT", "Male", "it-IT-DiegoNeural"),
    "ar": ("ar-SA", "Male", "ar-SA-HamedNeural"),
    "th": ("th-TH", "Male", "th-TH-NiwatNeural"),
    "vi": ("vi-VN", "Male", "vi-VN-NamMinhNeural"),
    "id": ("id-ID", "Male", "id-ID-ArdiNeural"),
    "nl": ("nl-NL", "Female", "nl-NL-ColetteNeural"),
    "pl": ("pl-PL", "Female", "pl-PL-ZofiaNeural"),
    "tr": ("tr-TR", "Female", "tr-TR-EmelNeural"),
    "uk": ("uk-UA", "Female", "uk-UA-PolinaNeural"),
    "he": ("he-IL", "Male", "he-IL-AvriNeural"),
    "hi": ("hi-IN", "Female", "hi-IN-SwaraNeural"),
    "ms": ("ms-MY", "Male", "ms-MY-OsmanNeural"),
    "sv": ("sv-SE", "Female", "sv-SE-SofieNeural"),
    "da": ("da-DK", "Female", "da-DK-ChristelNeural"),
    "fi": ("fi-FI", "Female", "fi-FI-NooraNeural"),
    "no": ("nb-NO", "Female", "nb-NO-PernilleNeural"),
    "cs": ("cs-CZ", "Male", "cs-CZ-AntoninNeural"),
    "el": ("el-GR", "Male", "el-GR-NestorasNeural"),
    "hu": ("hu-HU", "Male", "hu-HU-TamasNeural"),
    "ro": ("ro-RO", "Male", "ro-RO-EmilNeural"),
}

_YOUDAO_TTS_LANG_MAP: dict[str, dict[str, str]] = {
    "en": {"type": "2"},
    "ja": {"le": "jap"},
    "ko": {"le": "ko"},
    "fr": {"le": "fr"},
    "de": {"le": "de"},
    "es": {"le": "es"},
    "ru": {"le": "ru"},
    "zh-CN": {"le": "zh"},
    "zh-TW": {"le": "zh"},
}

_GOOGLE_TTS_LANG_MAP: dict[str, str] = {
    "zh-CN": "zh-CN",
    "zh-TW": "zh-TW",
    "he": "iw",
}


_BCP47_SUBTAG_PATTERN = re.compile(r"^(?:[a-z]{2,4}|[0-9]{3})(?:-(?:[a-z]{2,4}|[0-9]{3}))*$")


def normalize_lang(raw: str | None, allow_auto: bool = True) -> str | None:
    """Normalize a user-supplied language code or Chinese/English name into canonical form."""
    if not raw:
        return None
    key = raw.strip().lower()
    canonical = LANG_ALIASES.get(key)
    if canonical is None and ("_" in key or "-" in key):
        normalized_sep = key.replace("_", "-")
        canonical = LANG_ALIASES.get(normalized_sep)
        if canonical is None and _BCP47_SUBTAG_PATTERN.fullmatch(normalized_sep):
            head, tail = normalized_sep.split("-", 1)
            if head and head != "zh":
                canonical = LANG_ALIASES.get(head)
            elif head == "zh":
                tail_parts = set(tail.split("-"))
                if tail_parts & {"hant", "tw", "hk", "mo", "cht"}:
                    canonical = "zh-TW"
                elif tail_parts & {"hans", "cn", "sg", "chs"}:
                    canonical = "zh-CN"
    if canonical == "auto" and not allow_auto:
        return None
    return canonical


def get_lang_label(code: str) -> str:
    """Return a human-readable Chinese label for a canonical language code."""
    if not code:
        return "未知"
    if code == "image":
        return "图片识别"
    if code == "auto_zh_en":
        return "智能中英互译"
    if "+" in code:
        parts = [get_lang_label(part) for part in code.split("+") if part.strip()]
        deduped = list(dict.fromkeys(parts))
        return "、".join(deduped) if deduped else "未知"
    low = code.strip().lower()
    if low in _EXTRA_DETECTED_LABELS:
        return _EXTRA_DETECTED_LABELS[low]
    canonical = normalize_lang(code, allow_auto=True) or code
    return LANG_LABELS.get(canonical, code)


_JA_KANA_PATTERN = re.compile(r"[\u3041-\u3096\u30a1-\u30fa]")
_KAOMOJI_PATTERN = re.compile(
    r"[\(（](?=[^()\n（）\u3041-\u3096\u30a1-\u30fa\u4e00-\u9fff]*[^A-Za-z0-9\u3041-\u3096\u30a1-\u30fa\u4e00-\u9fff\s])[^()\n（）\u3041-\u3096\u30a1-\u30fa\u4e00-\u9fff]{1,16}[\)）][\u30ce\uff89]?"
)
_KO_HANGUL_PATTERN = re.compile(r"[\uac00-\ud7af\u1100-\u11ff\u3130-\u318f]")
_HAN_PATTERN = re.compile(r"[\u4e00-\u9fff]")
_CYRILLIC_PATTERN = re.compile(r"[\u0400-\u04ff]")
_UK_CYRILLIC_PATTERN = re.compile(r"[іїєґІЇЄҐ]")
_ARABIC_PATTERN = re.compile(r"[\u0600-\u06ff]")
_HEBREW_PATTERN = re.compile(r"[\u0590-\u05ff]")
_DEVANAGARI_PATTERN = re.compile(r"[\u0900-\u097f]")
_THAI_PATTERN = re.compile(r"[\u0e00-\u0e7f]")
_GREEK_PATTERN = re.compile(r"[\u0370-\u03ff]")
_LATIN_PATTERN = re.compile(r"[A-Za-z\u00c0-\u024f\u1e00-\u1eff]")
_LATIN_WORD_PATTERN = re.compile(r"[A-Za-z\u00c0-\u024f\u1e00-\u1eff]+")
# Strictly Japanese Shinjitai characters not used in standard Simplified or Traditional Chinese.
_JA_SHINJITAI_PATTERN = re.compile(
    r"[県駅気庁図広桜沢渋売乗変伝仮価薬観読続仏検営関栄転発経済総鉄銭円訳験険厳権勧歓対専悪圧囲応懐絵拡覚楽帰戯犠拠挙郷駆勲渓蛍軽継鶏撃倹剣鉱黒砕斎剤雑歯児実収従獣縦粛処奨焼証剰壌嬢畳譲醸酔穂髄瀬斉摂戦繊騒増臓蔵帯滝択単弾遅鋳徴聴逓闘徳縄弐悩脳覇廃拝髪抜払辺舗歩豊毎満麺黙戻揺様謡頼覧竜両猟緑涙霊齢暦歴錬労録]"
)
# Strictly Simplified Chinese characters absent from BOTH Traditional Chinese and Japanese Joyo Kanji.
_ZH_SIMPLIFIED_ONLY_PATTERN = re.compile(
    r"[这们为说时发个动过对还让给么吗从进现开关车长门问间马鸟鱼龙风电飞书习买红绿蓝银钱铁钟产经务实华听见认识记试话语词译读网络页题错误码软设备机场欢乐爱兴东两几办边运连选择饭馆苹头脸觉总结级约组织线练统继续维编辑联观视频图标则处类满离难单简复杂报纸闻谁呗别帮饿谢请样块]"
)
# Modern Chinese colloquial/grammatical characters shared by Simplified & Traditional Chinese,
# absent from modern Japanese Joyo Kanji.
_ZH_COLLOQUIAL_SHARED_PATTERN = re.compile(r"[你您咱啥咋哪怎呢吧啊哦嗯哈啦呀哇嘛很她它找聊]")
# Strictly Traditional Chinese characters distinct from both Simplified Chinese and modern Japanese Joyo Kanji.
_ZH_TRADITIONAL_ONLY_PATTERN = re.compile(
    r"[這們說發對讓麼嗎從關綠錢鐵產經實體國學點圖廣樂歡臺灣區號當會來寫裡處邊與萬雙傳變讀賣總濟譯驗險權專應覺歸輕戰單滿樣兩靈歷勞錄氣廳觀續檢營榮轉縣驛櫻澤藥價惡壓圍繪擴團聲數條狀禮寶燈黨獨醫舊蟲晝斷盡證聽腦廢髮豐麵賴覽淚齡曆雜齒兒獸縱燒疊彈遲鬥繩惱]"
)
# Traditional forms corresponding to Simplified Chinese (used ONLY after text is confirmed Chinese,
# so shared-with-Japanese Traditional forms like 開/問/東/愛 properly classify Traditional Chinese).
_ZH_TRAD_VS_SIMP_PATTERN = re.compile(
    r"[個這們為說時發動過對還讓給麼嗎從進現開關車長門問間馬鳥魚龍風電飛書習買紅綠藍銀錢鐵鐘產經務實華聽見認識記試話語詞譯讀網絡頁題錯誤碼軟設備機場歡樂愛興東兩幾辦邊運連選擇飯館蘋頭臉覺總結級約組織線練統繼續維編輯聯觀視頻圖標準則處類滿離難單簡複雜報紙聞誰唄別幫餓謝請樣塊幹]"
)
# Vietnamese-exclusive letters/tone-marked vowels (excludes bare 'ă' shared with Romanian).
_VI_STRONG_PATTERN = re.compile(
    r"[đĐơƠưƯạẠảẢấẤầẦẩẨẫẪậẬắẮằẰẳẲẵẴặẶẹẸẻẺẽẼếẾềỀểỂễỄệỆỉỈịỊọỌỏỎốỐồỒổỔỗỖộỘớỚờỜởỞỡỠợỢụỤủỦứỨừỪửỬữỮựỰỳỲỵỴỷỶỹỸ]"
)
_TR_STRONG_PATTERN = re.compile(r"[ğĞşŞıİ]")
_PL_STRONG_PATTERN = re.compile(r"[łŁąĄęĘśŚźŹżŻćĆńŃ]")
_CS_STRONG_PATTERN = re.compile(r"[ěĚřŘůŮčČšŠžŽ]")
_HU_STRONG_PATTERN = re.compile(r"[őŐűŰ]")
_RO_STRONG_PATTERN = re.compile(r"[șȘțȚţŢăĂ]")
_DE_STRONG_PATTERN = re.compile(r"[ß]")
_DE_UMLAUT_PATTERN = re.compile(r"[äöüÄÖÜ]")
_ES_STRONG_PATTERN = re.compile(r"[ñÑ¿¡]")
_PT_STRONG_PATTERN = re.compile(r"[ãõÃÕ]")
_PT_WORD_PATTERN = re.compile(
    r"\b(?:você|vocês|estão|não|olá|obrigado|obrigada|também|então|porém)\b",
    flags=re.IGNORECASE,
)
_TR_WORD_PATTERN = re.compile(
    r"\b(?:merhaba|teşekkür|teşekkürler|türkçe|günaydın|nasılsın)\b",
    flags=re.IGNORECASE,
)
_HU_WORD_PATTERN = re.compile(
    r"\b(?:köszönöm|szépen|szia|viszlát|kérem)\b",
    flags=re.IGNORECASE,
)
_SV_WORD_PATTERN = re.compile(
    r"\b(?:hej|tack|världen|äpple|malmö|god\s+morgon)\b",
    flags=re.IGNORECASE,
)
# Excludes lone 'é'/'à' which overlap heavily with Spanish, Portuguese, and Italian.
_FR_STRONG_PATTERN = re.compile(r"[œŒèêëâîôûùÈÊËÂÎÔÛÙ]")
_FR_CEDILLA_PATTERN = re.compile(r"[çÇ]")
_NORDIC_NO_PATTERN = re.compile(r"[øØæÆ]")
_NORDIC_SV_PATTERN = re.compile(r"[åÅ]")
_LATIN_OVERLAP_ACCENT_PATTERN = re.compile(r"[éáíóúàìòÉÁÍÓÚÀÌÒ]")
_UNAMBIGUOUS_GREETING_LANG: dict[str, str] = {
    "bonjour": "fr",
    "bonsoir": "fr",
    "merci": "fr",
    "salut": "fr",
    "au revoir": "fr",
    "danke": "de",
    "guten tag": "de",
    "hola": "es",
    "gracias": "es",
    "adios": "es",
    "ciao": "it",
    "grazie": "it",
    "prego": "it",
    "obrigado": "pt",
    "obrigada": "pt",
    "merhaba": "tr",
    "köszönöm": "hu",
}
DEFAULT_VOICE_FLAGS: tuple[str, ...] = ("-v", "--voice", "--tts", "--say")
_VOICE_FLAG_PATTERN = re.compile(
    r"^(?:--say|--tts|--voice|-v)(?:$|[\s\r\n]+([\s\S]*))$",
    flags=re.IGNORECASE,
)
_TRAILING_VOICE_FLAG_PATTERN = re.compile(
    r"^([\s\S]*?)[\s\r\n]+(?:--say|--tts|--voice|-v)$",
    flags=re.IGNORECASE,
)


@functools.lru_cache(maxsize=64)
def _compile_voice_patterns(
    flags: tuple[str, ...],
) -> tuple[re.Pattern[str], re.Pattern[str]]:
    ordered = sorted(flags, key=len, reverse=True)
    lead_branches = [
        f"{re.escape(f)}\\s*"
        if f[-1] in {":", "："}
        else f"{re.escape(f)}(?:$|[\\s\\r\\n]+)"
        for f in ordered
    ]
    trail_alts = "|".join(re.escape(f) for f in ordered)
    lead_re = re.compile(rf"^(?:{'|'.join(lead_branches)})([\s\S]*)$", flags=re.IGNORECASE)
    trail_re = re.compile(rf"^([\s\S]*?)[\s\r\n]+(?:{trail_alts})$", flags=re.IGNORECASE)
    return lead_re, trail_re


def _is_cjk_dominant(cjk_count: int, latin_count: int, latin_word_count: int) -> bool:
    """Decide whether CJK characters form the primary language over mixed Latin tokens."""
    if cjk_count <= 0:
        return False
    if latin_count == 0:
        return True
    if cjk_count * 2 >= latin_count:
        return True
    # Chinese/Japanese phrases containing technical English identifiers (e.g. "Python 代码", "请修复 TypeError bug")
    return cjk_count >= 2 and cjk_count > latin_word_count


def _has_japanese_marker(
    text: str,
    han_count: int,
    latin_count: int,
    latin_word_count: int,
    kana_count: int,
    zh_strong_count: int = 0,
) -> bool:
    """Detect Japanese via Kana, Kanji-only Shinjitai, or postal mark 〒 while ignoring lone kaomoji."""
    if kana_count > 0:
        # Ignore a lone stray katakana/hiragana (e.g. kaomoji "(・ω・)ノ") inside strong Chinese/English text
        if kana_count == 1 and (zh_strong_count >= 2 or (han_count == 0 and latin_word_count >= 3)):
            return False
        if _is_cjk_dominant(kana_count + han_count, latin_count, latin_word_count):
            return True
    if han_count <= 0:
        return False
    has_shinjitai_or_postal = bool(_JA_SHINJITAI_PATTERN.search(text) or "〒" in text)
    if not has_shinjitai_or_postal:
        return False
    # If text clearly has more Chinese-specific chars than Japanese Shinjitai (and no 〒), prefer Chinese
    if "〒" not in text and zh_strong_count > len(_JA_SHINJITAI_PATTERN.findall(text)):
        return False
    return _is_cjk_dominant(han_count, latin_count, latin_word_count)


def detect_script_lang_with_confidence(text: str) -> tuple[str, str]:
    """Detect primary script language with confidence ('high' or 'low').

    Pure shared CJK Kanji/Hanzi (no Kana, no Shinjitai, no Chinese-exclusive chars)
    and plain ASCII / overlapping-accent Latin return 'low' confidence so callers
    can warn users to lock the source language explicitly when needed.
    """
    if not text:
        return "en", "low"
    text = unicodedata.normalize("NFC", text)

    cleaned_for_script = _KAOMOJI_PATTERN.sub(" ", text)
    kana_count = len(_JA_KANA_PATTERN.findall(cleaned_for_script))
    hangul_count = len(_KO_HANGUL_PATTERN.findall(cleaned_for_script))
    han_count = len(_HAN_PATTERN.findall(cleaned_for_script))
    cyrillic_count = len(_CYRILLIC_PATTERN.findall(cleaned_for_script))
    arabic_count = len(_ARABIC_PATTERN.findall(cleaned_for_script))
    hebrew_count = len(_HEBREW_PATTERN.findall(cleaned_for_script))
    devanagari_count = len(_DEVANAGARI_PATTERN.findall(cleaned_for_script))
    thai_count = len(_THAI_PATTERN.findall(cleaned_for_script))
    greek_count = len(_GREEK_PATTERN.findall(cleaned_for_script))
    latin_count = len(_LATIN_PATTERN.findall(cleaned_for_script))
    latin_word_count = len(_LATIN_WORD_PATTERN.findall(cleaned_for_script))

    zh_simp_count = len(_ZH_SIMPLIFIED_ONLY_PATTERN.findall(text))
    zh_trad_count = len(_ZH_TRADITIONAL_ONLY_PATTERN.findall(text))
    zh_colloq_count = len(_ZH_COLLOQUIAL_SHARED_PATTERN.findall(text))
    zh_strong_count = zh_simp_count + zh_trad_count + zh_colloq_count

    if _has_japanese_marker(
        text, han_count, latin_count, latin_word_count, kana_count, zh_strong_count
    ):
        return "ja", "high"
    if hangul_count > 0 and hangul_count >= han_count and _is_cjk_dominant(hangul_count, latin_count, latin_word_count):
        return "ko", "high"
    if han_count > 0 and _is_cjk_dominant(han_count, latin_count, latin_word_count):
        if zh_trad_count > 0 and zh_trad_count > zh_simp_count:
            return "zh-TW", "high"
        if zh_simp_count > 0:
            return "zh-CN", "high"
        if zh_colloq_count > 0:
            if _ZH_TRAD_VS_SIMP_PATTERN.search(text):
                return "zh-TW", "high"
            return "zh-CN", "high"
        return "zh-CN", "low"

    non_latin_scripts = [
        (cyrillic_count, "uk" if _UK_CYRILLIC_PATTERN.search(text) else "ru"),
        (arabic_count, "ar"),
        (hebrew_count, "he"),
        (devanagari_count, "hi"),
        (thai_count, "th"),
        (greek_count, "el"),
    ]
    top_count, top_lang = max(non_latin_scripts, key=lambda item: item[0])
    if top_count > 0 and top_count * 2 >= latin_count:
        return top_lang, "high"

    # Latin-script diacritic checks ordered from most unique to broadest to avoid collisions
    if _VI_STRONG_PATTERN.search(text):
        return "vi", "high"
    if _TR_STRONG_PATTERN.search(text) or _TR_WORD_PATTERN.search(text):
        return "tr", "high"
    if _PL_STRONG_PATTERN.search(text):
        return "pl", "high"
    if _CS_STRONG_PATTERN.search(text):
        return "cs", "high"
    if _HU_STRONG_PATTERN.search(text) or _HU_WORD_PATTERN.search(text):
        return "hu", "high"
    if _RO_STRONG_PATTERN.search(text):
        return "ro", "high"
    if _ES_STRONG_PATTERN.search(text):
        return "es", "high"
    if _PT_STRONG_PATTERN.search(text) or _PT_WORD_PATTERN.search(text):
        return "pt", "high"
    if _SV_WORD_PATTERN.search(text) and (_DE_UMLAUT_PATTERN.search(text) or _NORDIC_SV_PATTERN.search(text)):
        return "sv", "high"
    if _DE_STRONG_PATTERN.search(text) or _DE_UMLAUT_PATTERN.search(text):
        return "de", "high"
    if _FR_STRONG_PATTERN.search(text):
        return "fr", "high"
    if _NORDIC_NO_PATTERN.search(text):
        return "no", "low"
    if _NORDIC_SV_PATTERN.search(text):
        return "sv", "low"
    if _FR_CEDILLA_PATTERN.search(text):
        return "fr", "low"
    if _LATIN_OVERLAP_ACCENT_PATTERN.search(text):
        return "en", "low"
    greeting_lang = _UNAMBIGUOUS_GREETING_LANG.get(text.strip().lower().rstrip("!.?,"))
    if greeting_lang:
        return greeting_lang, "high"
    return "en", "low"


def detect_script_lang(text: str) -> str:
    """Heuristically detect primary script language when an API requires an explicit source."""
    return detect_script_lang_with_confidence(text)[0]


def _classify_line_script(line: str) -> str:
    """Classify a single line's dominant writing script, or 'neutral' for symbols/whitespace."""
    s = line.strip()
    if not s:
        return "neutral"
    cleaned_s = _KAOMOJI_PATTERN.sub(" ", s)
    kana = len(_JA_KANA_PATTERN.findall(cleaned_s))
    hangul = len(_KO_HANGUL_PATTERN.findall(cleaned_s))
    han = len(_HAN_PATTERN.findall(cleaned_s))
    cyrillic = len(_CYRILLIC_PATTERN.findall(cleaned_s))
    arabic = len(_ARABIC_PATTERN.findall(cleaned_s))
    hebrew = len(_HEBREW_PATTERN.findall(cleaned_s))
    devanagari = len(_DEVANAGARI_PATTERN.findall(cleaned_s))
    thai = len(_THAI_PATTERN.findall(cleaned_s))
    greek = len(_GREEK_PATTERN.findall(cleaned_s))
    latin = len(_LATIN_PATTERN.findall(cleaned_s))
    latin_words = len(_LATIN_WORD_PATTERN.findall(cleaned_s))
    zh_strong = (
        len(_ZH_SIMPLIFIED_ONLY_PATTERN.findall(s))
        + len(_ZH_TRADITIONAL_ONLY_PATTERN.findall(s))
        + len(_ZH_COLLOQUIAL_SHARED_PATTERN.findall(s))
    )

    if _has_japanese_marker(s, han, latin, latin_words, kana, zh_strong) or (
        "〒" in s and latin == 0
    ):
        return "ja"
    if hangul > 0 and _is_cjk_dominant(hangul, latin, latin_words):
        return "ko"
    if cyrillic > 0 and cyrillic >= latin:
        return "uk" if _UK_CYRILLIC_PATTERN.search(s) else "ru"
    if arabic > 0 and arabic >= latin:
        return "ar"
    if hebrew > 0 and hebrew >= latin:
        return "he"
    if devanagari > 0 and devanagari >= latin:
        return "hi"
    if thai > 0 and thai >= latin:
        return "th"
    if greek > 0 and greek >= latin:
        return "el"
    if han > 0 and _is_cjk_dominant(han, latin, latin_words):
        return "cjk"
    if latin > 0:
        return "latin"
    return "neutral"


def _split_mixed_script_blocks(text: str) -> list[tuple[str, str]] | None:
    """Split multi-line mixed-script text into contiguous script blocks, or return None if uniform."""
    if "\n" not in text and "\r" not in text:
        return None
    raw_lines = text.splitlines(keepends=True)
    if len(raw_lines) < 2:
        return None

    tagged = [(_classify_line_script(ln), ln) for ln in raw_lines]

    # Fold pure shared-Kanji ('cjk' without Chinese-only chars) lines adjacent to 'ja' into 'ja'
    if any(tag == "ja" for tag, _ in tagged):
        resolved_tags: list[tuple[str, str]] = []
        for idx, (tag, ln) in enumerate(tagged):
            if (
                tag == "cjk"
                and not _ZH_SIMPLIFIED_ONLY_PATTERN.search(ln)
                and not _ZH_TRADITIONAL_ONLY_PATTERN.search(ln)
                and not _ZH_COLLOQUIAL_SHARED_PATTERN.search(ln)
            ):
                prev_ja = idx > 0 and tagged[idx - 1][0] == "ja"
                next_ja = idx + 1 < len(tagged) and tagged[idx + 1][0] == "ja"
                if prev_ja or next_ja:
                    tag = "ja"
            resolved_tags.append((tag, ln))
        tagged = resolved_tags

    concrete = {tag for tag, _ in tagged if tag != "neutral"}
    if len(concrete) < 2:
        return None

    blocks: list[list[Any]] = []
    for tag, ln in tagged:
        if not blocks:
            blocks.append([tag, ln])
            continue
        prev_tag = blocks[-1][0]
        if tag == "neutral" or tag == prev_tag:
            blocks[-1][1] += ln
        elif prev_tag == "neutral":
            blocks[-1][0] = tag
            blocks[-1][1] += ln
        else:
            blocks.append([tag, ln])

    if len(blocks) < 2 or len(blocks) > 12:
        return None
    return [(tag, content) for tag, content in blocks]


def resolve_target_lang(
    text: str,
    default_target: str,
    explicit_target: str | None = None,
    source_lang: str = "auto",
) -> str:
    """Determine final target language, resolving smart bilingual auto_zh_en mode."""
    if explicit_target:
        return explicit_target
    if default_target == "auto_zh_en":
        if source_lang and source_lang != "auto":
            norm_src = normalize_lang(source_lang, allow_auto=False) or source_lang
            return "en" if norm_src in {"zh-CN", "zh-TW"} else "zh-CN"
        detected = detect_script_lang(text)
        return "en" if detected in {"zh-CN", "zh-TW"} else "zh-CN"
    return normalize_lang(default_target, allow_auto=False) or "zh-CN"


def _strip_voice_flag(
    raw: str,
    voice_flags: Sequence[str] | None = None,
) -> tuple[bool, str]:
    if voice_flags is None:
        flags = DEFAULT_VOICE_FLAGS
    else:
        flags = tuple(dict.fromkeys(str(f).strip() for f in voice_flags if str(f).strip()))
    if not flags:
        return False, raw

    if flags == DEFAULT_VOICE_FLAGS:
        lead_re, trail_re = _VOICE_FLAG_PATTERN, _TRAILING_VOICE_FLAG_PATTERN
    else:
        lead_re, trail_re = _compile_voice_patterns(flags)

    stripped = raw.strip()
    found = False
    while stripped:
        progressed = False
        lead_match = lead_re.match(stripped)
        if lead_match:
            found = True
            progressed = True
            stripped = (lead_match.group(1) or "").strip()
        trail_match = trail_re.match(stripped)
        if trail_match:
            found = True
            progressed = True
            stripped = (trail_match.group(1) or "").strip()
        if not progressed:
            break
    return (True, stripped) if found else (False, raw)


_ARROW_SYNTAX_PATTERN = re.compile(
    r"^(?:([^\s>→=➡➔⟶:：]+?)\s*)?(?:->|=>|[→➡➔⟶])\s*([^\s:：]+)(?:[\s\r\n]+([\s\S]*))?$"
)
_ZH_PAIR_SYNTAX_PATTERN = re.compile(
    r"^([中汉漢简簡繁英日韩韓法德西俄意葡阿泰越])(?:译|譯|翻|转|轉)([中汉漢简簡繁英日韩韓法德西俄意葡阿泰越])(?:$|[:：\s\r\n]+([\s\S]*))$"
)
_ZH_TO_SYNTAX_PATTERN = re.compile(
    r"^(?:翻译成|翻譯成|翻成|译成|譯成|转为|轉為|转成|轉成)\s*([^\s:：]+)(?:$|[:：\s\r\n]+([\s\S]*))$"
)
_OPT_FLAG_PATTERN = re.compile(
    r"^(?:(-t|--to|-s|--from)(?:\s+|=)(\S+))(?:[\s\r\n]+([\s\S]*))?$",
    flags=re.IGNORECASE,
)


def parse_command_args(
    raw_body: str,
    has_reply: bool = False,
    has_media: bool = False,
    voice_flags: Sequence[str] | None = None,
) -> ParsedCommand:
    """Parse flags, optional inline language specifier, and translation text."""
    stripped = (raw_body or "").strip()
    voice, stripped = _strip_voice_flag(stripped, voice_flags)
    if not stripped:
        return ParsedCommand(
            action="translate" if (has_reply or has_media) else "help",
            voice=voice,
        )

    lower = stripped.lower()
    if lower in {"-h", "--help"}:
        return ParsedCommand(action="help")
    if lower in {"--status", "--apis", "--engines"}:
        return ParsedCommand(action="status")
    if lower in {"--check", "--probe", "--test"}:
        return ParsedCommand(action="check")
    if lower in {"--langs", "--languages", "--lang"}:
        return ParsedCommand(action="langs")

    # 1. Explicit -t/--to and/or -s/--from options (in either order, e.g. "-s ja -t zh ...")
    opt_src: str = "auto"
    opt_tgt: str | None = None
    opt_rest = stripped
    opt_voice = voice
    matched_opt = False
    invalid_second_opt = False
    for _ in range(2):
        flag_match = _OPT_FLAG_PATTERN.match(opt_rest)
        if not flag_match:
            break
        flag_name = flag_match.group(1).lower()
        raw_val = flag_match.group(2)
        next_rest = (flag_match.group(3) or "").strip()
        if flag_name in {"-t", "--to"}:
            tgt = normalize_lang(raw_val, allow_auto=False)
            if not tgt:
                if matched_opt:
                    invalid_second_opt = True
                break
            opt_tgt = tgt
        else:
            src = normalize_lang(raw_val, allow_auto=True)
            if not src:
                if matched_opt:
                    invalid_second_opt = True
                break
            opt_src = src
        matched_opt = True
        opt_rest = next_rest
        mid_voice, opt_rest = _strip_voice_flag(opt_rest, voice_flags)
        if mid_voice:
            opt_voice = True
    if matched_opt and not invalid_second_opt:
        return ParsedCommand(
            action="translate",
            source_lang=opt_src,
            target_lang=opt_tgt,
            text=opt_rest,
            voice=opt_voice,
        )

    # 2. Explicit [src]->tgt / [src] -> tgt / [src]→tgt / [src]=>tgt
    arrow_match = _ARROW_SYNTAX_PATTERN.match(stripped)
    if arrow_match:
        raw_src, raw_tgt, rest = arrow_match.groups()
        tgt = normalize_lang(raw_tgt, allow_auto=False)
        src = normalize_lang(raw_src, allow_auto=True) if raw_src else "auto"
        if tgt and (not raw_src or src):
            trailing_voice, body_text = _strip_voice_flag(rest or "", voice_flags)
            return ParsedCommand(
                action="translate",
                source_lang=src or "auto",
                target_lang=tgt,
                text=body_text,
                voice=voice or trailing_voice,
            )

    # 2b. Natural Chinese pair shorthand: "中译英 你好", "日译中 株式会社", "中转繁 你好"
    pair_match = _ZH_PAIR_SYNTAX_PATTERN.match(stripped)
    if pair_match:
        raw_src, raw_tgt, rest = pair_match.groups()
        src = normalize_lang(raw_src, allow_auto=False)
        tgt = normalize_lang(raw_tgt, allow_auto=False)
        if src and tgt and (rest or has_reply or has_media):
            trailing_voice, body_text = _strip_voice_flag(rest or "", voice_flags)
            return ParsedCommand(
                action="translate",
                source_lang=src,
                target_lang=tgt,
                text=body_text,
                voice=voice or trailing_voice,
            )

    # 2c. Natural Chinese target prefix: "翻译成日语 你好", "翻成英文 今天天气不错"
    zh_to_match = _ZH_TO_SYNTAX_PATTERN.match(stripped)
    if zh_to_match:
        raw_tgt, rest = zh_to_match.groups()
        tgt = normalize_lang(raw_tgt, allow_auto=False)
        if tgt and (rest or has_reply or has_media):
            trailing_voice, body_text = _strip_voice_flag(rest or "", voice_flags)
            return ParsedCommand(
                action="translate",
                target_lang=tgt,
                text=body_text,
                voice=voice or trailing_voice,
            )

    # 3. Explicit colon prefix: "ja: hello", "日语：你好", "英语 : 你好"
    colon_match = re.match(
        r"^([^\s:：]+)(\s*)[:：]\s*([\s\S]*)$",
        stripped,
    )
    if colon_match:
        raw_tok, pre_colon_ws, raw_rest = colon_match.groups()
        tgt = normalize_lang(raw_tok, allow_auto=False)
        if tgt:
            tok_lower = raw_tok.lower()
            allow_spaced_colon = (not pre_colon_ws) or (tok_lower in _UNAMBIGUOUS_PREFIX_CODES)
            has_non_ascii_rest = any(ord(ch) > 127 for ch in raw_rest)
            is_ambig_colon = tok_lower in _AMBIGUOUS_COLON_CODES and not (
                raw_tok == tok_lower
                and (has_non_ascii_rest or (not raw_rest.strip() and (has_reply or has_media)))
            )
            if allow_spaced_colon and not is_ambig_colon:
                trailing_voice, body_text = _strip_voice_flag(raw_rest, voice_flags)
                return ParsedCommand(
                    action="translate",
                    target_lang=tgt,
                    text=body_text,
                    voice=voice or trailing_voice,
                )

    # 4. Space-separated first token (strictly guarded against false positives)
    parts = re.split(r"(\s+)", stripped, maxsplit=1)
    first_token = parts[0]
    rest_text = parts[2].strip() if len(parts) == 3 else ""
    trailing_voice, rest_after_voice = _strip_voice_flag(rest_text, voice_flags)
    if trailing_voice:
        rest_text = rest_after_voice
        voice = True
    token_lower = first_token.lower()
    tgt = normalize_lang(first_token, allow_auto=False)

    if tgt:
        # Single language token when replying/attaching media: "/fy en"
        if not rest_text and (has_reply or has_media):
            return ParsedCommand(action="translate", target_lang=tgt, text="", voice=voice)
        if rest_text:
            is_unambiguous = token_lower in _UNAMBIGUOUS_PREFIX_CODES and not (
                first_token == "KO" and rest_text.isascii()
            )
            has_non_ascii_body = any(ord(ch) > 127 for ch in rest_text)
            if is_unambiguous or (
                token_lower in _SAFE_SHORT_WITH_NON_ASCII and has_non_ascii_body
            ):
                return ParsedCommand(
                    action="translate", target_lang=tgt, text=rest_text, voice=voice
                )

    return ParsedCommand(action="translate", text=stripped, voice=voice)


def chunk_text(text: str, max_chars: int) -> list[str]:
    """Split long text into chunks not exceeding max_chars, preserving line breaks."""
    limit = max(1, int(max_chars))
    if len(text) <= limit:
        return [text]

    chunks: list[str] = []
    current = ""
    for line in text.splitlines(keepends=True):
        if len(line) > limit:
            if current:
                chunks.append(current)
                current = ""
            for i in range(0, len(line), limit):
                chunks.append(line[i : i + limit])
            continue
        if len(current) + len(line) > limit:
            chunks.append(current)
            current = line
        else:
            current += line
    if current:
        chunks.append(current)
    return chunks or [text]

def build_llm_image_prompt(
    *,
    source_lang: str,
    target_lang: str | None,
    default_target: str,
    use_markdown: bool = False,
    custom_prompt: str = "",
) -> str:
    """Build multimodal LLM system prompt for image OCR + translation."""
    if target_lang:
        tgt_label = get_lang_label(target_lang)
        if source_lang != "auto":
            src_label = get_lang_label(source_lang)
            target_rule = f"{tgt_label} (the source text is expected to be {src_label})"
        else:
            target_rule = tgt_label
    elif default_target == "auto_zh_en":
        target_rule = (
            "English if the primary text in the image is Chinese, "
            "or Simplified Chinese otherwise"
        )
    else:
        target_rule = get_lang_label(default_target)

    cleaned_custom = (custom_prompt or "").strip()
    if cleaned_custom:
        return (
            cleaned_custom.replace("{target_rule}", target_rule)
            .replace("{target_lang}", target_rule)
            .replace("{source_lang}", get_lang_label(source_lang))
        )

    style = (
        "排版格式：使用简洁 Markdown（中文小标题或加粗标签与列表）。"
        if use_markdown
        else "排版格式：使用简洁纯文本，不要使用 Markdown 语法（不要出现 **、# 或反引号 `）。"
    )
    return DEFAULT_LLM_IMAGE_PROMPT.replace("{target_rule}", target_rule) + f"\n{style}"


_THINK_BLOCK_PATTERN = re.compile(r"<think>[\s\S]*?</think>\s*", re.IGNORECASE)


def clean_llm_translation(text: str) -> str:
    """Strip reasoning <think> blocks from LLM translation outputs."""
    if not text:
        return ""
    cleaned = _THINK_BLOCK_PATTERN.sub("", text).strip()
    return cleaned or text.strip()


_NON_ENGLISH_ASCII_WORDS = {
    "bonjour",
    "bonsoir",
    "merci",
    "salut",
    "au revoir",
    "danke",
    "bitte",
    "hallo",
    "tschuss",
    "hola",
    "gracias",
    "adios",
    "ciao",
    "grazie",
    "prego",
    "obrigado",
    "obrigada",
    "arigato",
    "arigatou",
    "konnichiwa",
    "sayonara",
    "ohayo",
    "ohayou",
    "gomen",
    "sumimasen",
    "annyeong",
    "kamsahamnida",
    "privet",
    "spasibo",
}


_AMBIGUOUS_LATIN_CODES = {
    "fr",
    "de",
    "es",
    "it",
    "pt",
    "nl",
    "ro",
    "da",
    "sv",
    "no",
    "id",
    "ms",
    "tr",
    "pl",
    "cs",
    "hu",
    "fi",
}
_FOREIGN_DICT_TAG_PATTERN = re.compile(
    r"[（(<\[【]\s*(?:法|德|西|西班牙|意|意大利|葡|葡萄牙|俄|日|韩|拉丁|荷兰|阿拉伯)语?\s*[）)>\]]"
)


def _is_pure_ascii_words(text: str) -> bool:
    s = (text or "").strip()
    return bool(s) and bool(re.fullmatch(r"[A-Za-z0-9\s'\"-]+", s)) and any(ch.isalpha() for ch in s)


def _is_confident_english_ec(ec: Any) -> bool:
    """Return True when Youdao ec entry represents an authentic English word/phrase."""
    if not isinstance(ec, dict):
        return False
    if ec.get("exam_type"):
        return True
    words = ec.get("word") or []
    if not words or not isinstance(words[0], dict):
        return False
    trs = words[0].get("trs") or []
    if not trs:
        return False
    texts: list[str] = []
    for tr_item in trs:
        inner = (tr_item.get("tr") or [{}])[0] if isinstance(tr_item, dict) else {}
        vals = (inner.get("l") or {}).get("i") or []
        texts.extend(str(x) for x in vals if isinstance(x, str))
    if not texts or any(_FOREIGN_DICT_TAG_PATTERN.search(tx) for tx in texts):
        return False
    return len(texts) >= 2


def is_word_or_phrase(text: str) -> bool:
    """Return True when text looks like a single word or short phrase suitable for dictionary lookup."""
    s = (text or "").strip()
    if not s or "\n" in s or "\r" in s:
        return False
    if re.search(r"https?://|@", s, re.IGNORECASE):
        return False
    if re.search(r"[。！？；.!?;，,、]", s):
        return False
    if not re.search(r"[A-Za-z\u3040-\u30ff\u4e00-\u9fff\uac00-\ud7af\u0400-\u04ff]", s):
        return False
    if re.search(r"[\u3040-\u30ff\u4e00-\u9fff\uac00-\ud7af]", s):
        return len(s) <= 8
    tokens = s.split()
    return 1 <= len(tokens) <= 4 and len(s) <= 48


def _truncate_senses(raw: str, max_senses: int = 5, max_len: int = 88) -> str:
    """Keep a dictionary definition concise without cutting mid-word or mid-clause."""
    cleaned = re.sub(r"\s+", " ", raw).strip()
    if len(cleaned) <= max_len:
        return cleaned
    parts = [p.strip() for p in re.split(r"[；;]", cleaned) if p.strip()]
    if len(parts) > 1:
        kept: list[str] = []
        total = 0
        for part in parts[:max_senses]:
            add_len = len(part) + (1 if kept else 0)
            if kept and total + add_len > max_len:
                break
            kept.append(part)
            total += add_len
        if kept:
            joined = "；".join(kept)
            return joined + ("…" if len(kept) < len(parts) else "")
    return cleaned[: max_len - 1].rstrip() + "…"


def _map_lang(code: str, table: dict[str, str], default: str | None = None) -> str:
    if code in table:
        return table[code]
    return default if default is not None else code


def clean_tts_text(text: str, max_chars: int = 300) -> str:
    """Normalize text for speech synthesis by stripping Markdown and capping length."""
    cleaned = clean_llm_translation(text or "")
    cleaned = re.sub(r"`([^`\n]+)`", r"\1", cleaned)
    cleaned = re.sub(r"\*\*([^*\n]+)\*\*|__([^_\n]+)__", lambda m: m.group(1) or m.group(2), cleaned)
    cleaned = re.sub(r"(?m)^\s*(?:#{1,6}\s+|[•*-]\s+)", "", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    try:
        cap = max(50, min(1000, int(max_chars)))
    except (TypeError, ValueError):
        cap = 300
    if len(cleaned) > cap:
        snippet = cleaned[:cap]
        last_sep = max(
            snippet.rfind(" "),
            snippet.rfind("。"),
            snippet.rfind("."),
            snippet.rfind("，"),
            snippet.rfind(","),
        )
        if last_sep >= cap // 2:
            snippet = snippet[:last_sep]
        cleaned = snippet.strip()
    return cleaned


def _extract_spoken_translation(text: str, *, is_image: bool = False, is_llm_dict: bool = False) -> str:
    """Extract only the core translated text for TTS (skipping OCR labels or dictionary notes)."""
    raw = (text or "").strip()
    if not raw:
        return ""
    if is_image:
        m = re.search(
            r"(?:^|\n)\s*(?:\*\*|#{1,3}\s*)?(?:译文|翻譯|翻译)(?:\*\*)?\s*[:：]\s*([\s\S]+)$",
            raw,
        )
        if m and m.group(1).strip():
            return m.group(1).strip()
        return raw
    if is_llm_dict and "\n" in raw:
        for ln in raw.splitlines():
            cand = ln.strip()
            plain_cand = re.sub(r"^(?:[-*•#]+\s*|\*\*)+", "", cand).strip()
            if plain_cand and not plain_cand.startswith(("发音", "詞典", "词典", "常见搭配", "例句")):
                return cand
    return raw


def select_speech_target(
    original: str,
    res: TranslationResult,
    mode: str = "smart",
    max_chars: int = 300,
) -> tuple[str, str]:
    """Choose which text and language to pronounce for a translation result."""
    if res.source_lang == "image":
        core_img = _extract_spoken_translation(res.translated_text, is_image=True)
        spoken = clean_tts_text(core_img, max_chars=max_chars)
        lang = (
            normalize_lang(res.target_lang, allow_auto=False)
            if res.target_lang not in {"", "auto", "auto_zh_en"}
            else ""
        ) or detect_script_lang(spoken)
        return spoken, lang

    raw_src = (
        res.source_lang
        if res.source_lang not in {"auto", ""}
        else (res.detected_lang or "")
    )
    if not raw_src or "+" in raw_src:
        src_lang = detect_script_lang(original) if original.strip() else ""
    else:
        src_lang = normalize_lang(raw_src, allow_auto=False) or detect_script_lang(original)

    is_llm_dict = (
        res.provider_key in {"astrbot_llm", "openai_compat", "zhipu_free", "siliconflow_free", "groq_free"}
        and bool(original.strip())
        and is_word_or_phrase(original)
    )
    translated_for_speech = _extract_spoken_translation(
        res.translated_text, is_llm_dict=is_llm_dict
    )
    tgt_lang = normalize_lang(res.target_lang, allow_auto=False) or detect_script_lang(
        translated_for_speech
    )

    if mode == "original" and original.strip():
        chosen_text, chosen_lang = original, src_lang
    elif mode == "translated" or not original.strip():
        chosen_text, chosen_lang = translated_for_speech, tgt_lang
    else:
        # "smart": foreign->Chinese speaks original foreign text; Chinese->foreign or foreign->foreign speaks translation
        if src_lang not in {"zh-CN", "zh-TW", ""} and tgt_lang in {"zh-CN", "zh-TW"}:
            chosen_text, chosen_lang = original, src_lang
        else:
            chosen_text, chosen_lang = translated_for_speech, tgt_lang

    return clean_tts_text(chosen_text, max_chars=max_chars), chosen_lang


def parse_trigger_list(raw: Any) -> list[str]:
    """Normalize a list or delimited string of custom wake words."""
    if isinstance(raw, str):
        items = re.split(r"[\s,，;；]+", raw.strip())
    elif isinstance(raw, (list, tuple, set)):
        items = [str(x).strip() for x in raw if x is not None]
    else:
        return []
    out: list[str] = []
    for item in items:
        s = item.strip()
        if s and s not in out:
            out.append(s)
    return out
