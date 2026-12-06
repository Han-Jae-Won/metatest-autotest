package com.sample.fep.fep;

import java.util.List;
import java.util.Map;

import org.springframework.context.annotation.Profile;
import org.springframework.dao.DataAccessException;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.core.RowMapper;
import org.springframework.stereotype.Repository;

/**
 * 거래 원장(ledger)과 중복 체크 테이블(txn_dedup).
 * 테스트 툴의 장애·복구 대사는 "SELECT txn_id, status FROM ledger WHERE txn_id IN (...)" 로 이 테이블을 읽는다.
 */
@Repository
@Profile("!institution")
public class LedgerRepository {

    public record Row(long seq, String txnId, String channel, String ifId, String msgType, String amount,
                      String cardNo, String status, String respCode, long createdAt, long updatedAt) {
    }

    private static final RowMapper<Row> MAPPER = (rs, i) -> new Row(rs.getLong("seq"), rs.getString("txn_id"),
            rs.getString("channel"), rs.getString("if_id"), rs.getString("msg_type"), rs.getString("amount"),
            rs.getString("card_no"), rs.getString("status"), rs.getString("resp_code"),
            rs.getLong("created_at"), rs.getLong("updated_at"));

    private final JdbcTemplate jdbc;

    public LedgerRepository(JdbcTemplate jdbc) {
        this.jdbc = jdbc;
    }

    /**
     * 거래고유번호 선점. 기본키 충돌이면 false (이미 들어온 거래).
     * DB마다 중복 키 예외 종류가 달라서, 실패하면 실제로 있는지 다시 확인한다.
     */
    public boolean tryReserve(String txnId) {
        try {
            jdbc.update("INSERT INTO txn_dedup (txn_id, created_at) VALUES (?, ?)", txnId, System.currentTimeMillis());
            return true;
        } catch (DataAccessException e) {
            Integer n = jdbc.queryForObject("SELECT COUNT(*) FROM txn_dedup WHERE txn_id = ?", Integer.class, txnId);
            if (n != null && n > 0) {
                return false;
            }
            throw e;
        }
    }

    public void insertPending(String channel, Map<String, String> f) {
        long now = System.currentTimeMillis();
        jdbc.update("INSERT INTO ledger (txn_id, channel, if_id, msg_type, amount, card_no, status, resp_code, "
                        + "created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
                f.get("txn_id"), channel, f.get("if_id"), f.get("msg_type"), f.get("amount"),
                mask(f.get("card_no")), "PENDING", null, now, now);
    }

    public boolean exists(String txnId) {
        Integer n = jdbc.queryForObject("SELECT COUNT(*) FROM ledger WHERE txn_id = ?", Integer.class, txnId);
        return n != null && n > 0;
    }

    public Row find(String txnId) {
        List<Row> rows = jdbc.query("SELECT * FROM ledger WHERE txn_id = ? ORDER BY seq", MAPPER, txnId);
        return rows.isEmpty() ? null : rows.get(0);
    }

    public List<Row> findAll(String txnId) {
        return jdbc.query("SELECT * FROM ledger WHERE txn_id = ? ORDER BY seq", MAPPER, txnId);
    }

    /** 거래번호 목록의 원장 상태 (행마다 하나). 500건씩 나눠 조회 */
    public List<List<String>> statuses(List<String> txnIds) {
        java.util.List<List<String>> out = new java.util.ArrayList<>();
        for (int i = 0; i < txnIds.size(); i += 500) {
            List<String> chunk = txnIds.subList(i, Math.min(i + 500, txnIds.size()));
            String in = String.join(",", java.util.Collections.nCopies(chunk.size(), "?"));
            out.addAll(jdbc.query("SELECT txn_id, status FROM ledger WHERE txn_id IN (" + in + ")",
                    (rs, n) -> List.of(rs.getString(1), rs.getString(2)), chunk.toArray()));
        }
        return out;
    }

    /** 현재 상태가 from 중 하나일 때만 바꾼다. 늦게 끝난 스레드가 확정된 결과를 덮어쓰지 않게 하려는 조건. */
    public int transition(String txnId, String to, String code, String... from) {
        String in = String.join(",", java.util.Collections.nCopies(from.length, "?"));
        java.util.List<Object> args = new java.util.ArrayList<>(java.util.Arrays.asList(to, code, System.currentTimeMillis(), txnId));
        args.addAll(List.of((Object[]) from));
        return jdbc.update("UPDATE ledger SET status = ?, resp_code = ?, updated_at = ? WHERE txn_id = ? AND status IN ("
                + in + ")", args.toArray());
    }

    /** 재조회 대상: UNKNOWN 이 된 지 minAgeMs 지난 것, 또는 PENDING 으로 60초 넘게 멈춘 것(처리 중 프로세스 종료) */
    public List<Row> unresolved(long minAgeMs, int limit) {
        long now = System.currentTimeMillis();
        return jdbc.query("SELECT * FROM ledger WHERE (status = 'UNKNOWN' AND updated_at < ?) "
                        + "OR (status = 'PENDING' AND updated_at < ?) ORDER BY seq",
                MAPPER, now - minAgeMs, now - 60_000).stream().limit(limit).toList();
    }

    public Map<String, Object> stats() {
        return jdbc.queryForMap("SELECT COUNT(*) AS total, "
                + "COALESCE(SUM(CASE WHEN status='APPROVED' THEN 1 ELSE 0 END),0) AS approved, "
                + "COALESCE(SUM(CASE WHEN status='REJECTED' THEN 1 ELSE 0 END),0) AS rejected, "
                + "COALESCE(SUM(CASE WHEN status='CANCELLED' THEN 1 ELSE 0 END),0) AS cancelled, "
                + "COALESCE(SUM(CASE WHEN status='UNKNOWN' THEN 1 ELSE 0 END),0) AS unknown, "
                + "COALESCE(SUM(CASE WHEN status='PENDING' THEN 1 ELSE 0 END),0) AS pending FROM ledger");
    }

    /** 카드번호 마스킹: 앞 6자리, 뒤 4자리만 남김 */
    static String mask(String card) {
        if (card == null || card.length() < 11) {
            return card;
        }
        return card.substring(0, 6) + "*".repeat(card.length() - 10) + card.substring(card.length() - 4);
    }
}
