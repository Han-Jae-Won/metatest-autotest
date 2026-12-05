package com.sample.fep.institution;

import java.util.List;

import org.springframework.context.annotation.Profile;
import org.springframework.dao.DataAccessException;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Repository;

/** 가상 대외기관 쪽 원장 (inst_ledger). FEP 원장과 맞춰 보는 '기관 대사' 연습용. */
@Repository
@Profile("institution")
public class InstitutionLedger {

    private final JdbcTemplate jdbc;

    public InstitutionLedger(JdbcTemplate jdbc) {
        this.jdbc = jdbc;
    }

    /** {status, resp_code} 또는 null */
    public String[] find(String txn) {
        List<String[]> r = jdbc.query("SELECT status, resp_code FROM inst_ledger WHERE txn_id = ?",
                (rs, i) -> new String[]{rs.getString(1), rs.getString(2)}, txn);
        return r.isEmpty() ? null : r.get(0);
    }

    /** 새 거래 기록. 이미 있으면 false */
    public boolean insert(String txn, String amount, String status, String code) {
        try {
            jdbc.update("INSERT INTO inst_ledger (txn_id, amount, status, resp_code, created_at) VALUES (?,?,?,?,?)",
                    txn, amount, status, code, System.currentTimeMillis());
            return true;
        } catch (DataAccessException e) {
            if (find(txn) != null) {
                return false;
            }
            throw e;
        }
    }

    public void cancel(String txn) {
        jdbc.update("UPDATE inst_ledger SET status = 'CANCELLED' WHERE txn_id = ?", txn);
    }

    public long count() {
        Long n = jdbc.queryForObject("SELECT COUNT(*) FROM inst_ledger", Long.class);
        return n == null ? 0 : n;
    }
}
