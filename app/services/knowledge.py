"""知识库入库与混合检索（阶段 1）。

选型（零费用、零密钥、可复现）：
- 向量层：稀疏 TF 向量 + TF-IDF 余弦（本地计算，存 embedding_json）。
  不用本地稠密 embedding 模型的原因：模型文件数百 MB、首次下载与版本
  一致性成本高，且中文/西语效果需另行验证；TF-IDF 对规格/政策类
  精确术语问答召回稳定。接口已抽象（chunk.embedding_json + 本模块
  search 签名），切 pgvector/外部 embedding 时只换向量生成与相似度计算。
- 关键词层：BM25（k1=1.5, b=0.75），对型号/数字等精确词敏感。
- 融合重排：两路分数各自归一化后加权（BM25 0.55 + TF-IDF 0.45），
  再乘标题命中与语言匹配的加成，全部可解释、无黑盒。
"""
import csv
import io
import json
import math
import re
from collections import Counter

from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import config
from ..models import KnowledgeChunk, KnowledgeDoc
from .textutil import detect_language, normalize_query, term_freq, tokenize

_HEADING = re.compile(r"^(#{1,4})\s+(.*)$")


def chunk_markdown(
    content: str,
    chunk_size: int | None = None,
    overlap: int | None = None,
) -> list[dict]:
    """按标题/段落切分：标题作为 heading 上下文，超长段落滑窗切分带重叠。"""
    size = chunk_size or config.KB_CHUNK_SIZE
    ov = overlap if overlap is not None else config.KB_CHUNK_OVERLAP
    chunks: list[dict] = []
    heading = ""
    buf: list[str] = []

    def flush():
        text = "\n".join(buf).strip()
        buf.clear()
        if not text:
            return
        if len(text) <= size:
            chunks.append({"heading": heading, "content": text})
            return
        step = max(size - ov, 1)
        for i in range(0, len(text), step):
            piece = text[i : i + size].strip()
            if piece:
                chunks.append({"heading": heading, "content": piece})
            if i + size >= len(text):
                break

    for line in content.splitlines():
        m = _HEADING.match(line.strip())
        if m:
            flush()
            heading = m.group(2).strip()  # 标题只作上下文，不单独成 chunk
        elif line.strip() == "":
            flush()
        else:
            buf.append(line.rstrip())
            if sum(len(x) for x in buf) > size:
                flush()
    flush()
    return [c for c in chunks if len(c["content"]) >= 8]


def chunk_csv(content: str) -> list[dict]:
    """CSV 每行一个 chunk，表头拼进内容，保证字段名可检索。"""
    rows = list(csv.DictReader(io.StringIO(content)))
    chunks = []
    for row in rows:
        parts = [f"{k}: {v}" for k, v in row.items() if k and v not in (None, "")]
        if parts:
            title = str(next(iter(row.values()), "") or "")
            chunks.append({"heading": title[:80], "content": "; ".join(parts)})
    return chunks


def import_document(
    db: Session,
    tenant_id: int,
    title: str,
    content: str,
    source_type: str = "other",
    language: str = "multi",
    fmt: str = "markdown",
) -> KnowledgeDoc:
    """导入文档；同租户同标题再导入 = 新版本，旧版本停用保留可回滚。"""
    pieces = chunk_csv(content) if fmt == "csv" else chunk_markdown(content)
    if not pieces:
        raise ValueError("文档内容为空或无法切分")
    old = db.scalars(
        select(KnowledgeDoc).where(
            KnowledgeDoc.tenant_id == tenant_id,
            KnowledgeDoc.title == title,
            KnowledgeDoc.is_active.is_(True),
        )
    ).all()
    version = 1
    for doc in old:
        version = max(version, doc.version + 1)
        doc.is_active = False
    doc = KnowledgeDoc(
        tenant_id=tenant_id, title=title, source_type=source_type,
        language=language, version=version, is_active=True, content=content,
    )
    db.add(doc)
    db.flush()
    for i, piece in enumerate(pieces):
        text = f"{piece['heading']}\n{piece['content']}" if piece["heading"] else piece["content"]
        tf = term_freq(text)
        db.add(KnowledgeChunk(
            tenant_id=tenant_id, doc_id=doc.id, chunk_index=i,
            heading=piece["heading"], content=piece["content"],
            language=detect_language(piece["content"]),
            token_count=sum(tf.values()),
            embedding_json=json.dumps(tf, ensure_ascii=False),
        ))
    db.commit()
    db.refresh(doc)
    return doc


def list_documents(db: Session, tenant_id: int) -> list[KnowledgeDoc]:
    return db.scalars(
        select(KnowledgeDoc)
        .where(KnowledgeDoc.tenant_id == tenant_id, KnowledgeDoc.is_active.is_(True))
        .order_by(KnowledgeDoc.id)
    ).all()


def get_document(db: Session, tenant_id: int, doc_id: int) -> KnowledgeDoc | None:
    return db.scalar(
        select(KnowledgeDoc).where(
            KnowledgeDoc.id == doc_id, KnowledgeDoc.tenant_id == tenant_id
        )
    )


def _active_chunks(db: Session, tenant_id: int) -> list[KnowledgeChunk]:
    return db.scalars(
        select(KnowledgeChunk)
        .join(KnowledgeDoc, KnowledgeChunk.doc_id == KnowledgeDoc.id)
        .where(
            KnowledgeChunk.tenant_id == tenant_id,
            KnowledgeDoc.is_active.is_(True),
        )
    ).all()


