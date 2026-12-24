"""Build the bundled offline dictionaries from the cached open datasets.

Sources:
  * ECDICT (MIT) for English -> Simplified Chinese
  * Japanese-Chinese-thesaurus (Unlicense) for Japanese -> Simplified Chinese

The builder keeps the most useful entries rather than the full 770k-row
ECDICT file, so startup stays fast and the portable package stays small.
"""

from __future__ import annotations

import csv
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CACHE = ROOT / ".cache"
OUT = ROOT / "resources" / "dictionaries"

POS_PREFIX = re.compile(r"^(?:[a-zA-Z]{1,5}\.\s*)+")
CORE_TAGS = {"zk", "gk", "cet4", "cet6", "ky", "toefl", "ielts", "gre"}

# Conversational phrases that are useful even though ECDICT does not give
# them a frequency rank.  These are also great smoke tests for exact lookup.
EN_EXTRAS = {
    "hello": ("int. 你好；喂", "你好", "həˈləʊ"),
    "hi": ("int. 嗨；你好", "嗨；你好", "haɪ"),
    "goodbye": ("int. 再见", "再见", "ˌɡʊdˈbaɪ"),
    "good morning": ("早上好", "早上好", ""),
    "good afternoon": ("下午好", "下午好", ""),
    "good evening": ("晚上好", "晚上好", ""),
    "good night": ("晚安", "晚安", ""),
    "thank you": ("谢谢你", "谢谢你", ""),
    "thanks": ("int. 谢谢", "谢谢", ""),
    "you're welcome": ("不客气", "不客气", ""),
    "excuse me": ("劳驾；对不起", "劳驾；对不起", ""),
    "i'm sorry": ("对不起；很抱歉", "对不起；很抱歉", ""),
    "sorry": ("a. 抱歉的；难过的", "抱歉；对不起", "ˈsɒri"),
    "how are you": ("你好吗", "你好吗", ""),
    "nice to meet you": ("很高兴认识你", "很高兴认识你", ""),
    "see you later": ("回头见", "回头见", ""),
    "see you": ("再见", "再见", ""),
    "what's your name": ("你叫什么名字", "你叫什么名字", ""),
    "my name is": ("我的名字是", "我叫……", ""),
    "i don't understand": ("我不明白", "我不明白", ""),
    "i don't know": ("我不知道", "我不知道", ""),
    "please": ("ad. 请；请问", "请", "pliːz"),
    "yes": ("ad. 是；是的", "是；是的", "jes"),
    "no": ("ad. 不；不是", "不；不是", "nəʊ"),
    "okay": ("a. 好的；不错的", "好的；可以", "ˌəʊˈkeɪ"),
    "ok": ("a. 好的；不错的", "好的；可以", ""),
    "welcome": ("v. 欢迎", "欢迎", "ˈwelkəm"),
    "congratulations": ("n. 祝贺；恭喜", "恭喜", "kənˌɡrætʃuˈleɪʃənz"),
    "help": ("v. 帮助", "帮助", "help"),
    "water": ("n. 水", "水", "ˈwɔːtə"),
    "coffee": ("n. 咖啡", "咖啡", "ˈkɒfi"),
    "tea": ("n. 茶", "茶", "tiː"),
    "menu": ("n. 菜单", "菜单", "ˈmenjuː"),
    "bill": ("n. 账单", "账单", "bɪl"),
    "where is the station": ("车站在哪里", "车站在哪里", ""),
    "how much is it": ("这个多少钱", "这个多少钱", ""),
    "i love you": ("我爱你", "我爱你", ""),
    "happy new year": ("新年快乐", "新年快乐", ""),
    "good luck": ("祝你好运", "祝你好运", ""),
    "take care": ("保重；小心", "保重；小心", ""),
    "never mind": ("没关系；不要紧", "没关系；不要紧", ""),
    "of course": ("当然", "当然", ""),
    "no problem": ("没问题", "没问题", ""),
    "i'm fine": ("我很好", "我很好", ""),
    "where are you from": ("你来自哪里", "你来自哪里", ""),
    "what time is it": ("现在几点", "现在几点", ""),
    "programming": ("n. 程序设计；编程", "编程", "ˈprəʊɡræmɪŋ"),
    "programmer": ("n. 程序员；编程人员", "程序员", "ˈprəʊɡræmə"),
    "software": ("n. 软件", "软件", "ˈsɒftweə"),
    "computer": ("n. 计算机，电脑", "电脑", "kəmˈpjuːtə"),
    "browser": ("n. 浏览器", "浏览器", "ˈbraʊzə"),
    "screen": ("n. 屏幕；银幕", "屏幕", "skriːn"),
    "screenshot": ("n. 屏幕截图", "屏幕截图", "ˈskriːnʃɒt"),
    "translation": ("n. 翻译；译文；转化", "翻译", "trænsˈleɪʃən"),
    "translator": ("n. 翻译者；翻译软件", "翻译器", "trænsˈleɪtə"),
    "dictionary": ("n. 词典，字典", "词典", "ˈdɪkʃənəri"),
    "language": ("n. 语言", "语言", "ˈlæŋɡwɪdʒ"),
    "sentence": ("n. 句子；判决", "句子", "ˈsentəns"),
    "image": ("n. 图像，图片", "图像", "ˈɪmɪdʒ"),
    "text": ("n. 文本，文字；正文", "文字", "tekst"),
    "file": ("n. 文件；档案", "文件", "faɪl"),
    "window": ("n. 窗口；窗户", "窗口", "ˈwɪndəʊ"),
    "network": ("n. 网络", "网络", "ˈnetwɜːk"),
    "internet": ("n. 互联网，因特网", "互联网", "ˈɪntənet"),
    "artificial intelligence": ("人工智能", "人工智能", ""),
    "machine learning": ("机器学习", "机器学习", ""),
    "data": ("n. 数据；资料", "数据", "ˈdeɪtə"),
    "model": ("n. 模型；型号；模范", "模型", "ˈmɒdəl"),
    "learning": ("n. 学习；学问", "学习", "ˈlɜːnɪŋ"),
    "select": ("v. 选择；挑选", "选择", "sɪˈlekt"),
    "translation software": ("翻译软件", "翻译软件", ""),
}

