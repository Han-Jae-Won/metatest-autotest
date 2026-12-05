package com.sample.fep.common;

import java.util.Map;

import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.stereotype.Component;

/**
 * 전문 로그. logs/*-message.log 에 송수신 전문을 원문 그대로 남긴다.
 * 결함 원인 분석 때 "툴이 보낸 값 / FEP가 받은 값 / 기관에 보낸 값 / 기관이 준 값"을 맞춰 보는 용도.
 */
@Component
public class MessageLog {

    private static final Logger MSG = LoggerFactory.getLogger("MSG");
    private final Layout layout;

    public MessageLog(Layout layout) {
        this.layout = layout;
    }

    /** dir 예: IN(툴→FEP), OUT(FEP→툴), INST-REQ(FEP→기관), INST-RES(기관→FEP) */
    public void raw(String dir, String txnId, byte[] body) {
        MSG.info("{} txn={} len={} [{}]", String.format("%-8s", dir), txnId, body.length, layout.raw(body));
    }

    public void json(String dir, String txnId, Map<String, ?> body) {
        MSG.info("{} txn={} {}", String.format("%-8s", dir), txnId, body);
    }

    public void note(String dir, String txnId, String text) {
        MSG.info("{} txn={} {}", String.format("%-8s", dir), txnId, text);
    }
}
