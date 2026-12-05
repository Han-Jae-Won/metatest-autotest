package com.sample.fep.common;

import org.springframework.stereotype.Component;

/**
 * 관리 포트로 바꾸는 장애·결함 재현 상태.
 * 테스트 툴의 장애·복구(failover) 시나리오가 이 값을 바꿔 장애를 만든다.
 */
@Component
public class ControlState {

    public enum Mode {
        /** 정상 */
        NORMAL,
        /** 전문을 받기만 하고 처리·응답하지 않음 (프로세스 행) */
        BLACKHOLE,
        /** 처리는 끝냈는데 응답 직전에 연결이 끊김 (프로세스 비정상 종료 흉내) */
        DROPREPLY,
        /** 결함 재현: 원장에 같은 거래를 두 번 기록 */
        BUGDUP,
        /** 결함 재현: 중복 체크를 '조회 후 저장'으로 해서 동시 요청이 모두 승인됨 */
        RACEDUP
    }

    private volatile Mode mode = Mode.NORMAL;
    private volatile long delayMs = 0;

    public Mode mode() { return mode; }
    public void mode(Mode m) { this.mode = m; }
    public long delayMs() { return delayMs; }
    public void delayMs(long d) { this.delayMs = d; }

    public void reset() {
        mode = Mode.NORMAL;
        delayMs = 0;
    }

    public static void sleep(long ms) {
        if (ms <= 0) {
            return;
        }
        try {
            Thread.sleep(ms);
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
        }
    }
}
