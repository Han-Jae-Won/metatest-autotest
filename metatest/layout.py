"""고정길이 전문 조립·분해 (단건 · 다건 · 조합).

레이아웃은 필드 목록이다: [{name, length, type}], type은 N(숫자, 앞 0 채움) 또는 AN(문자, 뒤 공백 채움).
길이는 인코딩된 바이트 수 기준이다(한글 EUC-KR 2바이트).

반복 항목(다건)은 type: LIST 로 적는다.
  - {name: rec_cnt, length: 3, type: N, label: 건수}
  - {name: records, type: LIST, count_field: rec_cnt, max: 20, occurs: variable, item_tag: item,
     fields: [{name: seq, length: 3, type: N}, {name: amount, length: 12, type: N}]}
  count_field: 반복 횟수가 들어 있는 앞쪽 숫자 항목. 값이 비어 있으면 행 수로 자동으로 채운다.
  occurs: variable(기본, 행 수만큼만) | fixed(항상 max 행, 빈 행은 공백·0으로 채움 = COBOL OCCURS)
값 사전에서 반복 항목의 값은 행 사전의 목록이다: {"records": [{"seq": "1", "amount": "1000"}, ...]}

구조: 반복 항목이 없으면 단건, 반복 항목과 건수·공통 항목만 있으면 다건, 그 밖의 업무 항목이 함께 있으면 조합.
"""
import json


class LayoutError(ValueError):
    pass


COMBO = "단건+다건"             # 단건 항목 + 반복 행 (예전 이름: 조합)


def norm_struct(s):
    """구조 이름 통일: 조합·단건+다건·혼합 → 단건+다건, 다건·복수 → 다건, 그 밖 → 단건 (빈 값은 '')."""
    s = str(s or "").replace(" ", "").strip()
    if not s:
        return ""
    if s in ("조합", "혼합", COMBO, "다건+단건") or ("단건" in s and "다건" in s):
        return COMBO
    if s in ("다건", "복수", "반복"):
        return "다건"
    return "단건"


def is_multi(s):
    return norm_struct(s) in ("다건", COMBO)


def is_list(f):
    return str(f.get("type", "AN")).upper() == "LIST"


def record_length(fields):
    return sum(record_length(f["fields"]) * int(f.get("max", 1)) if is_list(f) else int(f["length"]) for f in fields
               if not is_list(f) or str(f.get("occurs", "variable")).lower() == "fixed") if fields else 0


def has_list(layout):
    return any(is_list(f) for f in layout or [])


def is_fixed_size(layout):
    return all(not is_list(f) or str(f.get("occurs", "variable")).lower() == "fixed" for f in layout or [])


def structure(layout, common=()):
    """단건 / 다건 / 조합. common = 공통 항목 이름(거래구분·거래번호·인터페이스ID·응답코드 등)."""
    if not has_list(layout):
        return "단건"
    counts = {f.get("count_field") for f in layout if is_list(f)}
    other = [f for f in layout if not is_list(f) and f["name"] not in counts and f["name"] not in common and not f.get("response")]
    return COMBO if other else "다건"


def rows_of(v):
    """반복 항목 값 → 행 목록 (JSON 글이면 풀어서)."""
    if v is None or v == "":
        return []
    if isinstance(v, str):
        try:
            v = json.loads(v)
        except ValueError:
            raise LayoutError(f"반복 항목 값이 목록이 아님: {v[:40]}")
    if isinstance(v, dict):
        v = [v]
    if not isinstance(v, list):
        raise LayoutError("반복 항목 값은 행 목록이어야 합니다")
    return [r if isinstance(r, dict) else {} for r in v]


