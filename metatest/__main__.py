"""메타시스템 인터페이스 자동 테스트 툴.

사용법:
  python -m metatest simulate  -c config.yaml                     모의 기관 서버 실행
  python -m metatest generate  -c config.yaml -x 테스트.xlsx         인터페이스목록 → 테스트케이스 자동 생성
  python -m metatest functional -c config.yaml -x 테스트.xlsx        2단계 기능 테스트
  python -m metatest performance -c config.yaml -x 테스트.xlsx --scale 0.01   3단계 성능 테스트
  python -m metatest failover  -c config.yaml -x 테스트.xlsx         4단계 장애·복구 테스트
  python -m metatest all       -c config.yaml -x 테스트.xlsx         generate → 2 → 3 → 4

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
    ap.add_argument("command", choices=["simulate", "generate", "functional", "performance", "failover", "all"])
    ap.add_argument("-c", "--config", required=True, help="설정 파일 (.yaml/.json)")
    ap.add_argument("-x", "--excel", help="테스트 엑셀 파일 (Claude 시트에서 내려받은 .xlsx)")
    ap.add_argument("-o", "--out", help="결과를 다른 파일에 저장 (기본: 입력 파일에 덮어쓰고 백업 생성)")
    ap.add_argument("--only", help="수행할 ID만 (쉼표 구분, 예: TC-FEP-001,PT-03)")
    ap.add_argument("--pending", action="store_true", help="2단계: 성공 처리된 케이스는 건너뜀")
    ap.add_argument("--scale", type=float, default=1.0, help="3단계: 지속 시간 배율 (예: 0.01 = 1%로 줄여 시험 실행)")
    ap.add_argument("--results-dir", default="results")
    a = ap.parse_args(argv)
    cfg = load_config(a.config)

    if a.command == "simulate":
        from .simulator import serve
        try:
            asyncio.run(serve(cfg))
        except KeyboardInterrupt:
            pass
        return 0
    if not a.excel:
        ap.error("-x/--excel 엑셀 파일이 필요합니다")

    only = set(a.only.split(",")) if a.only else None
    book = Book(a.excel)
    report = {"started": dt.datetime.now().isoformat(timespec="seconds"), "excel": a.excel, "steps": {}}
    steps = ["generate", "functional", "performance", "failover"] if a.command == "all" else [a.command]
    for step in steps:
        print(f"[{step}]")
        if step == "generate":
            from . import generate
            report["steps"][step] = {"added": generate.run(cfg, book)}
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
    print(f"엑셀 저장: {out}")
    write_report(report, a.results_dir)
    return 0


def write_report(rep, d):
    os.makedirs(d, exist_ok=True)
    stamp = dt.datetime.now().strftime("%Y%m%d_%H%M%S")
    with open(os.path.join(d, f"run_{stamp}.json"), "w", encoding="utf-8") as f:
        json.dump(rep, f, ensure_ascii=False, indent=1, default=str)
    lines = [f"# 자동 테스트 실행 보고서 ({rep['started']})", "", f"- 엑셀: {rep['excel']}", ""]
    s = rep["steps"]
    if "generate" in s:
        lines += [f"## 케이스 자동 생성", "", f"추가된 케이스 {s['generate']['added']}건", ""]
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


if __name__ == "__main__":
    sys.exit(main())
