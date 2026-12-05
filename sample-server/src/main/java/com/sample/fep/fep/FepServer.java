package com.sample.fep.fep;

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
import org.slf4j.MDC;
import org.springframework.context.SmartLifecycle;
import org.springframework.context.annotation.Profile;
import org.springframework.stereotype.Component;

import com.sample.fep.common.AdminServer;
import com.sample.fep.common.AppProperties;
import com.sample.fep.common.ControlState;
import com.sample.fep.common.ControlState.Mode;
import com.sample.fep.common.Frame;
import com.sample.fep.common.Layout;
import com.sample.fep.common.MessageLog;
import com.sample.fep.common.TcpListener;

/**
 * FEP 대내 수신부: 4자리 길이헤더 + 고정길이 전문을 받아 TransactionService 로 처리하고 응답한다.
 * 관리 포트 명령(테스트 툴 failover 시나리오와 같은 명령):
 * NORMAL | DOWN | UP | BLACKHOLE | DELAY ms | DROPREPLY | BUGDUP | RACEDUP | STATUS
 */
@Component
@Profile("!institution")
public class FepServer implements SmartLifecycle {

    private static final Logger log = LoggerFactory.getLogger(FepServer.class);

    private final AppProperties props;
    private final Layout layout;
    private final TransactionService service;
    private final InstitutionClient institution;
    private final ControlState control;
    private final MessageLog msgLog;
    private final LedgerRepository ledger;
    private final TcpListener listener;
    private final AdminServer admin;
    private volatile boolean running;

    public FepServer(AppProperties props, Layout layout, TransactionService service, InstitutionClient institution,
                     ControlState control, MessageLog msgLog, LedgerRepository ledger) {
        this.props = props;
        this.layout = layout;
        this.service = service;
        this.institution = institution;
        this.control = control;
        this.msgLog = msgLog;
        this.ledger = ledger;
        this.listener = new TcpListener("FEP", props.getFep().getBind(), props.getFep().getPort(), this::serve);
        this.admin = new AdminServer("FEP", props.getAdminBind(), props.getFep().getAdminPort(), this::command);
    }

    /** 연결 1개 처리: 요청 1건 → 응답 1건을 반복 */
    private void serve(Socket s) {
        String peer = s.getRemoteSocketAddress().toString();
        log.debug("연결 수립 {}", peer);
        try (s) {
            InputStream in = new BufferedInputStream(s.getInputStream());
            OutputStream out = new BufferedOutputStream(s.getOutputStream());
            int hlen = props.getLengthHeader();
            while (true) {
                byte[] body = Frame.read(in, hlen, layout.length());
                Map<String, String> req = layout.parse(body);
                String txn = req.getOrDefault("txn_id", "");
                msgLog.raw("IN", txn, body);
                if (control.mode() == Mode.BLACKHOLE) {
                    msgLog.note("DROP", txn, "BLACKHOLE 모드: 처리하지 않음");
                    continue;
                }
                Map<String, String> res = body.length != layout.length()
                        ? service.formatError(req, body.length, layout.length())
                        : service.handle(req, institution, "FEP", props.getFep().getInstitutionTimeoutMs());
                ControlState.sleep(control.delayMs());
                if (control.mode() == Mode.DROPREPLY) {
                    msgLog.note("DROP", txn, "DROPREPLY 모드: 처리 후 응답 전에 연결 끊음 (code " + res.get("resp_code") + ")");
                    return;
                }
                byte[] rb = layout.build(res);
                MDC.put("txn", txn);
                try {
                    Frame.write(out, rb, hlen);
                    msgLog.raw("OUT", txn, rb);
                } catch (IOException e) {
                    // 응답을 쓰는 순간 상대가 이미 끊었음 (상대 타임아웃). 원장은 이미 확정 상태.
                    msgLog.note("OUT-ERR", txn, "응답 송신 실패: " + e.getMessage());
                    return;
                } finally {
                    MDC.remove("txn");
                }
            }
        } catch (EOFException e) {
            log.debug("연결 종료 {}", peer);
        } catch (IOException e) {
            log.debug("연결 오류 {}: {}", peer, e.getMessage());
        } catch (RuntimeException e) {
            log.error("전문 처리 중 예외 {}", peer, e);
        }
    }

    private String command(String[] c) {
        switch (c[0]) {
            case "DOWN" -> listener.close();
            case "UP", "NORMAL" -> {
                control.reset();
                open();
            }
            case "BLACKHOLE", "DROPREPLY", "BUGDUP", "RACEDUP" -> control.mode(Mode.valueOf(c[0]));
            case "DELAY" -> control.delayMs(c.length > 1 ? Long.parseLong(c[1]) : 3000);
            case "STATUS" -> {
            }
            default -> {
                return "ERR unknown command " + c[0];
            }
        }
        Map<String, Object> st = ledger.stats();
        return "OK mode=" + control.mode() + " delay=" + control.delayMs() + "ms up=" + listener.isUp()
                + " conns=" + listener.connections() + " ledger=" + st.get("total") + " unknown=" + st.get("unknown");
    }

    private void open() {
        try {
            listener.open();
        } catch (IOException e) {
            throw new IllegalStateException("FEP 포트 열기 실패: " + e.getMessage(), e);
        }
    }

    @Override
    public void start() {
        open();
        try {
            admin.start();
        } catch (IOException e) {
            throw new IllegalStateException("관리 포트 열기 실패: " + e.getMessage(), e);
        }
        running = true;
        log.info("FEP 기동: 전문 {}바이트, 대외기관 {}:{}, 기관 타임아웃 {}ms, 무응답 처리 {}", layout.length(),
                props.getInstitution().getHost(), props.getInstitution().getPort(),
                props.getFep().getInstitutionTimeoutMs(), props.getFep().getTimeoutAction());
    }

    @Override
    public void stop() {
        listener.close();
        admin.stop();
        institution.closeAll();
        running = false;
    }

    @Override
    public boolean isRunning() {
        return running;
    }

    public boolean isUp() {
        return listener.isUp();
    }
}
