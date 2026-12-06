package com.sample.fep.common;

import java.io.BufferedReader;
import java.io.IOException;
import java.io.InputStreamReader;
import java.io.OutputStream;
import java.net.InetSocketAddress;
import java.net.ServerSocket;
import java.net.Socket;
import java.nio.charset.StandardCharsets;
import java.util.function.Function;

import org.slf4j.Logger;
import org.slf4j.LoggerFactory;

/**
 * 관리 포트: 텍스트 한 줄 명령을 받고 한 줄로 답한다. 테스트 툴의 hook {type: sim} 이 이 포트를 쓴다.
 * 예) echo DOWN | nc 127.0.0.1 9101
 */
public class AdminServer {

    private static final Logger log = LoggerFactory.getLogger(AdminServer.class);
    private final String name;
    private final String bind;
    private final int port;
    private final Function<String[], String> handler;
    private ServerSocket server;

    public AdminServer(String name, String bind, int port, Function<String[], String> handler) {
        this.name = name;
        this.bind = bind;
        this.port = port;
        this.handler = handler;
    }

    public void start() throws IOException {
        server = new ServerSocket();
        server.setReuseAddress(true);
        server.bind(new InetSocketAddress(bind, port));
        Thread.ofVirtual().name(name + "-admin").start(this::loop);
        log.info("[{}] 관리 포트 {}:{}", name, bind, port);
    }

    public void stop() {
        try {
            if (server != null) {
                server.close();
            }
        } catch (IOException ignored) {
        }
    }

    private void loop() {
        while (!server.isClosed()) {
            try (Socket s = server.accept()) {
                s.setSoTimeout(5000);
                BufferedReader r = new BufferedReader(new InputStreamReader(s.getInputStream(), StandardCharsets.UTF_8));
                String line = r.readLine();
                String[] cmd = (line == null || line.isBlank()) ? new String[]{"STATUS"} : line.trim().split("\\s+");
                cmd[0] = cmd[0].toUpperCase();
                String res;
                if ("SHUTDOWN".equals(cmd[0])) {                  // 테스트 툴의 '새 버전으로 다시 켜기'가 예전 서버를 끌 때
                    OutputStream o = s.getOutputStream();
                    o.write("OK shutting down\n".getBytes(StandardCharsets.UTF_8));
                    o.flush();
                    log.warn("[{}] 관리 명령 SHUTDOWN -> 서버 종료", name);
                    Thread.ofPlatform().start(() -> {
                        try {
                            Thread.sleep(300);
                        } catch (InterruptedException ignored) {
                        }
                        System.exit(0);
                    });
                    continue;
                }
                try {
                    res = handler.apply(cmd);
                } catch (RuntimeException e) {
                    res = "ERR " + e.getMessage();
                }
                if ("STATUS".equals(cmd[0])) {
                    log.debug("[{}] 관리 명령 STATUS -> {}", name, res);   // GUI 상태 확인이 자주 부르므로 기본 로그에서 뺀다
                } else {
                    log.warn("[{}] 관리 명령 {} -> {}", name, String.join(" ", cmd), res);
                }
                OutputStream o = s.getOutputStream();
                o.write((res + "\n").getBytes(StandardCharsets.UTF_8));
                o.flush();
            } catch (IOException e) {
                if (!server.isClosed()) {
                    log.debug("관리 연결 오류: {}", e.getMessage());
                }
            }
        }
    }
}
