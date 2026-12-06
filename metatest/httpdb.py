"""HTTP로 원장 상태를 조회하는 DB-API 흉내 모듈 (샘플 서버 POST /ledger/status 용).

DB 파일에 직접 접근할 수 없을 때(도커 볼륨, 원격 서버) 대사에 쓴다. 설정 예:
  failover:
    db:
      driver: metatest.httpdb
      connect: {url: "http://127.0.0.1:9102/ledger/status"}
      query: "SELECT txn_id, status FROM ledger WHERE txn_id IN ({ids})"
query의 IN (...) 안에 든 거래번호만 뽑아 보낸다.
"""
import json
import re
import urllib.request

paramstyle = "qmark"


class _Cursor:
    def __init__(self, url, timeout):
        self.url, self.timeout, self.rows = url, timeout, []

    def execute(self, sql, params=None):
        m = re.search(r"IN\s*\((.*)\)", sql, re.S | re.I)
        ids = re.findall(r"'([^']*)'", m.group(1)) if m else []
        req = urllib.request.Request(self.url, json.dumps({"txn_ids": ids}).encode(),
                                     {"Content-Type": "application/json"}, method="POST")
        with urllib.request.urlopen(req, timeout=self.timeout) as r:
            self.rows = [tuple(x) for x in json.loads(r.read().decode() or "[]")]

    def fetchall(self):
        return self.rows

    def close(self):
        pass


class _Conn:
    def __init__(self, url, timeout=30):
        self.url, self.timeout = url, timeout

    def cursor(self):
        return _Cursor(self.url, self.timeout)

    def close(self):
        pass


def connect(url, timeout=30, **_):
    return _Conn(url, timeout)
