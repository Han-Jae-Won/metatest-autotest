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
    """인터페이스 ID로 설정을 찾는다. 없으면 'default' 항목을 쓴다."""
    ifs = cfg["interfaces"]
    conf = ifs.get(if_id) or ifs.get("default")
    if conf is None:
        raise KeyError(f"설정에 인터페이스 '{if_id}'(또는 default)가 없습니다")
    merged = dict(cfg["defaults"])
    merged.update(conf)
    return merged
