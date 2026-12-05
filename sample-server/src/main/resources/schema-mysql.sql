CREATE TABLE IF NOT EXISTS txn_dedup (
    txn_id     VARCHAR(40) PRIMARY KEY,
    created_at BIGINT NOT NULL
);
CREATE TABLE IF NOT EXISTS ledger (
    seq        BIGINT AUTO_INCREMENT PRIMARY KEY,
    txn_id     VARCHAR(40) NOT NULL,
    channel    VARCHAR(8),
    if_id      VARCHAR(20),
    msg_type   VARCHAR(4),
    amount     VARCHAR(20),
    card_no    VARCHAR(20),
    status     VARCHAR(12) NOT NULL,
    resp_code  VARCHAR(4),
    created_at BIGINT NOT NULL,
    updated_at BIGINT NOT NULL,
    INDEX ix_ledger_txn (txn_id),
    INDEX ix_ledger_status (status, updated_at)
);
CREATE TABLE IF NOT EXISTS inst_ledger (
    txn_id     VARCHAR(40) PRIMARY KEY,
    amount     VARCHAR(20),
    status     VARCHAR(12) NOT NULL,
    resp_code  VARCHAR(4),
    created_at BIGINT NOT NULL
);
