package com.sample.fep.fep;

import java.util.LinkedHashMap;
import java.util.Map;

import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.slf4j.MDC;
import org.springframework.context.annotation.Profile;
import org.springframework.stereotype.Service;

import com.sample.fep.common.AppProperties;
import com.sample.fep.common.Codes;
import com.sample.fep.common.ControlState;
import com.sample.fep.common.ControlState.Mode;
import com.sample.fep.common.MessageLog;

import static com.sample.fep.common.Codes.*;

/**
 * 거래 처리 핵심 로직 (FEP·EAI 공통).
 *
 * <pre>
 * 0200 승인   : 중복 체크(txn_dedup 선점) → 원장 PENDING → 기관 송신 → 응답코드로 APPROVED/REJECTED
 *               기관 무응답 → 원장 UNKNOWN, 응답코드 68 (재조회 또는 망취소로 확정)
 * 0201 재전송 : 원거래가 확정이면 그 결과를 회신, 미확정이면 기관에 재조회, 원거래가 없으면 신규로 처리
 * 0420 취소   : 승인된 원거래만 기관에 취소 전문 → CANCELLED
 * </pre>
 */
@Service
@Profile("!institution")
public class TransactionService {

    private static final Logger log = LoggerFactory.getLogger(TransactionService.class);

    private final LedgerRepository ledger;
    private final ControlState control;
    private final MessageLog msgLog;
    private final AppProperties props;

    public TransactionService(LedgerRepository ledger, ControlState control, MessageLog msgLog, AppProperties props) {
        this.ledger = ledger;
        this.control = control;
        this.msgLog = msgLog;
        this.props = props;
    }

    public Map<String, String> handle(Map<String, String> req, Backend backend, String channel, long timeoutMs) {
        String mt = req.getOrDefault("msg_type", "");
        if (mt.isBlank()) {
            mt = MT_APPROVE;
            req.put("msg_type", mt);
        }
        String txn = req.getOrDefault("txn_id", "");
        MDC.put("txn", txn);
        try {
            if (txn.isBlank()) {
                return reply(req, FORMAT_ERROR, "거래고유번호 누락");
            }
            return switch (mt) {
                case MT_APPROVE -> approve(req, backend, channel, timeoutMs);
                case MT_RETRANSMIT -> retransmit(req, backend, channel, timeoutMs);
                case MT_CANCEL -> cancel(req, backend, timeoutMs);
                default -> reply(req, BAD_MSG_TYPE, "거래구분 오류");
            };
        } finally {
            MDC.remove("txn");
        }
    }

    /** 길이가 레이아웃과 다른 전문 */
    public Map<String, String> formatError(Map<String, String> req, int got, int expected) {
        log.warn("전문 길이 오류 txn={} 수신 {}바이트, 기대 {}바이트", req.get("txn_id"), got, expected);
        return reply(req, FORMAT_ERROR, "전문 포맷 오류");
    }

    // ---------------------------------------------------------------- 0200 승인
    private Map<String, String> approve(Map<String, String> req, Backend backend, String channel, long timeoutMs) {
        String txn = req.get("txn_id");
        Mode mode = control.mode();
        if (mode == Mode.RACEDUP) {
            // [결함 재현] 조회 후 저장: 조회와 저장 사이에 들어온 같은 거래를 막지 못한다
            if (ledger.exists(txn)) {
                return duplicate(req);
            }
            ControlState.sleep(20);
        } else if (!ledger.tryReserve(txn)) {
            return duplicate(req);
        }
        ledger.insertPending(channel, req);
        if (mode == Mode.BUGDUP) {
            ledger.insertPending(channel, req);   // [결함 재현] 원장 이중 기록
        }
        return relay(req, backend, timeoutMs);
    }

    private Map<String, String> duplicate(Map<String, String> req) {
        log.info("중복 거래 거절 txn={}", req.get("txn_id"));
        return reply(req, DUPLICATE, "중복 거래");
    }

