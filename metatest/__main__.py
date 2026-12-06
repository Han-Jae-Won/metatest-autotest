"""메타시스템 인터페이스 자동 테스트 툴.

사용법:
  python -m metatest simulate  -c config.yaml                     모의 기관 서버 실행
  python -m metatest generate  -c config.yaml -x 테스트.xlsx         인터페이스목록 → 테스트케이스 자동 생성
  python -m metatest functional -c config.yaml -x 테스트.xlsx        2단계 기능 테스트
  python -m metatest performance -c config.yaml -x 테스트.xlsx --scale 0.01   3단계 성능 테스트
  python -m metatest failover  -c config.yaml -x 테스트.xlsx         4단계 장애·복구 테스트
  python -m metatest all       -c config.yaml -x 테스트.xlsx         generate → 2 → 3 → 4
  python -m metatest burst     -c config.yaml --if IF-FEP-001 -n 30 --data "{\"amount\": 10000}"   동일 거래 동시 발사
  python -m metatest export-load -c config.yaml -x 테스트.xlsx --out-dir loadtest   JMeter .jmx / k6 스크립트 생성
  python -m metatest export-csv -x 테스트.xlsx --csv-dir csv폴더       (DRM 대응) 엑셀 → 시트별 CSV
  python -m metatest import-csv -x 테스트.xlsx --csv-dir csv폴더       (DRM 대응) CSV 결과 → 엑셀

테스트 DB (권장): -x 자리에 .db 파일을 주면 엑셀 대신 DB(SQLite)에서 읽고 결과도 DB에 쓴다.
  python -m metatest db-import -x 테스트.xlsx --db metatest.db       엑셀 → DB 가져오기 (--merge: 기존 행 유지, 같은 ID만 갱신)
  python -m metatest db-export --db metatest.db -o 내보내기.xlsx       DB → 엑셀 내보내기 (--group: 그 그룹만)
  python -m metatest db-load --db metatest.db --dataset sample        데이터 탑재 (sample=샘플 서버 연습, card=카드사 85개 IF)
  python -m metatest functional -c config.yaml -x metatest.db --group "샘플 서버 연습"   그룹 하나만 실행
  python -m metatest functional -c config.yaml -x metatest.db --server "샘플 서버 (도커)"   등록된 서버로 대상 변경

DRM: -x에 CSV 폴더를 주면 CSV로 처리하고, --excel-com을 주면 Windows의 Excel로 직접 열어 처리한다.

결과는 같은 엑셀 파일에 채워지고(실행 전 백업 생성), results 폴더에 실행 보고서(.md)와 상세 기록(.json)이 남는다.
"""
import argparse
import asyncio
import datetime as dt
import json
import os
import sys

from .config import load_config
from .excel_io import Book


