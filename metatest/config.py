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
    import copy
    import fnmatch
    srv = (cfg.get("_if_servers") or {}).get(if_id)        # 인터페이스 목록의 '대상 서버' (비면 기본 서버)
    ifs = (cfg.get("_raw") or cfg)["interfaces"] if srv else cfg["interfaces"]
    conf = ifs.get(if_id)
    if conf is None:
        conf = next((v for k, v in ifs.items() if any(ch in k for ch in "*?[") and fnmatch.fnmatch(if_id, k)), None)
    conf = conf or ifs.get("default")
    if conf is None:
        raise KeyError(f"설정에 인터페이스 '{if_id}'(또는 default)가 없습니다")
    merged = dict(cfg["defaults"])
    merged.update(copy.deepcopy(conf))
    if srv:
        from .db import remap
        remap(merged, srv)
        merged["_server"] = srv.get("이름")
    if "url" in merged:
        merged["url"] = merged["url"].replace("{IF_ID}", if_id)
    # 인터페이스 목록의 '엔드포인트'·'HTTP 메서드' (HTTP 연계만). 경로(/로 시작)면 설정 url의 주소·포트에 붙이고, http로 시작하면 그대로
    ep, method = (cfg.get("_if_http") or {}).get(if_id, ("", ""))
    if method:
        merged["method"] = method
    if ep:
        apply_endpoint(merged, ep, if_id, srv or cfg.get("_server_info"))
    # 인터페이스 목록의 요청·응답 구조가 다건·조합인데 레이아웃에 반복 항목이 없으면, '반복 항목' 칸으로 반복 묶음을 만든다
    st = (cfg.get("_if_struct") or {}).get(if_id)
    if st:
        from . import layout as L
        lays = cfg.setdefault("layouts", {})
        base_req = merged.get("request_layout")
        base_res = merged.get("response_layout") or base_req
        common = L.common_fields(cfg.get("protocol_fields"))
        for key, base, struct in (("request_layout", base_req, st[0]), ("response_layout", base_res, st[1])):
            if not base:
                continue
            merged[key] = base
            d = L.derive(lays.get(base), struct, st[2], common)
            if d:
                name = f"{base}@{if_id}:{'req' if key == 'request_layout' else 'res'}"
                lays[name] = d
                merged[key] = name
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
    cfg["_if_http"] = {}
    cfg["_if_http_check"] = True                     # 인터페이스 목록이 있으면 HTTP 인터페이스의 엔드포인트·방식을 검사
    if t.has("엔드포인트") or t.has("HTTP 메서드"):
        for r in t.rows():
            iid = str(t.get(r, "인터페이스 ID") or "").strip()
            e = str((t.get(r, "엔드포인트", "") if t.has("엔드포인트") else "") or "").strip()
            m = str((t.get(r, "HTTP 메서드", "") if t.has("HTTP 메서드") else "") or "").strip().upper()
            if iid and (e or m):
                cfg["_if_http"][iid] = (e, m)
    cfg["_if_struct"] = {}
    for r in t.rows():
        iid = str(t.get(r, "인터페이스 ID") or "").strip()
        if iid:
            g = (lambda c: (t.get(r, c, "") or "") if t.has(c) else "")
            cfg["_if_struct"][iid] = (g("요청 구조"), g("응답 구조"), g("반복 항목"))
    # 인터페이스 목록의 '대상 서버' (테스트 DB에 등록된 서버 이름)
    db = getattr(book, "db", None)
    if db is not None and t.has("대상 서버"):
        m = {str(t.get(r, "인터페이스 ID") or "").strip(): str(t.get(r, "대상 서버", "") or "").strip() for r in t.rows()}
        from .db import apply_if_servers
        missing = apply_if_servers(cfg, db, {k: v for k, v in m.items() if k and v})
        for name in missing:
            print(f"[경고] 대상 서버 '{name}'가 등록되어 있지 않아 기본 서버로 보냅니다")
        by = {}
        for iid, srv in cfg["_if_servers"].items():
            by.setdefault(srv.get("이름"), []).append(iid)
        for name, ids in by.items():
            ids.sort()
            print(f"대상 서버 '{name}': 인터페이스 {len(ids)}개 ({', '.join(ids[:5])}{' 외' if len(ids) > 5 else ''})")
    return len(out)


def http_missing(cfg, if_id, conf=None):
    """TCP가 아닌(HTTP) 인터페이스인데 인터페이스 목록의 엔드포인트나 HTTP 메서드가 비어 있으면 '실행 불가' 사유, 아니면 None.
    인터페이스 목록을 읽은 경우(cfg["_if_http_check"])에만 검사한다."""
    if not cfg.get("_if_http_check"):
        return None
    try:
        conf = conf or interface_conf(cfg, if_id)
    except KeyError:
        return None
    if str(conf.get("protocol", "tcp")).lower() == "tcp":
        return None
    ep, m = (cfg.get("_if_http") or {}).get(if_id, ("", ""))
    miss = [n for n, v in (("엔드포인트", ep), ("HTTP 메서드", m)) if not str(v or "").strip()]
    if not miss:
        return None
    return (f"실행 불가: {if_id} {'·'.join(miss)} 미지정 "
            "(TCP가 아닌 인터페이스는 인터페이스 목록에 엔드포인트와 HTTP 메서드를 채워야 실행합니다)")


def apply_endpoint(conf, ep, if_id, server_info=None):
    """HTTP 연계의 url을 엔드포인트로 바꾼다 (제자리). 경로(/api/x)면 지금 url의 주소·포트에 붙이고, http로 시작하면 그대로
    (127.0.0.1·기본 포트는 server_info 서버 값으로). TCP 연계는 그대로."""
    ep = str(ep or "").strip()
    if not ep or str(conf.get("protocol", "tcp")).lower() != "http":
        return conf
    from urllib.parse import urlsplit
    if ep.lower().startswith(("http://", "https://")):
        url = ep
        if server_info:
            from .db import remap
            url = remap(url, server_info)
    else:
        u = urlsplit(conf.get("url") or "http://127.0.0.1:9102/")
        url = f"{u.scheme}://{u.netloc}" + (ep if ep.startswith("/") else "/" + ep)
    conf["url"] = url.replace("{IF_ID}", if_id)
    return conf
