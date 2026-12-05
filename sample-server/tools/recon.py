"""FEP 원장(fep-ledger.db)과 가상 대외기관 원장(institution.db)을 거래고유번호로 맞춰 본다 (기관 대사 연습).

사용: python tools/recon.py [data 폴더]   (기본 ./data)
"""
import sqlite3
import sys
from collections import Counter
from pathlib import Path

d = Path(sys.argv[1] if len(sys.argv) > 1 else "data")
fep = {}
for tid, st, code in sqlite3.connect(d / "fep-ledger.db").execute(
        "SELECT txn_id, status, resp_code FROM ledger WHERE channel = 'FEP' ORDER BY seq"):
    fep.setdefault(tid, []).append((st, code))
inst = {tid: (st, code) for tid, st, code in sqlite3.connect(d / "institution.db").execute(
    "SELECT txn_id, status, resp_code FROM inst_ledger")}

# 기관이 처리하지 않은 것이 정상인 FEP 상태: 기관 연결 불가(91)로 거절, 기관이 '원거래 없음'(25) 확인
NOT_SENT = {("REJECTED", "91"), ("REJECTED", "25")}
issues = Counter()
samples = {}
for tid, rows in fep.items():
    st, code = rows[0]
    i = inst.get(tid)
    if len(rows) > 1:
        k = "FEP 원장 중복 행"
    elif st in ("PENDING", "UNKNOWN"):
        k = f"FEP 미확정({st})"
    elif i is None:
        k = None if (st, code) in NOT_SENT or code == "94" else "기관에 없음"
    elif i[0] != st:
        k = f"상태 불일치 FEP {st} / 기관 {i[0]}"
    else:
        k = None
    if k:
        issues[k] += 1
        samples.setdefault(k, tid)
only_inst = [t for t in inst if t not in fep]
if only_inst:
    issues["기관에만 있음"] = len(only_inst)
    samples["기관에만 있음"] = only_inst[0]

print(f"FEP 거래 {len(fep)}건, 기관 거래 {len(inst)}건")
if not issues:
    print("대사 일치")
for k, n in issues.most_common():
    print(f"  {k}: {n}건 (예: {samples[k]})")
sys.exit(1 if issues else 0)
