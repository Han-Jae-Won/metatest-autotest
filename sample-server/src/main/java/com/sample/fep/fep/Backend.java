package com.sample.fep.fep;

import java.util.Map;

/** 중계 대상 (대외기관 또는 대내 업무시스템). */
public interface Backend {

    /**
     * 요청을 보내고 응답 필드를 받는다.
     * @throws BackendUnavailableException 보내지도 못함 (연결 실패) → 거래는 처리되지 않은 것이 확실
     * @throws BackendTimeoutException     보냈지만 응답을 못 받음 → 상대가 처리했는지 모름
     */
    Map<String, String> call(Map<String, String> req, long timeoutMs)
            throws BackendUnavailableException, BackendTimeoutException;

    String name();

    class BackendUnavailableException extends Exception {
        public BackendUnavailableException(String msg) {
            super(msg);
        }
    }

    class BackendTimeoutException extends Exception {
        public BackendTimeoutException(String msg) {
            super(msg);
        }
    }
}
