package com.sample.fep.common;

import java.io.EOFException;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.nio.charset.StandardCharsets;

/** 길이 헤더(ASCII 숫자 N자리) + 본문 프레이밍. */
public final class Frame {

    private Frame() {
    }

    /** 전문 1건을 읽는다. 상대가 연결을 끊으면 EOFException. */
    public static byte[] read(InputStream in, int headerLen, int fixedLen) throws IOException {
        int n = fixedLen;
        if (headerLen > 0) {
            byte[] h = in.readNBytes(headerLen);
            if (h.length < headerLen) {
                throw new EOFException("연결 종료");
            }
            String s = new String(h, StandardCharsets.US_ASCII);
            try {
                n = Integer.parseInt(s.trim());
            } catch (NumberFormatException e) {
                throw new IOException("길이 헤더가 숫자가 아님: '" + s + "'");
            }
            if (n < 0 || n > 65535) {
                throw new IOException("길이 헤더 값 이상: " + n);
            }
        }
        byte[] body = in.readNBytes(n);
        if (body.length < n) {
            throw new EOFException("본문 수신 중 연결 종료 (" + body.length + "/" + n + ")");
        }
        return body;
    }

    public static void write(OutputStream out, byte[] body, int headerLen) throws IOException {
        if (headerLen > 0) {
            String h = String.valueOf(body.length);
            out.write(("0".repeat(Math.max(0, headerLen - h.length())) + h).getBytes(StandardCharsets.US_ASCII));
        }
        out.write(body);
        out.flush();
    }
}