# Function words and classroom phrases for Japanese.  They make local lookup
# useful for short sentences even though local mode is a dictionary gloss,
# not a neural sentence translator.
JA_EXTRAS = {
    "私": ("(わたし) 我，自己", "我"),
    "あなた": ("你，您", "你"),
    "彼": ("(かれ) 他；男朋友", "他"),
    "彼女": ("(かのじょ) 她；女朋友", "她"),
    "これ": ("这个（近称，指物）", "这"),
    "それ": ("那个（中称，指物）", "那"),
    "あれ": ("那个（远称，指物）", "那"),
    "ここ": ("这里，这个地方", "这里"),
    "そこ": ("那里，那个地方", "那里"),
    "あそこ": ("那里，远处那个地方", "那里"),
    "この": ("这个（后接名词）", "这个"),
    "その": ("那个（后接名词）", "那个"),
    "あの": ("那个（远处，后接名词）", "那个"),
    "は": ("(わ) 主题助词，提示句子的主题", "（主题）"),
    "が": ("主语助词，提示主语；也表转折“但是”", "（主语）"),
    "を": ("(お) 宾语助词，提示动作的对象", "（宾语）"),
    "に": ("助词：表示时间、地点、方向、对象、目的等", "（对象/地点）"),
    "で": ("助词：表示动作发生的场所、手段、原因等", "（在/用）"),
    "と": ("助词：和，与；引用内容；表示条件", "和"),
    "も": ("助词：也，都", "也"),
    "の": ("助词：的（所属、修饰）；名词化", "的"),
    "へ": ("(え) 助词：向，往（方向）", "向"),
    "から": ("助词：从，自；因为", "从"),
    "まで": ("助词：到，直到；甚至", "到"),
    "より": ("助词：比；从；比……更", "比"),
    "や": ("助词：和，以及（列举）", "和"),
    "か": ("助词：吗（疑问）；或者", "吗"),
    "ね": ("终助词：吧，呢（确认、感叹）", "呢"),
    "よ": ("终助词：哦，呀（提醒、告知）", "哦"),
    "です": ("助动词：是（礼貌体）", "是"),
    "だ": ("助动词：是（简体）", "是"),
    "である": ("是（书面简体）", "是"),
    "ではありません": ("不是（礼貌否定）", "不是"),
    "じゃありません": ("不是（口语礼貌否定）", "不是"),
    "ではない": ("不是（简体否定）", "不是"),
    "でした": ("是（过去礼貌体）", "曾是"),
    "ではありませんでした": ("不是（过去礼貌否定）", "过去不是"),
    "ます": ("助动词：礼貌体", "（礼貌体）"),
    "ました": ("助动词：礼貌体过去式", "（过去）"),
    "ません": ("助动词：礼貌体否定式", "（否定）"),
    "ませんでした": ("助动词：礼貌体过去否定式", "（过去否定）"),
    "ない": ("助动词：不（简体否定）", "不"),
    "なかった": ("助动词：没有（过去否定）", "没有"),
    "たい": ("助动词：想，想要", "想"),
    "て": ("接续助词：连接动词、形容词等", "并/着"),
    "で": ("助词：表示场所、手段、原因；也用于连接", "（在/用）"),
    "ている": ("正在……；表示状态或习惯", "正在"),
    "ています": ("正在……；表示状态或习惯（礼貌体）", "正在"),
    "てください": ("请……", "请"),
    "ないでください": ("请不要……", "请不要"),
    "ことができる": ("能够……，可以……", "能够"),
    "ことができます": ("能够……，可以……（礼貌体）", "能够"),
    "つもり": ("打算，意图", "打算"),
    "でしょう": ("大概……吧；……吧（推测、确认）", "……吧"),
    "ましょう": ("……吧（劝诱、提议）", "……吧"),
    "ましたか": ("……了吗（过去疑问）", "……了吗"),
    "ますか": ("……吗（礼貌疑问）", "……吗"),
    "ありがとう": ("谢谢", "谢谢"),
    "ありがとうございます": ("非常感谢，谢谢", "非常感谢"),
    "すみません": ("对不起；劳驾；谢谢（用于引起注意）", "不好意思；劳驾"),
    "ごめんなさい": ("对不起，抱歉", "对不起"),
    "こんにちは": ("你好（白天问候）", "你好"),
    "こんばんは": ("晚上好", "晚上好"),
    "おはよう": ("早上好（口语）", "早上好"),
    "おはようございます": ("早上好（礼貌）", "早上好"),
    "さようなら": ("再见（较正式）", "再见"),
    "さよなら": ("再见", "再见"),
    "またね": ("回头见，下次见", "回头见"),
    "はじめまして": ("初次见面", "初次见面"),
    "よろしくお願いします": ("请多关照；拜托了", "请多关照"),
    "いただきます": ("我开动了（饭前用语）", "我开动了"),
    "ごちそうさま": ("我吃饱了；多谢款待（饭后用语）", "多谢款待"),
    "いってきます": ("我走了（出门时）", "我走了"),
    "いってらっしゃい": ("路上小心；走好", "路上小心"),
    "ただいま": ("我回来了", "我回来了"),
    "おかえりなさい": ("欢迎回来", "欢迎回来"),
    "お願いします": ("拜托了；请", "拜托了"),
    "大丈夫": ("(だいじょうぶ) 没关系；不要紧；安全的", "没关系"),
    "お元気ですか": ("你好吗？", "你好吗"),
    "元気です": ("我很好", "我很好"),
    "いくらですか": ("多少钱？", "多少钱"),
    "これはいくらですか": ("这个多少钱？", "这个多少钱"),
    "トイレはどこですか": ("厕所在哪里？", "厕所在哪里"),
    "駅はどこですか": ("车站在哪里？", "车站在哪里"),
    "わかりません": ("不明白；不知道", "不知道"),
    "分かりません": ("不明白；不知道", "不知道"),
    "わかります": ("明白；知道；懂", "明白"),
    "分かります": ("明白；知道；懂", "明白"),
    "おいしい": ("好吃的，美味的", "好吃"),
    "美味しい": ("好吃的，美味的", "好吃"),
    "かわいい": ("可爱的", "可爱"),
    "すごい": ("厉害的；了不起的；非常的", "厉害"),
    "きれい": ("漂亮的；干净的", "漂亮"),
    "嬉しい": ("(うれしい) 高兴的，开心的", "高兴"),
    "楽しい": ("(たのしい) 愉快的，快乐的", "快乐"),
    "好き": ("(すき) 喜欢，爱好", "喜欢"),
    "嫌い": ("(きらい) 讨厌，不喜欢", "讨厌"),
    "欲しい": ("(ほしい) 想要，希望得到", "想要"),
    "お願い": ("(おねがい) 请求；拜托", "请求"),
    "日本語": ("日语", "日语"),
    "英語": ("英语", "英语"),
    "中国語": ("中文，汉语", "中文"),
    "日本": ("日本", "日本"),
    "中国": ("中国", "中国"),
    "いる": ("有，存在（人或动物）", "在"),
    "います": ("有，存在（人或动物的礼貌体）", "在"),
    "ある": ("有，存在（无生命物）", "有"),
    "あります": ("有，存在（无生命物的礼貌体）", "有"),
    "する": ("做，干；使成为", "做"),
    "します": ("做，干（礼貌体）", "做"),
    "し": ("做，干（する的连用形）", "做"),
    "来る": ("来，来到", "来"),
    "きます": ("来，来到（礼貌体）", "来"),
}


