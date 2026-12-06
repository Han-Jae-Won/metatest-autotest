package com.sample.fep.common;

import java.io.ByteArrayOutputStream;
import java.nio.charset.Charset;
import java.util.Arrays;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.stereotype.Component;

/** 고정길이 전문 조립·분해. */
@Component
public class Layout {

    private final List<FieldDef> fields;
    private final Charset charset;
    private final int length;

    @Autowired
    public Layout(AppProperties props) {
        this(props.getLayout(), props.getEncoding());
    }

    /** 다른 레이아웃(예: EAI 전문)용 */
    public Layout(List<FieldDef> fields, String encoding) {
        if (fields == null || fields.isEmpty()) {
            throw new IllegalStateException("전문 레이아웃이 비어 있습니다");
        }
        this.fields = fields;
        this.charset = Charset.forName(encoding);
        this.length = fields.stream().mapToInt(FieldDef::getLength).sum();
    }

    public int length() {
        return length;
    }

    public Charset charset() {
        return charset;
    }

    /** 필드값으로 전문 본문을 만든다. 긴 값은 잘라내되 한글 글자 중간에서 자르지 않는다. */
    public byte[] build(Map<String, String> values) {
        ByteArrayOutputStream out = new ByteArrayOutputStream(length);
        for (FieldDef f : fields) {
            String v = values.getOrDefault(f.getName(), "");
            if (v == null) {
                v = "";
            }
            byte[] b;
            if ("N".equalsIgnoreCase(f.getType())) {
                String digits = v.trim();
                if (digits.length() > f.getLength()) {
                    digits = digits.substring(digits.length() - f.getLength());
                }
                b = ("0".repeat(f.getLength() - digits.length()) + digits).getBytes(charset);
            } else {
                b = fit(v, f.getLength());
            }
            out.writeBytes(b);
        }
        return out.toByteArray();
    }

    /** 바이트 길이에 맞춰 자르고 공백으로 채운다. */
    private byte[] fit(String v, int len) {
        byte[] out = new byte[len];
        Arrays.fill(out, (byte) ' ');
        int pos = 0;
        for (int i = 0; i < v.length(); ) {
            int cp = v.codePointAt(i);
            byte[] ch = new String(Character.toChars(cp)).getBytes(charset);
            if (pos + ch.length > len) {
                break;
            }
            System.arraycopy(ch, 0, out, pos, ch.length);
            pos += ch.length;
            i += Character.charCount(cp);
        }
        return out;
    }

    /** 전문 본문을 필드값으로 나눈다. 짧은 전문은 공백으로 채워 읽는다(포맷 오류 응답용). */
    public Map<String, String> parse(byte[] data) {
        byte[] buf = data;
        if (data.length < length) {
            buf = Arrays.copyOf(data, length);
            Arrays.fill(buf, data.length, length, (byte) ' ');
        }
        Map<String, String> m = new LinkedHashMap<>();
        int pos = 0;
        for (FieldDef f : fields) {
            m.put(f.getName(), new String(buf, pos, f.getLength(), charset).trim());
            pos += f.getLength();
        }
        return m;
    }

    /** 로그용: 바이트 그대로 문자열로 */
    public String raw(byte[] data) {
        return new String(data, charset);
    }
}
