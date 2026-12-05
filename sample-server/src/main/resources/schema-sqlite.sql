-- 중복 체크: 거래고유번호 선점 (기본키 충돌 = 중복 거래)
CREATE TABLE IF NOT EXISTS txn_dedup (
    txn_id     VARCHAR(40) PRIMARY KEY,
    created_at BIGINT NOT NULL
);

-- 거래 원장. txn_id 는 일부러 UNIQUE 를 걸지 않았다 (BUGDUP/RACEDUP 결함 재현 시 중복 행이 생겨야 대사에서 잡힌다)
CREATE TABLE IF NOT EXISTS ledger (
    seq        INTEGER PRIMARY KEY AUTOINCREMENT,
    txn_id     VARCHAR(40) NOT NULL,
    channel    VARCHAR(8),
    if_id      VARCHAR(20),
    msg_type   VARCHAR(4),
    amount     VARCHAR(20),
    card_no    VARCHAR(20),
    status     VARCHAR(12) NOT NULL,   -- PENDING / APPROVED / REJECTED / CANCELLED / UNKNOWN
    resp_code  VARCHAR(4),
    created_at BIGINT NOT NULL,        -- epoch ms
    updated_at BIGINT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_ledger_txn ON ledger (txn_id);
CREATE INDEX IF NOT EXISTS ix_ledger_status ON ledger (status, updated_at);

-- 가상 대외기관 원장 (institution 프로파일에서만 사용)
CREATE TABLE IF NOT EXISTS inst_ledger (
    txn_id     VARCHAR(40) PRIMARY KEY,
    amount     VARCHAR(20),
    status     VARCHAR(12) NOT NULL,
    resp_code  VARCHAR(4),
    created_at BIGINT NOT NULL
);