def clean_translation(raw: str) -> str:
    text = raw.replace("\\n", "\n").replace("\r\n", "\n")
    lines = [line.strip() for line in text.split("\n") if line.strip()]
    return "\n".join(lines)


def brief_from_translation(translation: str, word: str = "") -> str:
    lines = [line.strip() for line in translation.split("\n") if line.strip()]
    candidates = []
    for line in lines:
        if line.startswith("[") or "的过去式" in line or "的过去分词" in line or "的复数" in line:
            continue
        if "的现在分词" in line or "的第三人称单数" in line or "的比较级" in line or "的最高级" in line:
            continue
        candidates.append(line)
    if not candidates:
        candidates = lines
    first = candidates[0] if candidates else translation
    first = POS_PREFIX.sub("", first).strip()
    # The first comma/semicolon usually carries the most common meaning.
    first = re.split(r"[,，;；]", first, maxsplit=1)[0].strip()
    first = re.sub(r"^\([^)]*\)\s*", "", first).strip()
    if len(first) > 36:
        first = first[:35] + "…"
    return first or word


JA_PITCH = "⓪①②③④⑤⑥⑦⑧⑨⑩"
JA_PLAIN_POS = re.compile(
    r"^(?:专|熟语|名词|形容动词|形容词|惯用语|接续词|连体词|连用词|感叹词|"
    r"他动词?|自动词?|动\d?|名|形|副|助词|助动词|接头词|接尾词|连语)\s+"
)


