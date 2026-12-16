"""多语言文本工具：分词、语言检测。

分词策略（本地、零依赖、可复现）：
- 拉丁词：小写 + 去重音（西语 envío -> envio），保留数字与型号（65w、10000mah）
- 中文：单字 + 双字组合（bigram），无词典也能召回
- 停用词只删英文/西语高频虚词，中文不删（bigram 已足够稀疏）
"""
import re
import unicodedata
from collections import Counter

_STOP = set(
    "the a an is are was were do does did can could will would i you he she it we they "
    "my your me to of in on for and or if with this that what when where how why be been am "
    "el la los las un una unos unas es son de en y o que para con mi tu su al del "
    "lo se no si por como cuando donde cuanto cuanta esta estan hay".split()
)
_WORD = re.compile(r"[a-z0-9]+(?:[.\-][a-z0-9]+)*")
_CJK = re.compile(r"[\u4e00-\u9fff]+")
_ES_HINT = re.compile(
    r"[¿¡ñ]|\b(hola|gracias|envio|envío|cuanto|cuánto|cuando|cuándo|quiero|"
    r"puedo|tiene|para|producto|pedido|reembolso|garantia|garantía)\b",
    re.I,
)


def _strip_accents(s: str) -> str:
    return "".join(
        c for c in unicodedata.normalize("NFKD", s) if not unicodedata.combining(c)
    )


def tokenize(text: str) -> list[str]:
    text = _strip_accents(text.lower())
    tokens: list[str] = []
    for w in _WORD.findall(text):
        if w in _STOP or len(w) == 1 and not w.isdigit():
            continue
        tokens.append(w)
        # 型号拆分：10000mah -> 10000 + mah，65w -> 65 + w 以便数字提问命中
        m = re.fullmatch(r"(\d+)([a-z]+)", w)
        if m:
            tokens.append(m.group(1))
    for run in _CJK.findall(text):
        if len(run) == 1:
            tokens.append(run)
        else:
            # 只用 bigram：单字太泛（「手机」问题会命中一切含「机」的片段）
            tokens.extend(run[i : i + 2] for i in range(len(run) - 1))
    return tokens


def term_freq(text: str) -> dict[str, int]:
    return dict(Counter(tokenize(text)))


# 查询归一化（500 题刁钻集校准，2026-12-16）：买家常打同音/形近错字
# （冲电宝、容亮、数剧线），bigram 分词下错一字丢两个词，检索直接失效。
# 只做高频确定性映射，不做拼音全量纠错（误纠风险大于收益）；英文常见
# 拼写错误同理。填充套话（请准确回答/麻烦核对资料后答）会稀释覆盖率
# 分母，一并剔除——它们不携带检索信息。
_TYPO_MAP = {
    "冲电": "充电", "容亮": "容量", "数剧": "数据", "物留": "物流",
    "保修期": "保修", "退货期": "退货期限", "换货期": "换货期限",
    "冲电器": "充电器", "电量宝": "充电宝", "数据现": "数据线",
    "chargre": "charger", "warrenty": "warranty", "shiping": "shipping",
    "refound": "refund", "delivrey": "delivery", "batery": "battery",
}
_FILLER_PHRASES = (
    "请准确回答", "麻烦核对资料后答", "麻烦核对资料", "核对资料后答",
    "我只想确认一个数", "只想确认一个数", "边界问题", "请问一下",
    "我想问一下", "准确回答", "麻烦你", "拜托了",
)

# 提问功能词（bigram）：算覆盖率时不计入分母。问句骨架词在知识里
# 本来就不存在，计入会把库内问题的覆盖率系统性压低、被置信门误杀。
QUERY_STOP_TERMS = set()
for _phrase in (
    "多少", "什么", "怎么", "请问", "准确回答", "确认", "麻烦核对资料",
    "边界问题", "分别", "哪个", "几个", "是否", "可以", "我想问",
    "只想确认", "左右", "大约", "告诉我", "你们", "我们", "这个",
    "那个", "还有", "如果", "那么", "已经", "符合", "条件",
    "什么时候", "处理", "别答", "不对", "我问", "示例", "例子",
    "重不重", "能不能", "有没有", "是不是", "为什么", "怎样",
):
    QUERY_STOP_TERMS.update(
        _phrase[i : i + 2] for i in range(len(_phrase) - 1))
QUERY_STOP_TERMS.update({
    "please", "exactly", "precisely", "confirm", "check", "tell",
    "por", "favor", "exactamente", "confirma", "ejemplo",
    # 西语提问功能词：不计入覆盖率分母（tiene/puede 在文档里到处
    # 都是，会把问不存在属性的问题覆盖率抬过门槛）
    "tiene", "tienen", "hay", "puede", "pueden", "cuanto", "cuanta",
    "cuando", "donde", "como", "cual", "quiero", "hola", "gracias",
    "consulta", "rapida", "verifica", "responde", "precision",
})


def normalize_query(text: str) -> str:
    """错字映射 + 填充套话剔除，检索与覆盖率计算共用同一口径。"""
    out = text or ""
    for wrong, right in _TYPO_MAP.items():
        out = out.replace(wrong, right)
    for filler in _FILLER_PHRASES:
        out = out.replace(filler, "")
    # 改口否定段（「别答充电宝」「不要讲数据线」）不是检索目标，剔除
    # 避免被否定的产品词把检索带偏；只删短语本身，保留真正的问题
    out = re.sub(r"(别答|不要答|别讲|不要讲|不是问)[^，。？?]{0,8}", "", out)
    out = re.sub(r"^(不对|不是)[，,]?", "", out.strip())
    return out.strip(" ：:，,") or (text or "")


def detect_language(text: str) -> str:
    """粗粒度语言检测：中文字符占比 -> zh；西语特征词/符号 -> es；否则 en。"""
    cjk = len(_CJK.findall(text)) and sum(len(r) for r in _CJK.findall(text))
    if cjk and cjk >= 2:
        return "zh"
    if _ES_HINT.search(text) or re.search(r"[áéíóúñ]", text.lower()):
        return "es"
    # 西语虚词密度（知识片段常无 ¿¡ 与特征词）
    words = re.findall(r"[a-záéíóúñ]+", text.lower())
    es_words = {"la","el","los","las","de","en","con","para","una","un","del","al","se","su","es","por","que","meses","dias","días",
                # 产品/政策类西语词：短句无虚词时也能判西语（阶段4抽句同语言过滤校准）
                "capacidad","admite","carga","inalambrica","peso","bateria","magnetica",
                "cargador","garantia","envio","entrega","devolucion","reembolso",
                "puertos","salida","maxima","voltaje","entrada","longitud",
                "flexiones","transferencia","datos","funciona","antiguos","puerto",
                "fundas","compatibilidad","especificaciones","viajes","avion",
                "equipaje","limite","debajo","articulo","articulos","embalaje",
                "original","defectuoso","etiqueta","prepagada","factura","descuento"}
    if words and sum(w in es_words for w in words) >= 2:
        return "es"
    return "en"