def fill_counts(layout, values):
    """건수 항목이 비어 있으면 반복 행 수로 채운 새 사전을 돌려준다 (하위 반복도)."""
    out = dict(values)
    for f in layout:
        if is_list(f):
            rows = rows_of(out.get(f["name"]))
            out[f["name"]] = [fill_counts(f["fields"], r) for r in rows]
            cf = f.get("count_field")
            if cf and str(out.get(cf, "")).strip() == "":
                out[cf] = str(len(rows))
    names = [f["name"] for f in layout]                  # 레이아웃 순서 유지 (XML·JSON 항목 순서)
    return {**{n: out[n] for n in names if n in out}, **{k: v for k, v in out.items() if k not in names}}


def _field_bytes(f, v, encoding, strict, loose):
    name, length, typ = f["name"], int(f["length"]), f.get("type", "AN").upper()
    v = "" if v is None else str(v)
    if typ == "N":
        if v and not v.lstrip("-").isdigit() and strict and not loose:
            raise LayoutError(f"{name}: 숫자 필드에 숫자가 아닌 값 '{v}'")
        b = (v.rjust(length, "0") if v.lstrip("-").isdigit() or not loose else v).encode(encoding, errors="replace" if loose else "strict")
        if loose and len(b) < length:
            b = b + b" " * (length - len(b))
    else:
        b = v.encode(encoding, errors="replace" if loose else "strict")
        b = b + b" " * (length - len(b))
    if len(b) > length:
        if loose:
            return b
        if strict:
            raise LayoutError(f"{name}: 길이 초과 ({len(b)} > {length})")
        b = b[:length]
    return b


def _build(layout, values, encoding, strict, loose, out, path=""):
    for f in layout:
        if is_list(f):
            rows = rows_of(values.get(f["name"]))
            mx = int(f.get("max", 0) or 0)
            cf = f.get("count_field")
            if strict and not loose:
                if mx and len(rows) > mx:
                    raise LayoutError(f"{path}{f['name']}: 반복 {len(rows)}건 > 최대 {mx}건")
                cv = str(values.get(cf, "") if cf else "").strip()
                if cf and cv and (not cv.isdigit() or int(cv) != len(rows)):
                    raise LayoutError(f"{path}{cf}: 건수 {cv} ≠ 실제 행 {len(rows)}")
            for i, r in enumerate(rows):
                _build(f["fields"], r, encoding, strict, loose, out, f"{path}{f['name']}[{i + 1}].")
            if str(f.get("occurs", "variable")).lower() == "fixed" and mx > len(rows):
                for _ in range(mx - len(rows)):
                    _build(f["fields"], {}, encoding, False, False, out)
            continue
        try:
            out += _field_bytes(f, values.get(f["name"], f.get("default", "")), encoding, strict, loose)
        except LayoutError as e:
            raise LayoutError(path + str(e))


def build(layout, values, encoding="euc-kr", strict=True):
    out = bytearray()
    _build(layout, fill_counts(layout, values), encoding, strict, False, out)
    return bytes(out)


def build_loose(layout, values, encoding="euc-kr"):
    """형식 오류 테스트용: 길이를 넘는 값도 자르지 않고, 숫자 칸의 글자도 그대로, 건수 불일치도 그대로 넣는다."""
    out = bytearray()
    _build(layout, fill_counts(layout, values), encoding, False, True, out)
    return bytes(out)