def clean_ja(raw: str, term: str) -> tuple[str, str, str]:
    """Return (translation, brief, reading) for a thesaurus record."""
    text = re.sub(r"\s+", " ", raw).strip()
    reading = ""
    match = re.match(r"^[（(]([^）)]*)[）)]\s*(.*)$", text)
    if match:
        inside, text = match.group(1).strip(), match.group(2)
        reading = re.sub(r"\d+$", "", inside).strip()
    text = text.lstrip(JA_PITCH + " ").strip()
    brief = re.sub(r"^【[^】]*】\s*", "", text)
    for _ in range(2):
        brief = JA_PLAIN_POS.sub("", brief, count=1).strip()
    # Leading pronunciation / part-of-speech notes belong in the reading field.
    if reading:
        text = re.sub(r"^[（(][^）)]*[）)]\s*", "", raw).strip()
        text = text.lstrip(JA_PITCH + " ").strip()
    full = text or raw.strip()
    return full, brief_from_translation(brief, term), reading


def _positive_int(value: str) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        return 0
    return number if number > 0 else 0


def build_en() -> dict:
    source = CACHE / "ecdict.csv"
    if not source.exists():
        raise SystemExit("Missing cached ecdict.csv; run tools/fetch_sources.py first.")

    chosen: dict[str, dict] = {}
    forms: dict[str, str] = {}
    all_rows = 0
    with source.open("r", encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle):
            all_rows += 1
            word = (row.get("word") or "").strip()
            translation = clean_translation(row.get("translation") or "")
            if not word or not translation or len(word) > 54:
                continue
            if not re.fullmatch(r"[A-Za-z][A-Za-z' .\-/]*", word):
                continue
            lower = word.lower()
            is_phrase = " " in lower
            bnc = _positive_int(row.get("bnc") or "")
            frq = _positive_int(row.get("frq") or "")
            ranks = [value for value in (bnc, frq) if value]
            best_rank = min(ranks) if ranks else 10**9
            collins = _positive_int(row.get("collins") or "")
            oxford = (row.get("oxford") or "").strip() == "1"
            tags = set((row.get("tag") or "").split())
            core = bool(tags & CORE_TAGS)

            keep = False
            if best_rank <= 26000:
                keep = True
            elif not is_phrase and (oxford or collins >= 3 or core):
                keep = True
            elif is_phrase and (oxford or collins >= 4):
                keep = True
            if not keep:
                continue

            entry = {
                "source": word,
                "translation": translation,
                "brief": brief_from_translation(translation, word),
            }
            phonetic = (row.get("phonetic") or "").strip()
            if phonetic:
                entry["phonetic"] = phonetic
            chosen[lower] = entry

            # Record inflected forms of kept base words.  ECDICT's exchange
            # field is a slash-separated list such as "p:loved/3:loves".
            for item in (row.get("exchange") or "").split("/"):
                if ":" not in item:
                    continue
                kind, value = item.split(":", 1)
                if kind in {"s", "p", "d", "i", "3", "r", "t"} and value and " " not in value:
                    forms.setdefault(value.lower(), lower)

    # Override/add hand-curated conversational entries.
    for word, (translation, brief, phonetic) in EN_EXTRAS.items():
        entry = {"source": word, "translation": translation, "brief": brief}
        if phonetic:
            entry["phonetic"] = phonetic
        chosen[word.lower()] = entry

    # If an inflected form is itself a full dictionary word, exact lookup wins;
    # the forms map is only consulted when the exact lookup misses.
    forms = {form: base for form, base in forms.items() if form not in chosen and base in chosen}
    entries = sorted(chosen.values(), key=lambda item: item["source"].lower())
    return {
        "schema": 1,
        "id": "builtin.en-zh",
        "name": "英汉综合词典",
        "source": "en",
        "source_label": "English",
        "target": "zh",
        "version": "1.0",
        "description": "常用英语单词、短语与考试核心词汇，支持常见词形还原。",
        "license": "MIT · ECDICT",
        "attribution": "ECDICT (https://github.com/skywind3000/ECDICT), MIT License; curated conversational entries by LexiLens.",
        "origin": "builtin",
        "entries": entries,
        "forms": forms,
    }


