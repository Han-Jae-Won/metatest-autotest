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
    return "조합" if other else "다건"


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
    return out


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
