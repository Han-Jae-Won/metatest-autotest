"""고정길이 전문 조립·분해.

레이아웃은 필드 목록이다: [{name, length, type}], type은 N(숫자, 앞 0 채움) 또는 AN(문자, 뒤 공백 채움).
길이는 인코딩된 바이트 수 기준이다(한글 EUC-KR 2바이트).
"""


class LayoutError(ValueError):
    pass


def build(layout, values, encoding="euc-kr", strict=True):
    out = bytearray()
    for f in layout:
        name, length, typ = f["name"], int(f["length"]), f.get("type", "AN").upper()
        v = values.get(name, f.get("default", ""))
        v = "" if v is None else str(v)
        if typ == "N":
            if v and not v.lstrip("-").isdigit() and strict:
                raise LayoutError(f"{name}: 숫자 필드에 숫자가 아닌 값 '{v}'")
            b = v.rjust(length, "0").encode(encoding)
        else:
            b = v.encode(encoding)
            b = b + b" " * (length - len(b))
        if len(b) > length:
            if strict:
                raise LayoutError(f"{name}: 길이 초과 ({len(b)} > {length})")
            b = b[:length]
        out += b
    return bytes(out)


def build_loose(layout, values, encoding="euc-kr"):
    """형식 오류 테스트용: 길이를 넘는 값도 자르지 않고, 숫자 칸의 글자도 그대로 넣는다 (전문 길이가 달라짐)."""
    out = bytearray()
    for f in layout:
        length, typ = int(f["length"]), f.get("type", "AN").upper()
        v = values.get(f["name"], f.get("default", ""))
        v = "" if v is None else str(v)
        b = v.encode(encoding, errors="replace")
        if len(b) < length:
            b = b"0" * (length - len(b)) + b if typ == "N" and v.lstrip("-").isdigit() else b + b" " * (length - len(b))
        out += b
    return bytes(out)


def parse(layout, data, encoding="euc-kr"):
    vals, pos = {}, 0
    for f in layout:
        length = int(f["length"])
        chunk = data[pos:pos + length]
        pos += length
        s = chunk.decode(encoding, errors="replace")
        vals[f["name"]] = s.strip()
    return vals


def total_length(layout):
    return sum(int(f["length"]) for f in layout)
