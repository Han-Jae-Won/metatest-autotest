"""거래 요청 필드 만들기와 판정 공통 함수."""
import itertools
import json
import os
import time

_seq = itertools.count(1)
_prefix = time.strftime("%m%d%H%M%S") + f"{os.getpid() % 100:02d}"


def new_txn_id(width=20):
    return (_prefix + f"{next(_seq):08d}")[:width].ljust(width, "0")


def parse_request(cell):
    """'요청 데이터' 칸: JSON 객체. 비어 있으면 None."""
    if cell is None or str(cell).strip() == "":
        return None
    try:
        d = json.loads(str(cell))
    except json.JSONDecodeError as e:
        raise ValueError(f"요청 데이터 JSON 오류: {e}")
    if not isinstance(d, dict):
        raise ValueError("요청 데이터는 JSON 객체여야 합니다")
    return d


def fill_fields(cfg, if_id, data):
    """요청 데이터에서 _로 시작하는 제어 키를 빼고, 거래고유번호 등 자동값을 채운다."""
    p = cfg.get("protocol_fields", {})
    fields = {k: v for k, v in data.items() if not k.startswith("_")}
    tid = p.get("txn_id_field")
    if tid and str(fields.get(tid, "{AUTO}")) in ("{AUTO}", ""):
        fields[tid] = new_txn_id(int(p.get("txn_id_length", 20)))
    if p.get("if_id_field") and p["if_id_field"] not in fields:
        fields[p["if_id_field"]] = if_id
    if p.get("msg_type_field") and p["msg_type_field"] not in fields and p.get("default_msg_type"):
        fields[p["msg_type_field"]] = p["default_msg_type"]
    return fields


def expected_match(expected, actual):
    """기대 응답코드 판정. 예: '00', '00|05', 'TIMEOUT', '!00'(00이 아니면 성공)."""
    expected = str(expected).strip()
    if expected.startswith("!"):
        # '!00' = 기관이 00이 아닌 응답코드를 회신. 무응답·연결 오류는 해당하지 않는다
        return actual not in expected[1:].split("|") + ["TIMEOUT", "CONN_ERROR", "BUILD_ERROR", "PARSE_ERROR"]
    return actual in [e.strip() for e in expected.split("|")]
