package com.sample.fep.common;

import java.util.LinkedHashMap;
import java.util.Map;

/** 응답코드와 원장 상태값. 실제 기관 코드표가 없어 가정한 값이다. */
public final class Codes {

    private Codes() {
    }

    public static final String OK = "00";
    public static final String BAD_MSG_TYPE = "12";
    public static final String NO_ORIGINAL = "25";
    public static final String ALREADY_CANCELLED = "27";
    public static final String FORMAT_ERROR = "30";
    public static final String REJECTED = "51";
    public static final String TIMEOUT = "68";
    public static final String INSTITUTION_DOWN = "91";
    public static final String DUPLICATE = "94";

    // 거래구분 (msg_type)
    public static final String MT_APPROVE = "0200";
    public static final String MT_RETRANSMIT = "0201";
    public static final String MT_CANCEL = "0420";
    /** 거래 결과 조회 (FEP 재조회 배치 → 기관). 원거래가 없으면 25, 새 거래로 처리하지 않는다 */
    public static final String MT_INQUIRY = "0600";

    // 원장 상태
    public static final String PENDING = "PENDING";     // 기관 송신 전·응답 대기 중
    public static final String APPROVED = "APPROVED";
    public static final String REJECTED_ST = "REJECTED";
    public static final String CANCELLED = "CANCELLED";
    public static final String UNKNOWN = "UNKNOWN";     // 기관에 보냈으나 결과 모름 (재조회 대상)

    /** 요청 필드를 복사해 응답 필드를 만든다. msg_type 은 +10 (0200 → 0210) */
    public static Map<String, String> reply(Map<String, String> req, String code, String msg) {
        Map<String, String> r = new LinkedHashMap<>(req);
        String mt = req.getOrDefault("msg_type", MT_APPROVE);
        try {
            r.put("msg_type", String.format("%04d", Integer.parseInt(mt.isBlank() ? "200" : mt) + 10));
        } catch (NumberFormatException e) {
            r.put("msg_type", "9999");
        }
        r.put("resp_code", code);
        r.put("resp_msg", msg);
        return r;
    }
}
