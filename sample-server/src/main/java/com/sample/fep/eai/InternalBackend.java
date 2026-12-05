package com.sample.fep.eai;

import java.util.Map;
import java.util.concurrent.ConcurrentHashMap;

import org.springframework.context.annotation.Profile;
import org.springframework.stereotype.Component;

import com.sample.fep.common.AppProperties;
import com.sample.fep.common.Codes;
import com.sample.fep.common.ControlState;
import com.sample.fep.common.MessageLog;
import com.sample.fep.fep.Backend;

/**
 * EAI 뒤의 대내 업무시스템(카드 승인계 등)을 대신하는 내장 스텁. 메모리에 거래 결과를 둔다.
 * 응답 규칙은 가상 대외기관과 같다 (test_flag E1 거절, TO 처리 후 무응답, TA 무처리·무응답, DL 지연).
 */
@Component
@Profile("!institution")
public class InternalBackend implements Backend {

    private final Map<String, String[]> store = new ConcurrentHashMap<>();   // txn → {status, code}
    private final AppProperties props;
    private final MessageLog msgLog;

    public InternalBackend(AppProperties props, MessageLog msgLog) {
        this.props = props;
        this.msgLog = msgLog;
    }

    @Override
    public String name() {
        return "대내 업무시스템";
    }

    @Override
    public Map<String, String> call(Map<String, String> req, long timeoutMs) throws BackendTimeoutException {
        String txn = req.get("txn_id");
        String flag = req.getOrDefault("test_flag", "");
        String mt = req.getOrDefault("msg_type", Codes.MT_APPROVE);
        msgLog.json("BK-REQ", txn, req);
        if ("TA".equals(flag)) {
            ControlState.sleep(timeoutMs);
            throw new BackendTimeoutException("업무시스템 무응답");
        }
        if ("DL".equals(flag)) {
            ControlState.sleep(props.getInstitution().getDelayFlagMs());
        }
        String[] r;
        if (Codes.MT_INQUIRY.equals(mt)) {
            r = store.get(txn);
            return r == null ? res(req, Codes.NO_ORIGINAL, "원거래 없음") : res(req, r[1], "조회 응답 " + r[0]);
        }
        if (Codes.MT_RETRANSMIT.equals(mt) && store.containsKey(txn)) {
            r = store.get(txn);
            return res(req, r[1], "재조회 응답");
        }
        if (Codes.MT_CANCEL.equals(mt)) {
            r = store.get(txn);
            if (r != null && Codes.APPROVED.equals(r[0])) {
                store.put(txn, new String[]{Codes.CANCELLED, r[1]});
                return res(req, Codes.OK, "취소 완료");
            }
            return res(req, Codes.NO_ORIGINAL, "원거래 없음");
        }
        if (store.putIfAbsent(txn, new String[]{Codes.APPROVED, Codes.OK}) != null) {
            return res(req, Codes.DUPLICATE, "중복 거래");
        }
        if ("E1".equals(flag)) {
            store.put(txn, new String[]{Codes.REJECTED_ST, Codes.REJECTED});
            return res(req, Codes.REJECTED, "승인 거절");
        }
        if ("TO".equals(flag)) {
            ControlState.sleep(timeoutMs);
            throw new BackendTimeoutException("업무시스템 응답 유실");
        }
        return res(req, Codes.OK, "정상 처리");
    }

    private Map<String, String> res(Map<String, String> req, String code, String msg) {
        Map<String, String> r = Codes.reply(req, code, msg);
        msgLog.json("BK-RES", req.get("txn_id"), r);
        return r;
    }
}
