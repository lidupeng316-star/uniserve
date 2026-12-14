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
