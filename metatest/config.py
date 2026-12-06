"""설정 파일(YAML 또는 JSON) 로드."""
import json
import os


def load_config(path):
    with open(path, encoding="utf-8") as f:
        text = f.read()
    if path.lower().endswith((".yaml", ".yml")):
        import yaml  # PyYAML
        cfg = yaml.safe_load(text)
    else:
        cfg = json.loads(text)
    cfg.setdefault("tester", "autotest")
    cfg.setdefault("defaults", {})
    cfg["defaults"].setdefault("timeout_sec", 5)
    cfg["defaults"].setdefault("encoding", "euc-kr")
    cfg.setdefault("interfaces", {})
    cfg.setdefault("layouts", {})
    cfg["_base_dir"] = os.path.dirname(os.path.abspath(path))
    return cfg


def interface_conf(cfg, if_id):
    """인터페이스 ID로 설정을 찾는다. 정확한 ID → 와일드카드(예: IF-EAI-*) → default 순서.
    url 안의 {IF_ID}는 인터페이스 ID로 바뀐다."""
    import fnmatch
    ifs = cfg["interfaces"]
    conf = ifs.get(if_id)
    if conf is None:
        conf = next((v for k, v in ifs.items() if any(ch in k for ch in "*?[") and fnmatch.fnmatch(if_id, k)), None)
    conf = conf or ifs.get("default")
    if conf is None:
        raise KeyError(f"설정에 인터페이스 '{if_id}'(또는 default)가 없습니다")
    merged = dict(cfg["defaults"])
    merged.update(conf)
    if "url" in merged:
        merged["url"] = merged["url"].replace("{IF_ID}", if_id)
    # 인터페이스 목록의 '요청 형식'·'응답 형식'(JSON/XML/전문)이 있으면 설정 파일 값보다 우선
    from .msgformat import norm
    req, res = (cfg.get("_if_formats") or {}).get(if_id, (None, None))
    if norm(req):
        merged["request_format"] = norm(req)
    if norm(res):
        merged["response_format"] = norm(res)
    return merged


def apply_formats(cfg, book):
    """테스트 문서(엑셀·DB)의 인터페이스 목록에서 요청·응답 형식을 읽어 cfg에 넣는다."""
    from . import excel_io as X
    try:
        t = book.table(X.SHEET_IFS, "인터페이스 ID")
    except Exception:
        return 0
    out = {}
    for r in t.rows():
        iid = str(t.get(r, "인터페이스 ID") or "").strip()
        if iid:
            out[iid] = (t.get(r, "요청 형식", None) if t.has("요청 형식") else None,
                        t.get(r, "응답 형식", None) if t.has("응답 형식") else None)
    cfg["_if_formats"] = out
    return len(out)