def main(argv=None):
    ap = argparse.ArgumentParser(prog="metatest", description="메타시스템 인터페이스 자동 테스트 툴")
    ap.add_argument("command", choices=["simulate", "generate", "functional", "performance", "failover", "all",
                                                "burst", "export-load", "export-csv", "import-csv",
                                                "db-import", "db-export", "db-load"])
    ap.add_argument("-c", "--config", help="설정 파일 (.yaml/.json)")
    ap.add_argument("-x", "--excel", help="테스트 문서: 엑셀(.xlsx), CSV 폴더, 또는 테스트 DB(.db)")
    ap.add_argument("--db", help="테스트 DB 파일 (.db). -x 대신 써도 된다")
    ap.add_argument("--server", help="테스트 DB에 등록된 서버 이름 (설정 파일의 127.0.0.1·기본 포트를 이 서버 값으로 바꿈)")
    ap.add_argument("--merge", action="store_true", help="db-import: 기존 행을 지우지 않고 같은 ID만 갱신")
    ap.add_argument("--group", help="테스트 DB의 그룹 이름. 실행: 이 그룹만 / db-import·db-load: 이 그룹으로 넣음 / db-export: 이 그룹만")
    ap.add_argument("--what", default="cases", help="generate: 만들 것 (쉼표) cases=테스트 케이스, perf=성능 시나리오, dr=장애복구 시나리오")
    ap.add_argument("--dataset", choices=["sample", "card"], help="db-load: sample=샘플 서버 연습, card=카드사 85개 인터페이스")
    ap.add_argument("-o", "--out", help="결과를 다른 파일에 저장 (기본: 입력 파일에 덮어쓰고 백업 생성)")
    ap.add_argument("--only", help="수행할 ID만 (쉼표 구분, 예: TC-FEP-001,PT-03)")
    ap.add_argument("--pending", action="store_true", help="2단계: 성공 처리된 케이스는 건너뜀")
    ap.add_argument("--scale", type=float, default=1.0, help="3단계: 지속 시간 배율 (예: 0.01 = 1%로 줄여 시험 실행)")
    ap.add_argument("--results-dir", default="results")
    ap.add_argument("--excel-com", action="store_true", help="DRM 파일: Windows의 Excel로 직접 열어 처리 (pywin32 필요)")
    ap.add_argument("--csv-dir", help="export-csv/import-csv: CSV 폴더")
    ap.add_argument("--if", dest="if_id", help="burst: 인터페이스 ID")
    ap.add_argument("-n", type=int, default=30, help="burst: 동시 발사 건수 (기본 30)")
    ap.add_argument("--data", default="{}", help='burst: 요청 데이터 JSON (예: {"amount": 10000})')
    ap.add_argument("--out-dir", default="loadtest", help="export-load: 스크립트 저장 폴더")
    ap.add_argument("--tool", default="jmeter,k6", help="export-load: jmeter,k6 중 선택")
    ap.add_argument("--burst-if", help="export-load: 동시 발사 .jmx를 만들 인터페이스 (기본: 첫 번째)")
    ap.add_argument("--burst-n", type=int, default=30, help="export-load: 동시 발사 스레드 수")
    ap.add_argument("--modes", default="동기", help="export-load: 포함할 연동 방식 (쉼표, 예: 동기,비동기)")
    a = ap.parse_args(argv)

    if a.db and not a.excel:
        a.excel = a.db
    if a.command in ("db-import", "db-export", "db-load"):
        from .db import TestDB
        dbp = a.db or "metatest.db"
        db = TestDB(dbp)
        try:
            if a.command == "db-import":
                if not a.excel or a.excel == dbp:
                    ap.error("-x 가져올 엑셀 파일이 필요합니다")
                db.backup() if db.count("테스트케이스") else None
                n = db.import_excel(a.excel, replace=not a.merge, group=a.group or "기본")
                print(f"DB 저장: {dbp} 그룹 '{a.group or '기본'}' ({', '.join(f'{k} {v}행' for k, v in n.items())})")
            elif a.command == "db-load":
                from .datasets import load_dataset
                if not a.dataset:
                    ap.error("--dataset sample 또는 card 를 고르세요")
                db.backup() if db.count("테스트케이스") else None
                g, n = load_dataset(db, a.dataset, a.group, replace=not a.merge)
                print(f"탑재: {dbp} 그룹 '{g}' ({', '.join(f'{k} {v}행' for k, v in n.items())})")
            else:
                out = a.out or os.path.splitext(dbp)[0] + "_내보내기.xlsx"
                db.export_excel(out, a.group)
                print(f"엑셀 저장: {out}")
        finally:
            db.close()
        return 0
    if a.command in ("export-csv", "import-csv"):
        from .excel_io import export_csv, import_csv
        if not (a.excel and a.csv_dir):
            ap.error("-x 엑셀 파일과 --csv-dir 폴더가 필요합니다")
        if a.command == "export-csv":
            export_csv(a.excel, a.csv_dir)
            print(f"CSV 저장: {a.csv_dir}")
        else:
            n = import_csv(a.csv_dir, a.excel, a.out)
            print(f"엑셀 저장: {a.out or a.excel} (바뀐 칸 {n}개)")
        return 0
    if not a.config:
        ap.error("-c/--config 설정 파일이 필요합니다")
    cfg = load_config(a.config)
    if a.server:
        from .db import TestDB, apply_server, is_db_path
        if not is_db_path(a.excel):
            ap.error("--server는 테스트 DB(-x 또는 --db에 .db)와 함께 써야 합니다")
        db = TestDB(a.excel)
        srv = db.server(a.server)
        db.close()
        if not srv:
            ap.error(f"테스트 DB에 '{a.server}' 서버가 없습니다")
        apply_server(cfg, srv)
        print(f"대상 서버: {a.server} ({srv.get('호스트')})")

    if a.command == "burst":
        from .burst import fire
        from .db import TestDB, apply_if_servers, is_db_path
        if is_db_path(a.excel):                      # 인터페이스 목록의 '대상 서버'
            db = TestDB(a.excel)
            apply_if_servers(cfg, db, {**db.interface_servers(), **db.interface_servers(a.group)})
            db.close()
        if not a.if_id:
            ap.error("--if 인터페이스 ID가 필요합니다")
        s = asyncio.run(fire(cfg, a.if_id, json.loads(a.data), a.n))
        print(json.dumps({k: v for k, v in s.items() if k != "summary"}, ensure_ascii=False))
        return 0 if s["verdict"] == "BURST_OK" else 1

    if a.command == "simulate":
        from .simulator import serve
        try:
            asyncio.run(serve(cfg))
        except KeyboardInterrupt:
            pass
        return 0
    if not a.excel:
        ap.error("-x/--excel 엑셀 파일이 필요합니다")

    from .backends import DrmError
    from .db import DbBook, is_db_path
    try:
        book = DbBook(a.excel, a.group) if is_db_path(a.excel) else Book(a.excel, com=a.excel_com)
    except DrmError as e:
        print(e, file=sys.stderr)
        return 2
    from .config import apply_formats
    apply_formats(cfg, book)
    try:
        if a.command == "export-load":
            from .loadgen import export
            export(cfg, book, a.out_dir, tuple(a.tool.split(",")), a.burst_if, a.burst_n, tuple(a.modes.split(",")))
            return 0
        return run_steps(a, cfg, book)
    finally:
        book.close()