# 查询同义词扩展（买家口语 -> 知识库用词），小而可解释
SYNONYMS = {
    "saturday": ["weekend"], "sunday": ["weekend"], "weekend": ["saturday"],
    "shipped": ["shipping", "ship"], "dispatch": ["shipping"],
    "processed": ["processing"], "arrive": ["delivery"], "arrives": ["delivery"],
    "delivery": ["shipping"], "cost": ["price"], "price": ["cost"],
    "broken": ["defective"], "stopped": ["defective"],
    "周六": ["周末"], "周日": ["周末"], "多久": ["时效", "时间"],
    "多重": ["重量"], "多长": ["长度"], "飞机": ["航空", "登机"],
    "long": ["length"], "heavy": ["weight"], "weigh": ["weight"],
    "运费": ["配送"], "快递": ["配送", "物流"],
    "免邮": ["免运费", "运费"], "包邮": ["免运费", "运费"],
    "保吗": ["保修"], "拆修": ["拆卸", "人为"], "拆开": ["拆卸"],
    "弯折": ["弯折测试"], "容亮": ["容量"],
    "processing": ["processed"], "orders": ["order"],
    "returns": ["return"], "refunds": ["refund"], "months": ["month"],
    "supports": ["support"], "charges": ["charge"],
}


def search(
    db: Session, tenant_id: int, query: str, top_k: int = 5
) -> list[dict]:
    """混合检索：BM25 + TF-IDF 余弦融合，返回片段/分数/引用信息。"""
    chunks = _active_chunks(db, tenant_id)
    # 错字/填充词归一化后再分词（冲电宝->充电宝），否则 bigram 检索失效
    query = normalize_query(query)
    q_tokens = tokenize(query)
    for t in list(q_tokens):
        q_tokens.extend(SYNONYMS.get(t, []))
    if not chunks or not q_tokens:
        return []
    q_tf = Counter(q_tokens)
    q_lang = detect_language(query)

    doc_freq: Counter = Counter()
    chunk_tfs: list[dict] = []
    for c in chunks:
        tf = json.loads(c.embedding_json or "{}")
        chunk_tfs.append(tf)
        doc_freq.update(tf.keys())
    n = len(chunks)
    avg_len = sum(c.token_count for c in chunks) / max(n, 1) or 1

    def idf(term: str) -> float:
        df = doc_freq.get(term, 0)
        return math.log(1 + (n - df + 0.5) / (df + 0.5)) if df else 0.0

    q_vec = {t: (1 + math.log(c)) * idf(t) for t, c in q_tf.items() if idf(t) > 0}
    q_norm = math.sqrt(sum(v * v for v in q_vec.values())) or 1.0

    scored = []
    for chunk, tf in zip(chunks, chunk_tfs):
        bm25 = 0.0
        dot = 0.0
        c_norm_sq = 0.0
        for term, freq in tf.items():
            w = (1 + math.log(freq)) * idf(term)
            c_norm_sq += w * w
        for term in q_tf:
            freq = tf.get(term, 0)
            if not freq:
                continue
            denom = freq + 1.5 * (0.25 + 0.75 * chunk.token_count / avg_len)
            bm25 += idf(term) * freq * 2.5 / denom
            dot += q_vec.get(term, 0) * (1 + math.log(freq)) * idf(term)
        cosine = dot / (q_norm * (math.sqrt(c_norm_sq) or 1.0))
        if bm25 <= 0 and cosine <= 0:
            continue
        # 标题/heading 命中与语言匹配加成（可解释重排）
        heading_terms = set(tokenize(chunk.heading + " " + chunk.doc.title))
        title_boost = 1 + 0.08 * len(heading_terms & set(q_tf))
        lang_boost = 1.15 if chunk.language == q_lang else 1.0
        scored.append({
            "chunk": chunk, "bm25": bm25, "cosine": cosine,
            "boost": title_boost * lang_boost,
        })

    if not scored:
        return []
    max_bm25 = max(s["bm25"] for s in scored) or 1.0
    for s in scored:
        s["score"] = (0.55 * s["bm25"] / max_bm25 + 0.45 * s["cosine"]) * s["boost"]
    scored.sort(key=lambda s: s["score"], reverse=True)

    results = []
    for s in scored[:top_k]:
        c: KnowledgeChunk = s["chunk"]
        results.append({
            "chunk_id": c.id,
            "doc_id": c.doc_id,
            "doc_title": c.doc.title,
            "source_type": c.doc.source_type,
            "heading": c.heading,
            "content": c.content,
            "language": c.language,
            "score": round(s["score"], 4),
            "bm25": round(s["bm25"], 4),
            "cosine": round(s["cosine"], 4),
        })
    return results


def reindex(db: Session, tenant_id: int) -> int:
    """重建当前租户全部 chunk 的 TF 向量（切分/分词策略变更后调用）。"""
    count = 0
    for c in _active_chunks(db, tenant_id):
        text = f"{c.heading}\n{c.content}" if c.heading else c.content
        tf = term_freq(text)
        c.embedding_json = json.dumps(tf, ensure_ascii=False)
        c.token_count = sum(tf.values())
        count += 1
    db.commit()
    return count


def expand_terms(terms: set[str]) -> set[str]:
    out = set(terms)
    for t in terms:
        out.update(SYNONYMS.get(t, []))
    return out
