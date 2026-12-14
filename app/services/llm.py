"""LLM 网关抽象（阶段 1）。

默认 provider = local_extractive：本地抽取式生成，严格只用检索片段拼装
带引用的回复，零费用、零密钥、不会编造片段外事实。

接真实大模型：设置环境变量（见 app/config.py）后切到 OpenAI 兼容接口；
未配置时不报错、更不假装调用了大模型——provider 字段如实返回
"local_extractive"，商家/评测都能看清答案来源。阶段 4 成本路由在此扩展。
"""
import json
import re
import urllib.request

from .. import config

# 切句但不切小数（2.5 hours / USD 9.99）
_SENT = re.compile(r"[^.!?。！？\n]+(?:\.[0-9]+[^.!?。！？\n]*)*[.!?。！？]?")

_INTRO = {
    "en": "Thanks for reaching out! Based on our product information:",
    "zh": "您好，感谢咨询。根据我们的产品资料：",
    "es": "¡Gracias por escribirnos! Según la información de nuestros productos:",
}
_OUTRO = {
    "en": "Let me know if you need anything else.",
    "zh": "如需进一步帮助，请随时告诉我。",
    "es": "Avísame si necesitas algo más.",
}


def _sentences(text: str) -> list[str]:
    return [s.strip(" -\t") for s in _SENT.findall(text) if len(s.strip()) >= 8]


def extractive_answer(question: str, hits: list[dict], language: str) -> str:
    """从检索片段中抽取与问题最相关的句子，逐句带引用编号 [n]。"""
    from .knowledge import expand_terms
    from .textutil import detect_language, tokenize

    q_terms = expand_terms(set(tokenize(question)))
    # 全局抽句排序：词面重叠按稀有度加权（在候选句中越少见越关键），
    # 再乘片段排名权重，避免低排名片段的泛句抢占答案。
    candidates: list[tuple[float, int, str]] = []
    all_sents: list[tuple[int, str]] = []
    top_score = hits[0].get("score", 0) if hits else 0
    for idx, hit in enumerate(hits[:5], start=1):
        if hit.get("score", 0) < 0.25 * top_score:
            continue  # 低分片段不进答案，避免无关句凑数
        for sent in _sentences(hit["content"]):
            if not sent.startswith("#"):
                all_sents.append((idx, sent))
    from collections import Counter

    sent_df: Counter = Counter()
    for _, sent in all_sents:
        sent_df.update(set(tokenize(sent)) & q_terms)
    for idx, sent in all_sents:
        overlap_terms = q_terms & set(tokenize(sent))
        if not overlap_terms:
            continue
        weight = sum(1.0 / sent_df[t] for t in overlap_terms)
        rank_bonus = 1.0 / idx
        candidates.append((weight + 0.35 * rank_bonus, idx, sent))
    # 回复语言跟随提问：同语言句子优先（知识库三语同文档时防混排）
    same_lang = [c for c in candidates if detect_language(c[2]) == language]
    if same_lang:
        candidates = same_lang
    candidates.sort(key=lambda x: x[0], reverse=True)
    picked: list[tuple[int, str]] = []
    seen: set[str] = set()
    per_cite: Counter = Counter()
    for _score, idx, sent in candidates:
        key = sent.lower()[:60]
        if key in seen or per_cite[idx] >= 3:
            continue
        seen.add(key)
        per_cite[idx] += 1
        picked.append((idx, sent))
        if len(picked) >= 6:
            break
    if not picked and all_sents:
        picked = [all_sents[0]]
    picked.sort(key=lambda x: x[0])
    lines = [_INTRO.get(language, _INTRO["en"])]
    for idx, sent in picked:
        if not sent.endswith((".", "。", "!", "！")):
            sent += "。" if language == "zh" else "."
        lines.append(f"- {sent} [{idx}]")
    lines.append(_OUTRO.get(language, _OUTRO["en"]))
    return "\n".join(lines)


def _openai_compatible_answer(question: str, hits: list[dict], language: str) -> str:
    """OpenAI 兼容接口调用（仅当环境变量完整配置时走这里）。"""
    context = "\n\n".join(
        f"[{i}] ({h['doc_title']} / {h['heading']})\n{h['content']}"
        for i, h in enumerate(hits, start=1)
    )
    lang_name = {"en": "English", "zh": "Chinese", "es": "Spanish"}.get(language, "English")
    payload = {
        "model": config.LLM_MODEL,
        "messages": [
            {
                "role": "system",
                "content": (
                    "You are a cross-border e-commerce support agent. Answer ONLY "
                    "from the provided sources, cite them as [n], never invent "
                    f"facts. Reply in {lang_name}."
                ),
            },
            {"role": "user", "content": f"Sources:\n{context}\n\nBuyer question: {question}"},
        ],
        "temperature": 0.2,
    }
    req = urllib.request.Request(
        config.LLM_BASE_URL.rstrip("/") + "/chat/completions",
        data=json.dumps(payload).encode(),
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {config.LLM_API_KEY}",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=config.LLM_TIMEOUT_SECONDS) as resp:
        data = json.loads(resp.read().decode())
    return data["choices"][0]["message"]["content"].strip()


def generate_answer(question: str, hits: list[dict], language: str) -> tuple[str, str]:
    """返回 (回复文本, provider 名)。外部模型失败时降级本地抽取并如实标注。"""
    if (
        config.LLM_PROVIDER == "openai_compatible"
        and config.LLM_BASE_URL
        and config.LLM_API_KEY
        and config.LLM_MODEL
    ):
        try:
            return _openai_compatible_answer(question, hits, language), "openai_compatible"
        except Exception:
            return extractive_answer(question, hits, language), "local_extractive_fallback"
    return extractive_answer(question, hits, language), "local_extractive"