    /** 기관에 보내고 결과로 원장을 확정한다. 승인·재조회 공통. */
    private Map<String, String> relay(Map<String, String> req, Backend backend, long timeoutMs) {
        String txn = req.get("txn_id");
        long t0 = System.currentTimeMillis();
        try {
            Map<String, String> res = backend.call(req, timeoutMs);
            String code = res.getOrDefault("resp_code", "");
            String status = OK.equals(code) ? APPROVED : REJECTED_ST;
            int n = ledger.transition(txn, status, code, PENDING, UNKNOWN);
            log.info("{} 응답 txn={} code={} {}ms → {}{}", backend.name(), txn, code,
                    System.currentTimeMillis() - t0, status, n == 0 ? " (이미 확정되어 원장 변경 없음)" : "");
            return reply(req, code, res.getOrDefault("resp_msg", ""));
        } catch (Backend.BackendUnavailableException e) {
            // 보내지 못했으므로 미처리 확정
            ledger.transition(txn, REJECTED_ST, INSTITUTION_DOWN, PENDING);
            log.error("{} 연결 불가 txn={}: {}", backend.name(), txn, e.getMessage());
            return reply(req, INSTITUTION_DOWN, "기관 연결 불가");
        } catch (Backend.BackendTimeoutException e) {
            int n = ledger.transition(txn, UNKNOWN, TIMEOUT, PENDING);
            log.warn("{} 무응답 txn={}: {} → {}", backend.name(), txn, e.getMessage(),
                    n > 0 ? "UNKNOWN" : "그사이 재전송으로 이미 확정됨");
            // 그사이 재전송(0201)으로 확정된 거래는 망취소하면 안 된다 (FEP 승인 / 기관 취소 불일치)
            if (n > 0 && "NET_CANCEL".equalsIgnoreCase(props.getFep().getTimeoutAction())) {
                Thread.ofVirtual().name("net-cancel-" + txn).start(() -> netCancel(req, backend, timeoutMs));
            }
            return reply(req, TIMEOUT, "기관 응답시간 초과");
        }
    }

    /** 망취소: 무응답 거래를 기관에 취소 요청해 '처리 안 됨'으로 맞춘다. */
    private void netCancel(Map<String, String> orig, Backend backend, long timeoutMs) {
        String txn = orig.get("txn_id");
        Map<String, String> req = new LinkedHashMap<>(orig);
        req.put("msg_type", MT_CANCEL);
        req.put("test_flag", "");
        msgLog.note("NETCNCL", txn, "망취소 발송");
        try {
            Map<String, String> res = backend.call(req, timeoutMs);
            String code = res.getOrDefault("resp_code", "");
            if (OK.equals(code) || NO_ORIGINAL.equals(code)) {
                ledger.transition(txn, CANCELLED, TIMEOUT, UNKNOWN);
                log.info("망취소 완료 txn={} (기관 응답 {})", txn, code);
            } else {
                log.error("망취소 거절 txn={} code={} → 수작업 확인 필요", txn, code);
            }
        } catch (Exception e) {
            log.error("망취소 실패 txn={}: {} → 재조회 배치가 확정", txn, e.getMessage());
        }
    }

    // ---------------------------------------------------------------- 0201 재전송
    private Map<String, String> retransmit(Map<String, String> req, Backend backend, String channel, long timeoutMs) {
        String txn = req.get("txn_id");
        LedgerRepository.Row row = ledger.find(txn);
        if (row == null) {
            log.info("재전송인데 원거래 없음 txn={} → 신규 거래로 처리", txn);
            return approve(req, backend, channel, timeoutMs);
        }
        switch (row.status()) {
            case APPROVED, REJECTED_ST, CANCELLED -> {
                log.info("재전송 txn={} → 원거래 결과 회신 {} {}", txn, row.status(), row.respCode());
                return reply(req, row.respCode(), "재전송 응답");
            }
            default -> {
                log.info("재전송 txn={} 원거래 {} → 기관 재조회", txn, row.status());
                return relay(req, backend, timeoutMs);
            }
        }
    }

    // ---------------------------------------------------------------- 0420 취소
    private Map<String, String> cancel(Map<String, String> req, Backend backend, long timeoutMs) {
        String txn = req.get("txn_id");
        LedgerRepository.Row row = ledger.find(txn);
        if (row == null) {
            return reply(req, NO_ORIGINAL, "원거래 없음");
        }
        if (CANCELLED.equals(row.status())) {
            return reply(req, ALREADY_CANCELLED, "이미 취소된 거래");
        }
        if (!APPROVED.equals(row.status())) {
            return reply(req, NO_ORIGINAL, "취소 불가 상태 " + row.status());
        }
        try {
            Map<String, String> res = backend.call(req, timeoutMs);
            String code = res.getOrDefault("resp_code", "");
            if (OK.equals(code)) {
                ledger.transition(txn, CANCELLED, row.respCode(), APPROVED);
                log.info("취소 완료 txn={}", txn);
                return reply(req, OK, "취소 완료");
            }
            return reply(req, code, res.getOrDefault("resp_msg", "취소 거절"));
        } catch (Backend.BackendUnavailableException e) {
            return reply(req, INSTITUTION_DOWN, "기관 연결 불가");
        } catch (Backend.BackendTimeoutException e) {
            log.warn("취소 전문 무응답 txn={} → 원장은 APPROVED 유지, 취소 재시도 필요", txn);
            return reply(req, TIMEOUT, "기관 응답시간 초과");
        }
    }

    private Map<String, String> reply(Map<String, String> req, String code, String msg) {
        return Codes.reply(req, code, msg);
    }
}
