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
    "多重": ["重量"], "多长": ["长度"], "能放": ["续航", "播放"],
    "放多久": ["续航"], "刷新率": ["60hz", "4k"], "飞机": ["航空", "登机"],
    "long": ["length"], "heavy": ["weight"], "weigh": ["weight"],
    "运费": ["配送"], "快递": ["配送", "物流"],
    "免邮": ["免运费", "运费"], "包邮": ["免运费", "运费"],
    "保吗": ["保修"], "没声音": ["保修","故障"], "坏了": ["保修","故障"], "咋办": ["保修"], "怎么办": ["保修"], "拆修": ["拆卸", "人为"], "拆开": ["拆卸"],
    "弯折": ["弯折测试"], "容亮": ["容量"],
    "processing": ["processed"], "orders": ["order"],
    "returns": ["return"], "refunds": ["refund"], "months": ["month"],
    "supports": ["support"], "charges": ["charge"],
    # 跨语言查询扩展（500 题第三轮校准）：知识文档以英文为主、
    # 中西语段落不全（西语段缺充电时长/认证/快递等节），西语/中文
    # 提问词面与文档对不上会被置信门误杀。把高频产品/属性/政策词
    # 映射到文档用词，检索与覆盖率共用（expand_terms）。
    # 西语 -> 英文文档词
    "carga": ["charging", "charge"], "cargar": ["charge", "charging"],
    "recargarse": ["recharge"], "recarga": ["recharge"],
    "adaptador": ["adapter"], "tarda": ["takes", "hours"],
    "inalambrica": ["wireless"], "salida": ["output"],
    "maxima": ["maximum", "up"], "limite": ["limit", "total", "never"],
    "puertos": ["ports"], "puerto": ["port"],
    "certificaciones": ["certification", "certified", "ce", "fcc"],
    "certificacion": ["certification", "certified"],
    "entrega": ["delivery"], "expres": ["expedited"],
    "dias": ["days"], "precio": ["costs", "price"],
    "garantia": ["warranty"], "meses": ["month"],
    "pesa": ["weight"], "peso": ["weight"],
    "flexiones": ["bend", "tests"], "ejemplo": ["example"],
    "portatil": ["laptop"], "movil": ["phone"],
    "envio": ["shipping"], "envia": ["envian", "ship"],
    "envian": ["ship", "shipping"], "stock": ["in-stock"],
    "plazo": ["lead", "days"], "mayorista": ["wholesale"],
    "minimo": ["minimum", "units", "starts"],
    "cambiar": ["change"], "direccion": ["address"],
    "reparto": ["delivery"], "facturada": ["checked", "baggage"],
    "facturarse": ["checked", "baggage"], "volar": ["airline", "luggage"],
    "equipaje": ["luggage"], "mano": ["hand"],
    "capacidad": ["capacity"], "longitud": ["length"],
    "voltaje": ["voltage"], "entrada": ["input"],
    "devolucion": ["return", "returns"], "reembolso": ["refund"],
    "pedido": ["order"], "descuento": ["discount"],
    "factura": ["invoice"], "rapida": ["fast"],
    # 英文口语/复数 -> 文档词
    "certifications": ["certification", "certified"],
    "certified": ["certification"], "count": ["tests", "passed"],
    "fee": ["costs"], "threshold": ["over", "below", "free"],
    "below": ["below", "costs"], "cabin": ["hand", "luggage"],
    "checked": ["checked", "baggage"], "dots": ["led"],
    "level": ["level", "remaining"], "express": ["expedited"],
    "warranty": ["warranty"], "bend": ["bend", "tests"],
    # 中文 -> 英文文档词（政策类文档英文段更全）
    "保修": ["warranty"], "充电器": ["charger"], "充电宝": ["power", "bank"],
    "数据线": ["cable"], "退款": ["refund"], "退货": ["return", "returns"],
    "工作日": ["business", "days"], "拆修": ["unauthorized", "repair"],
    "拆开": ["unauthorized", "repair"], "自己": ["unauthorized"],
    "坏了": ["defective", "stops", "working"], "故障": ["defective"],
    "发货": ["ship", "processed"], "处理": ["processed", "processing"],
    "免运费": ["free", "over"], "运费": ["costs", "shipping"],
    "批发": ["wholesale"], "起订": ["units", "minimum"],
    "地址": ["address"], "派送": ["delivery"], "拒收": ["refuse", "refund"],
    "认证": ["certification", "certified"], "航空": ["airline"],
    "托运": ["checked", "baggage"], "登机": ["hand", "luggage"],
    "弯折": ["bend", "tests"], "重量": ["weight"], "容量": ["capacity"],
    "无线": ["wireless"], "有线": ["wired"], "功率": ["output", "w"],
    "保吗": ["warranty", "covered"], "覆盖": ["covered"],
    # 新品目录（耳机/手表/充电座/扩展坞/音箱）中西语 -> 英文文档词
    "耳机": ["earbuds"], "降噪": ["anc", "noise", "cancellation"],
    "手表": ["watch"], "音箱": ["speaker"], "扩展坞": ["hub"],
    "充电座": ["charging", "station"], "防水": ["waterproof", "water", "resistant"],
    "续航": ["playtime", "battery", "lasts"], "游泳": ["swimming", "swim"],
    "auriculares": ["earbuds"], "reloj": ["watch"], "altavoz": ["speaker"],
    "concentrador": ["hub"], "nadar": ["swimming"], "autonomia": ["playtime", "battery"],
}