def _parse(layout, data, pos, encoding, vals):
    for f in layout:
        if is_list(f):
            mx = int(f.get("max", 0) or 0)
            fixed = str(f.get("occurs", "variable")).lower() == "fixed"
            cf = f.get("count_field")
            if cf and str(vals.get(cf, "")).strip().isdigit():
                n = int(vals[cf])
            elif fixed:
                n = mx
            else:                                    # 건수 항목이 없으면 남은 길이로
                rl = record_length(f["fields"]) or 1
                n = max(0, (len(data) - pos) // rl)
            if mx:
                n = min(n, mx)
            rows = []
            for _ in range(n):
                if pos >= len(data):
                    break
                r = {}
                pos = _parse(f["fields"], data, pos, encoding, r)
                rows.append(r)
            if fixed and mx > n:                      # 빈 행 건너뛰기
                pos += record_length(f["fields"]) * (mx - n)
            vals[f["name"]] = rows
            continue
        length = int(f["length"])
        chunk = data[pos:pos + length]
        pos += length
        vals[f["name"]] = chunk.decode(encoding, errors="replace").strip()
    return pos


def parse(layout, data, encoding="euc-kr"):
    vals = {}
    _parse(layout, data, 0, encoding, vals)
    return vals


def total_length(layout):
    """고정 부분 길이 (가변 반복은 0건 기준). 길이 헤더가 없는 TCP에서 읽을 바이트 수."""
    return record_length(layout)


def flatten(layout, values, prefix=""):
    """점검·표시용: [(경로, 필드정의, 값)] — 반복 행은 records[1].amount 처럼."""
    out = []
    for f in layout:
        if is_list(f):
            rows = rows_of(values.get(f["name"])) if f["name"] in values else []
            out.append((prefix + f["name"], f, f"{len(rows)}행"))
            for i, r in enumerate(rows, 1):
                out += flatten(f["fields"], r, f"{prefix}{f['name']}[{i}].")
        else:
            out.append((prefix + f["name"], f, values.get(f["name"], None) if f["name"] in values else None))
    return out


COMMON_DEFAULT = ("txn_id", "if_id", "msg_type", "resp_code", "resp_msg", "test_flag")


def common_fields(pf=None):
    """공통 항목(거래고유번호·인터페이스ID·거래구분·응답코드·응답메시지·테스트플래그) 이름 집합."""
    pf = pf or {}
    out = {pf.get(k) for k in ("txn_id_field", "if_id_field", "msg_type_field", "code_field")} | set(COMMON_DEFAULT)
    return {x for x in out if x}


def parse_repeat(spec):
    """인터페이스 목록 '반복 항목' 칸: "amount, card_no 최대 50" → (["amount", "card_no"], 50). 비면 ([], 20)"""
    import re
    spec = str(spec or "")
    m = re.search(r"최대\s*(\d+)", spec)
    mx = int(m.group(1)) if m else 20
    spec = re.sub(r"최대\s*\d+", " ", spec)
    names = [x for x in re.split(r"[,\s/·]+", spec) if x]
    return names, mx


def derive(layout, struct, spec="", common=COMMON_DEFAULT):
    """레이아웃에 반복 항목(LIST)이 없는데 구조가 다건·조합이면, 반복 항목을 만들어 붙인 새 레이아웃을 돌려준다.
    - 반복할 항목: '반복 항목' 칸에 적은 이름들. 비어 있으면 다건 = 공통 항목을 뺀 전부, 조합 = 만들 수 없음(None)
    - 반복 항목 자리에 건수 항목 item_cnt(숫자 3자리)와 반복 묶음 items(XML 태그 item)가 들어간다
    바꿀 것이 없으면 None."""
    struct = norm_struct(struct)
    if not layout or struct not in ("다건", COMBO) or has_list(layout):
        return None
    names, mx = parse_repeat(spec)
    if not names:
        if struct != "다건":
            return None
        names = [f["name"] for f in layout if f["name"] not in common]
    names = [n for n in names if any(f["name"] == n for f in layout)]
    if not names:
        return None
    out, placed = [], False
    rep = [dict(f) for f in layout if f["name"] in names]
    for f in layout:
        if f["name"] in names:
            if not placed:
                out.append({"name": "item_cnt", "length": len(str(mx)) if mx >= 1000 else 3, "type": "N", "label": "반복 건수",
                            "desc": "비우면 행 수로 자동 채움"})
                out.append({"name": "items", "type": "LIST", "label": "반복 항목", "count_field": "item_cnt", "max": mx,
                            "item_tag": "item", "fields": rep, "_derived": True})
                placed = True
            continue
        out.append(f)
    return out