def build_ja() -> dict:
    source = CACHE / "jp-zh.json"
    if not source.exists():
        raise SystemExit("Missing cached jp-zh.json; run tools/fetch_sources.py first.")
    raw = json.loads(source.read_text(encoding="utf-8"))
    chosen: dict[str, dict] = {}
    for key, value in raw.items():
        term = str(key).strip()
        translation = re.sub(r"\s+", " ", str(value)).strip()
        if not term or not translation:
            continue
        if "～" in term or term.startswith("(") or len(term) > 40:
            continue
        translation, brief, phonetic = clean_ja(translation, term)
        entry = {"source": term, "translation": translation, "brief": brief}
        if phonetic:
            entry["phonetic"] = phonetic
        chosen[term] = entry

    for term, (translation, brief) in JA_EXTRAS.items():
        entry = {"source": term, "translation": translation, "brief": brief}
        chosen[term] = entry

    entries = sorted(chosen.values(), key=lambda item: (-len(item["source"]), item["source"]))
    return {
        "schema": 1,
        "id": "builtin.ja-zh",
        "name": "日汉综合词典",
        "source": "ja",
        "source_label": "日本語",
        "target": "zh",
        "version": "1.0",
        "description": "日语常用词、词条释义及常用助词、句型与日常表达。",
        "license": "Unlicense · Japanese-Chinese-thesaurus",
        "attribution": "Japanese-Chinese-thesaurus by lxl66566 (https://github.com/lxl66566/Japanese-Chinese-thesaurus), Unlicense; curated grammar entries by LexiLens.",
        "origin": "builtin",
        "entries": entries,
        "forms": {},
    }


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    en = build_en()
    ja = build_ja()
    for filename, data in (("en-zh.json", en), ("ja-zh.json", ja)):
        target = OUT / filename
        target.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
        print(f"{filename}: {len(data['entries']):,} entries, {target.stat().st_size / 1024 / 1024:.2f} MB")
    print("English inflected forms:", len(en["forms"]))


if __name__ == "__main__":
    main()
