package com.sample.fep.institution;

import java.io.BufferedInputStream;
import java.io.BufferedOutputStream;
import java.io.EOFException;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.Socket;
import java.util.Map;

import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.context.SmartLifecycle;
import org.springframework.context.annotation.Profile;
import org.springframework.stereotype.Component;

import com.sample.fep.common.AdminServer;
import com.sample.fep.common.AppProperties;
import com.sample.fep.common.Codes;
import com.sample.fep.common.ControlState;
import com.sample.fep.common.ControlState.Mode;
import com.sample.fep.common.Frame;
import com.sample.fep.common.Layout;
import com.sample.fep.common.MessageLog;
import com.sample.fep.common.TcpListener;

import static com.sample.fep.common.Codes.*;

/**
 * 가상 대외기관 (카드 승인 기관 역할). FEP와 같은 고정길이 전문을 받는다.
 *
 * test_flag: E1 = 승인 거절(51), TO = 승인은 하고 응답 안 함, TA = 처리도 응답도 안 함, DL = 지연 응답
 * msg_type : 0200 승인, 0201 재전송(원거래 결과 회신, 없으면 신규 처리), 0420 취소, 0600 결과 조회(없으면 25)
 * 관리 포트(기본 9201): NORMAL | DOWN | UP | BLACKHOLE | DELAY ms | DROPREPLY | STATUS
 */
@Component
@Profile("institution")
public class InstitutionServer implements SmartLifecycle {

    private static final Logger log = LoggerFactory.getLogger(InstitutionServer.class);

    private final AppProperties props;
    private final Layout layout;
    private final InstitutionLedger ledger;
    private final ControlState control;
    private final MessageLog msgLog;
    private final TcpListener listener;
    private final AdminServer admin;
    private volatile boolean running;
    /** 웹 서버가 없는 프로파일이라 가상 스레드(데몬)만 남으면 JVM이 끝난다. 일반 스레드 하나로 붙잡아 둔다. */
    private final java.util.concurrent.CountDownLatch keepAlive = new java.util.concurrent.CountDownLatch(1);

    public InstitutionServer(AppProperties props, Layout layout, InstitutionLedger ledger, ControlState control,
                             MessageLog msgLog) {
        this.props = props;
        this.layout = layout;
        this.ledger = ledger;
        this.control = control;
        this.msgLog = msgLog;
        AppProperties.Institution ip = props.getInstitution();
        this.listener = new TcpListener("INST", ip.getBind(), ip.getPort(), this::serve);
        this.admin = new AdminServer("INST", props.getAdminBind(), ip.getAdminPort(), this::command);
    }

    /** 응답 코드·메시지, null 이면 응답하지 않음 */
    String[] process(Map<String, String> f) {
        String mt = f.getOrDefault("msg_type", MT_APPROVE);
        String txn = f.get("txn_id");
        String flag = f.getOrDefault("test_flag", "");
        if ("TA".equals(flag)) {
            return null;
        }
        if (MT_INQUIRY.equals(mt)) {
            String[] orig = ledger.find(txn);
            return orig == null ? new String[]{NO_ORIGINAL, "원거래 없음"} : new String[]{orig[1], "조회 응답 " + orig[0]};
        }
        if (MT_RETRANSMIT.equals(mt)) {
            String[] orig = ledger.find(txn);
            if (orig != null) {
                return new String[]{orig[1], "재조회 응답"};
            }
            mt = MT_APPROVE;   // 원거래를 못 받았으면 새 거래로 처리
        }
        if (MT_CANCEL.equals(mt)) {
            String[] orig = ledger.find(txn);
            if (orig != null && APPROVED.equals(orig[0])) {
                ledger.cancel(txn);
                return new String[]{OK, "취소 완료"};
            }
            return new String[]{NO_ORIGINAL, "원거래 없음"};
        }
        if (!MT_APPROVE.equals(mt)) {
            return new String[]{BAD_MSG_TYPE, "거래구분 오류"};
        }
        if ("E1".equals(flag)) {
            return ledger.insert(txn, f.get("amount"), REJECTED_ST, REJECTED)
                    ? new String[]{REJECTED, "승인 거절"} : new String[]{DUPLICATE, "중복 거래"};
        }
        if (!ledger.insert(txn, f.get("amount"), APPROVED, OK)) {
            return new String[]{DUPLICATE, "중복 거래"};
        }
        if ("TO".equals(flag)) {
            return null;
        }
        return new String[]{OK, "정상 승인"};
    }

    private void serve(Socket s) {
        try (s) {
            InputStream in = new BufferedInputStream(s.getInputStream());
            OutputStream out = new BufferedOutputStream(s.getOutputStream());
            int hlen = props.getLengthHeader();
            while (true) {
                byte[] body = Frame.read(in, hlen, layout.length());
                Map<String, String> f = layout.parse(body);
                String txn = f.get("txn_id");
                msgLog.raw("IN", txn, body);
                if (control.mode() == Mode.BLACKHOLE) {
                    continue;
                }
                String[] out2 = body.length != layout.length() ? new String[]{FORMAT_ERROR, "전문 포맷 오류"} : process(f);
                if (out2 == null) {
                    msgLog.note("NOREPLY", txn, "test_flag=" + f.get("test_flag") + " 응답하지 않음");
                    continue;
                }
                if ("DL".equals(f.get("test_flag"))) {
                    ControlState.sleep(props.getInstitution().getDelayFlagMs());
                }
                ControlState.sleep(control.delayMs());
                if (control.mode() == Mode.DROPREPLY) {
                    msgLog.note("DROP", txn, "처리 후 응답 전 연결 끊음");
                    return;
                }
                byte[] rb = layout.build(Codes.reply(f, out2[0], out2[1]));
                Frame.write(out, rb, hlen);
                msgLog.raw("OUT", txn, rb);
            }
        } catch (EOFException e) {
            log.debug("FEP 연결 종료");
        } catch (IOException e) {
            log.debug("연결 오류: {}", e.getMessage());
        } catch (RuntimeException e) {
            log.error("기관 처리 예외", e);
        }
    }

    private String command(String[] c) {
        switch (c[0]) {
            case "DOWN" -> listener.close();
            case "UP", "NORMAL" -> {
                control.reset();
                open();
            }
            case "BLACKHOLE", "DROPREPLY" -> control.mode(Mode.valueOf(c[0]));
            case "DELAY" -> control.delayMs(c.length > 1 ? Long.parseLong(c[1]) : 3000);
            case "STATUS" -> {
            }
            default -> {
                return "ERR unknown command " + c[0];
            }
        }
        return "OK mode=" + control.mode() + " delay=" + control.delayMs() + "ms up=" + listener.isUp()
                + " conns=" + listener.connections() + " ledger=" + ledger.count();
    }

    private void open() {
        try {
            listener.open();
        } catch (IOException e) {
            throw new IllegalStateException("기관 포트 열기 실패: " + e.getMessage(), e);
        }
    }

    @Override
    public void start() {
        open();
        try {
            admin.start();
        } catch (IOException e) {
            throw new IllegalStateException(e);
        }
        running = true;
        Thread t = new Thread(() -> {
            try {
                keepAlive.await();
            } catch (InterruptedException ignored) {
            }
        }, "inst-keepalive");
        t.setDaemon(false);
        t.start();
        log.info("가상 대외기관 기동: 전문 {}바이트, 포트 {}", layout.length(), props.getInstitution().getPort());
    }

    @Override
    public void stop() {
        listener.close();
        admin.stop();
        keepAlive.countDown();
        running = false;
    }

    @Override
    public boolean isRunning() {
        return running;
    }
}
