package com.sample.fep.fep;

import java.io.BufferedInputStream;
import java.io.BufferedOutputStream;
import java.io.EOFException;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.InetSocketAddress;
import java.net.Socket;
import java.net.SocketTimeoutException;
import java.util.Map;
import java.util.concurrent.ConcurrentLinkedDeque;

import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.context.annotation.Profile;
import org.springframework.stereotype.Component;

import com.sample.fep.common.AppProperties;
import com.sample.fep.common.Frame;
import com.sample.fep.common.Layout;
import com.sample.fep.common.MessageLog;

/**
 * FEP → 대외기관 TCP 클라이언트. 연결을 풀에 두고 재사용하며, 한 연결에 요청 1건씩 주고받는다.
 * 응답 대기 중 타임아웃이 나면 그 연결은 버린다(늦게 온 응답이 다음 거래에 섞이지 않도록).
 */
@Component
@Profile("!institution")
public class InstitutionClient implements Backend {

    private static final Logger log = LoggerFactory.getLogger(InstitutionClient.class);

    private final AppProperties props;
    private final Layout layout;
    private final MessageLog msgLog;
    private final ConcurrentLinkedDeque<Conn> idle = new ConcurrentLinkedDeque<>();

    private record Conn(Socket socket, InputStream in, OutputStream out) {
        void close() {
            try {
                socket.close();
            } catch (IOException ignored) {
            }
        }
    }

    public InstitutionClient(AppProperties props, Layout layout, MessageLog msgLog) {
        this.props = props;
        this.layout = layout;
        this.msgLog = msgLog;
    }

    @Override
    public String name() {
        return "대외기관";
    }

    @Override
    public Map<String, String> call(Map<String, String> req, long timeoutMs)
            throws BackendUnavailableException, BackendTimeoutException {
        String txn = req.get("txn_id");
        Conn c = borrow();
        byte[] body = layout.build(req);
        try {
            c.socket().setSoTimeout((int) timeoutMs);
            msgLog.raw("INST-REQ", txn, body);
            Frame.write(c.out(), body, props.getLengthHeader());
        } catch (IOException e) {
            c.close();
            // 쓰기 실패: 기관이 받았는지 알 수 없으므로 '모름'으로 본다
            throw new BackendTimeoutException("기관 송신 중 오류: " + e.getMessage());
        }
        try {
            byte[] res = Frame.read(c.in(), props.getLengthHeader(), layout.length());
            msgLog.raw("INST-RES", txn, res);
            idle.offerFirst(c);
            return layout.parse(res);
        } catch (SocketTimeoutException e) {
            c.close();
            msgLog.note("INST-TO", txn, "기관 응답 없음 " + timeoutMs + "ms");
            throw new BackendTimeoutException("기관 응답 시간 초과 " + timeoutMs + "ms");
        } catch (EOFException e) {
            c.close();
            msgLog.note("INST-EOF", txn, "응답 대기 중 기관이 연결을 끊음");
            throw new BackendTimeoutException("응답 대기 중 연결 종료");
        } catch (IOException e) {
            c.close();
            throw new BackendTimeoutException("기관 수신 오류: " + e.getMessage());
        }
    }

    private Conn borrow() throws BackendUnavailableException {
        Conn c = idle.pollFirst();
        if (c != null && !c.socket().isClosed()) {
            return c;
        }
        AppProperties.Institution ip = props.getInstitution();
        try {
            Socket s = new Socket();
            s.setTcpNoDelay(true);
            s.connect(new InetSocketAddress(ip.getHost(), ip.getPort()), ip.getConnectTimeoutMs());
            return new Conn(s, new BufferedInputStream(s.getInputStream()), new BufferedOutputStream(s.getOutputStream()));
        } catch (IOException e) {
            log.error("기관 연결 실패 {}:{} - {}", ip.getHost(), ip.getPort(), e.getMessage());
            throw new BackendUnavailableException("기관 연결 실패: " + e.getMessage());
        }
    }

    /** 관리 명령 등에서 풀을 비울 때 */
    public void closeAll() {
        Conn c;
        while ((c = idle.pollFirst()) != null) {
            c.close();
        }
    }

    public int idleCount() {
        return idle.size();
    }
}