def run_steps(a, cfg, book):
    only = set(a.only.split(",")) if a.only else None
    report = {"started": dt.datetime.now().isoformat(timespec="seconds"), "excel": a.excel, "steps": {}}
    steps = ["generate", "functional", "performance", "failover"] if a.command == "all" else [a.command]
    for step in steps:
        print(f"[{step}]")
        if step == "generate":
            from . import generate, scenario_gen
            what = [w.strip() for w in (a.what if a.command == "generate" else "cases").split(",")]
            added = generate.run(cfg, book) if "cases" in what else 0
            sc = scenario_gen.run(cfg, book, what) if {"perf", "dr"} & set(what) else {"perf": 0, "dr": 0}
            print(f"  추가: 케이스 {added}건, 성능 시나리오 {sc['perf']}개, 장애복구 시나리오 {sc['dr']}개")
            report["steps"][step] = {"added": added, "perf": sc["perf"], "dr": sc["dr"]}
        elif step == "functional":
            from . import functional
            stats, recs = functional.run(cfg, book, a.pending, only)
            report["steps"][step] = {"stats": stats, "cases": recs}
            print(f"  합계: {stats}")
        elif step == "performance":
            from . import performance
            report["steps"][step] = performance.run(cfg, book, a.scale, only)
        elif step == "failover":
            from . import failover
            report["steps"][step] = failover.run(cfg, book, only)
        book.save(a.out)   # 단계마다 저장해 중간에 멈춰도 결과가 남게 한다
    out = a.out or a.excel
    print(("DB 저장: " if getattr(book, "kind", "") == "db" else "엑셀 저장: ") + str(out))
    path = write_report(report, a.results_dir)
    if getattr(book, "kind", "") == "db":
        db = book.db
        summ = {}
        st = report["steps"]
        if "functional" in st:
            summ["기능"] = st["functional"]["stats"]
        if "performance" in st:
            summ["성능"] = [{"id": p["id"], "tps": round(p["tps"], 1)} for p in st["performance"]]
        if "failover" in st:
            summ["장애복구"] = [{"id": p["id"], "대사": p["match"]} for p in st["failover"]]
        if "generate" in st:
            summ["생성"] = st["generate"]["added"]
        rid = db.add_run(a.command, cfg.get("_server"), report["started"].replace("T", " "), a.group)
        fails = summ.get("기능", {}).get("실패", 0) + sum(1 for p in summ.get("장애복구", []) if p["대사"] == "불일치")
        db.finish_run(rid, "실패 있음" if fails else "완료", summ, path)
    return 0


def write_report(rep, d):
    os.makedirs(d, exist_ok=True)
    stamp = dt.datetime.now().strftime("%Y%m%d_%H%M%S")
    with open(os.path.join(d, f"run_{stamp}.json"), "w", encoding="utf-8") as f:
        json.dump(rep, f, ensure_ascii=False, indent=1, default=str)
    lines = [f"# 자동 테스트 실행 보고서 ({rep['started']})", "", f"- 테스트 문서: {rep['excel']}", ""]
    s = rep["steps"]
    if "generate" in s:
        g = s["generate"]
        lines += ["## 자동 생성", "", f"추가: 테스트 케이스 {g['added']}건, 성능 시나리오 {g.get('perf', 0)}개, "
                                    f"장애복구 시나리오 {g.get('dr', 0)}개", ""]
    if "functional" in s:
        st = s["functional"]["stats"]
        lines += ["## 2단계 기능 테스트", "", f"성공 {st['성공']}건, 실패 {st['실패']}건, 건너뜀 {st['건너뜀']}건", "",
                  "| TC ID | 결과 | 기대 | 실제 |", "| --- | --- | --- | --- |"]
        lines += [f"| {c['tc']} | {c['verdict']} | {c['expected']} | {c['actual']} |" for c in s["functional"]["cases"]]
        lines.append("")
    if "performance" in s:
        lines += ["## 3단계 성능 테스트", "", "| 시나리오 | TPS | 평균(ms) | 95%(ms) | 오류율 | 관찰 |", "| --- | --- | --- | --- | --- | --- |"]
        for p in s["performance"]:
            lines.append(f"| {p['id']} | {p['tps']:.1f} | {p['avg_ms'] or 0:.1f} | {p['p95_ms'] or 0:.1f} | "
                         f"{(p['error_rate'] or 0):.3%} | {p['note']} |")
        lines.append("")
    if "failover" in s:
        lines += ["## 4단계 장애·복구 테스트", "", "| 시나리오 | 구간 거래 | 확정 | 불명 | 중복 | 유실 | 복구(초) | 대사 |",
                  "| --- | --- | --- | --- | --- | --- | --- | --- |"]
        for p in s["failover"]:
            lines.append(f"| {p['id']} | {p['G']} | {p['H']} | {p['I']} | {p['J']} | {p['K']} | {p['L']} | {p['match'] or '-'} |")
    path = os.path.join(d, f"run_{stamp}.md")
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    print(f"보고서: {path}")
    return path


if __name__ == "__main__":
    sys.exit(main())