# 产品别名 -> 文档标题特征：问某产品时给该产品文档加权，避免
# 同类规格词（salida máxima/output）把另一产品片段顶到第一，
# 生成层再把数值串到所问产品上（500 题第三轮：西语问充电宝
# 无线输出，充电器 65W 片段排第一）。
_PRODUCT_ALIASES = [
    ({"bateria", "power", "bank", "电宝", "磁吸"},
     ("power bank", "充电宝")),
    ({"cargador", "gan", "氮化", "化镓"},
     ("gan charger", "氮化镓充电器")),
    ({"cable", "据线", "编织"},
     ("cable", "数据线")),
    ({"earbuds", "auriculares", "降噪", "耳机"},
     ("earbuds", "降噪耳机")),
    ({"智能", "手表", "reloj"},
     ("smart fitness watch", "智能手表")),
    ({"station", "电座", "三合"},
     ("charging station", "充电座")),
    ({"hub", "扩展", "展坞", "concentrador"},
     ("usb-c hub", "扩展坞")),
    ({"speaker", "音箱", "altavoz"},
     ("speaker", "蓝牙音箱")),
]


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
        product_boost = 1.0
        title_lower = chunk.doc.title.lower()
        for aliases, title_marks in _PRODUCT_ALIASES:
            if aliases & set(q_tf) and any(
                    mark in title_lower for mark in title_marks):
                product_boost = 1.3
                break
        scored.append({
            "chunk": chunk, "bm25": bm25, "cosine": cosine,
            "boost": title_boost * lang_boost * product_boost,
        })

    if not scored:
        return []
    max_bm25 = max(s["bm25"] for s in scored) or 1.0
    for s in scored:
        s["score"] = (0.55 * s["bm25"] / max_bm25 + 0.45 * s["cosine"]) * s["boost"]
    scored.sort(key=lambda s: s["score"], reverse=True)

    # 文档多样性上限（仅多产品对比题）：同一文档最多占 3 个名额
    # （500 题第三轮：对比题 top5 全是充电宝片段，数据线文档没进
    # 上下文，生成层只能把充电宝 20W 串到数据线上）。单产品问题
    # 不限——规格片段常排在同文档第 4/5 位，限了会误杀覆盖率。
    matched_products = sum(
        1 for aliases, _ in _PRODUCT_ALIASES if aliases & set(q_tf))
    if matched_products >= 2:
        selected: list[dict] = []
        per_doc: Counter = Counter()
        for s in scored:
            if len(selected) >= top_k:
                break
            if per_doc[s["chunk"].doc_id] >= 3:
                continue
            selected.append(s)
            per_doc[s["chunk"].doc_id] += 1
        if len(selected) < top_k:
            for s in scored:
                if len(selected) >= top_k:
                    break
                if s not in selected:
                    selected.append(s)
        selected.sort(key=lambda s: s["score"], reverse=True)
    else:
        selected = scored[:top_k]

    results = []
    for s in selected:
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
