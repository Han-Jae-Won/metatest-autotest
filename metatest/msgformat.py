"""요청·응답 형식: JSON / XML / 전문(고정길이). 필드 사전 <-> 본문 바이트, 형식 간 변환.

형식 이름은 설정 파일에서는 json | xml | fixed, 시트(인터페이스 목록)에서는 JSON | XML | 전문 으로 쓴다.
XML 모양: <message><msg_type>0200</msg_type><txn_id>...</txn_id>...</message>  (루트 이름은 xml_root로 바꿈)
"""
import json
import xml.etree.ElementTree as ET
from xml.sax.saxutils import escape

from . import layout as L

FORMATS = ["json", "xml", "fixed"]
LABELS = {"json": "JSON", "xml": "XML", "fixed": "전문"}
_ALIASES = {"json": "json", "xml": "xml", "fixed": "fixed", "전문": "fixed", "고정길이": "fixed", "고정길이 전문": "fixed",
            "fixed-length": "fixed", "text": "fixed"}
CONTENT_TYPES = {"json": "application/json; charset=utf-8", "xml": "application/xml; charset=utf-8", "fixed": "text/plain"}


def norm(fmt, default=None):
    """'JSON'·'전문'·'xml' → json / fixed / xml. 비었거나 모르면 default."""
    if fmt is None or str(fmt).strip() == "":
        return default
    return _ALIASES.get(str(fmt).strip().lower(), default)


def label(fmt):
    return LABELS.get(norm(fmt, ""), "")


def _clean(fields):
    return {k: ("" if v is None else str(v)) for k, v in fields.items() if not str(k).startswith("_")}


def encode(fields, fmt, layout=None, encoding="euc-kr", root="message", strict=True):
    """필드 사전 → 본문 바이트."""
    fmt = norm(fmt, "json")
    f = _clean(fields)
    if fmt == "json":
        return json.dumps(f, ensure_ascii=False).encode("utf-8")
    if fmt == "xml":
        body = "".join(f"<{k}>{escape(v)}</{k}>" for k, v in f.items())
        return f'<?xml version="1.0" encoding="UTF-8"?><{root}>{body}</{root}>'.encode("utf-8")
    if not layout:
        raise L.LayoutError("전문 형식에는 레이아웃(request_layout)이 필요합니다")
    return L.build(layout, f, encoding, strict=strict)


def decode(data, fmt, layout=None, encoding="euc-kr"):
    """본문 바이트(또는 문자열) → 필드 사전."""
    fmt = norm(fmt, "json")
    if fmt == "fixed":
        if isinstance(data, str):
            data = data.encode(encoding)
        if not layout:
            raise L.LayoutError("전문 형식에는 레이아웃(response_layout)이 필요합니다")
        return L.parse(layout, data, encoding)
    text = data.decode("utf-8") if isinstance(data, (bytes, bytearray)) else str(data)
    text = text.strip()
    if fmt == "json":
        obj = json.loads(text or "{}")
        if not isinstance(obj, dict):
            raise ValueError("JSON 객체 {…} 가 아닙니다")
        return {k: ("" if v is None else (v if isinstance(v, str) else json.dumps(v, ensure_ascii=False) if isinstance(v, (dict, list)) else str(v)))
                for k, v in obj.items()}
    root = ET.fromstring(text)
    return {c.tag: (c.text or "").strip() for c in root}


def guess(text):
    """붙여 넣은 글이 어떤 형식인지 추정."""
    t = (text or "").lstrip()
    if t.startswith("{"):
        return "json"
    if t.startswith("<"):
        return "xml"
    return "fixed"


def convert(text, src, dst, layout=None, encoding="euc-kr", root="message"):
    """글 → 다른 형식의 글. src가 None이면 추정. 반환 (결과 글, 필드 사전, 경고 목록)."""
    src = norm(src) or guess(text)
    warn = []
    if src == "fixed":
        raw = text.rstrip("\r\n")
        b = raw.encode(encoding)
        total = L.total_length(layout or [])
        if layout and len(b) != total:
            warn.append(f"전문 길이 {len(b)}바이트 ≠ 레이아웃 {total}바이트 (모자라면 공백으로 채워 읽음)")
        fields = decode(b, "fixed", layout, encoding)
        for f in layout or []:                       # 숫자 칸의 앞 0은 값이 아니라 채움이므로 뺀다
            v = fields.get(f["name"], "")
            if f.get("type", "AN").upper() == "N" and v.isdigit():
                fields[f["name"]] = v.lstrip("0") or ("0" if v else "")
    else:
        fields = decode(text, src, layout, encoding)
    out = to_text(fields, dst, layout, encoding, root, warn)
    return out, fields, warn


def to_text(fields, fmt, layout=None, encoding="euc-kr", root="message", warn=None):
    """필드 사전 → 보기 좋은 글 (JSON은 들여쓰기, XML은 줄바꿈, 전문은 한 줄)."""
    fmt = norm(fmt, "json")
    f = _clean(fields)
    if fmt == "json":
        return json.dumps(f, ensure_ascii=False, indent=2)
    if fmt == "xml":
        return "\n".join([f"<{root}>"] + [f"  <{k}>{escape(v)}</{k}>" for k, v in f.items()] + [f"</{root}>"])
    try:
        return L.build(layout, f, encoding).decode(encoding)
    except L.LayoutError as e:
        if warn is not None:
            warn.append(f"{e} → 형식 오류 테스트용으로 자르지 않고 만듦")
        return L.build_loose(layout, f, encoding).decode(encoding, errors="replace")
