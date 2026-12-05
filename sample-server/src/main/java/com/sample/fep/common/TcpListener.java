package com.sample.fep.common;

import java.io.IOException;
import java.net.InetSocketAddress;
import java.net.ServerSocket;
import java.net.Socket;
import java.util.Set;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.atomic.AtomicLong;
import java.util.function.Consumer;

import org.slf4j.Logger;
import org.slf4j.LoggerFactory;

/**
 * 연결마다 가상 스레드 1개로 처리하는 TCP 리스너. DOWN/UP 관리 명령으로 닫았다 열 수 있다.
 */
public class TcpListener {

    private static final Logger log = LoggerFactory.getLogger(TcpListener.class);
    private final String name;
    private final String bind;
    private final int port;
    private final Consumer<Socket> handler;
    private final Set<Socket> conns = ConcurrentHashMap.newKeySet();
    private final AtomicLong seq = new AtomicLong();
    private volatile ServerSocket server;

    public TcpListener(String name, String bind, int port, Consumer<Socket> handler) {
        this.name = name;
        this.bind = bind;
        this.port = port;
        this.handler = handler;
    }

    public synchronized void open() throws IOException {
        if (server != null) {
            return;
        }
        ServerSocket ss = new ServerSocket();
        ss.setReuseAddress(true);
        ss.bind(new InetSocketAddress(bind, port), 1024);
        server = ss;
        Thread.ofVirtual().name(name + "-accept").start(() -> acceptLoop(ss));
        log.info("[{}] 리슨 시작 {}:{}", name, bind, port);
    }

    /** 리슨 소켓과 열린 연결을 모두 닫는다 (회선 단절·프로세스 다운 흉내). */
    public synchronized void close() {
        if (server == null) {
            return;
        }
        try {
            server.close();
        } catch (IOException ignored) {
        }
        server = null;
        for (Socket s : conns) {
            quietClose(s);
        }
        conns.clear();
        log.warn("[{}] 리슨 중지, 연결 모두 종료", name);
    }

    public boolean isUp() {
        return server != null;
    }

    public int connections() {
        return conns.size();
    }

    private void acceptLoop(ServerSocket ss) {
        while (!ss.isClosed()) {
            try {
                Socket s = ss.accept();
                s.setTcpNoDelay(true);
                conns.add(s);
                Thread.ofVirtual().name(name + "-conn-" + seq.incrementAndGet()).start(() -> {
                    try {
                        handler.accept(s);
                    } finally {
                        conns.remove(s);
                        quietClose(s);
                    }
                });
            } catch (IOException e) {
                if (!ss.isClosed()) {
                    log.error("[{}] accept 오류: {}", name, e.getMessage());
                }
            }
        }
    }

    public static void quietClose(Socket s) {
        try {
            s.close();
        } catch (IOException ignored) {
        }
    }
}
