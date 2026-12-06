package com.sample.fep.eai;

import java.io.ByteArrayInputStream;
import java.io.ByteArrayOutputStream;
import java.nio.charset.Charset;
import java.nio.charset.StandardCharsets;
import java.time.LocalDate;
import java.time.format.DateTimeFormatter;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

import javax.xml.XMLConstants;
import javax.xml.parsers.DocumentBuilderFactory;

import org.w3c.dom.Element;
import org.w3c.dom.Node;
import org.w3c.dom.NodeList;

import com.fasterxml.jackson.databind.ObjectMapper;

/**
 * 다건·조합 전문 연습용 EAI 인터페이스 2개 (테스트 툴 config 의 layouts.eai_txn_inq_* / eai_mch_reg_* 와 같다).
 * <ul>
 *   <li>IF-EAI-007 카드 거래내역 조회: 요청 단건 → 응답 조합 (회원·합계 + 거래내역 반복)</li>
 *   <li>IF-EAI-008 가맹점 일괄 등록: 요청 다건 (건수 + 가맹점 반복) → 응답 단건 (성공·실패 건수)</li>
 *   <li>IF-EAI-009 결제 일괄 승인: 요청 단건+다건 (회원·고객명 + 결제 반복) → 응답 단건+다건 (합계 + 건별 결과 반복)</li>
 * </ul>
 * 형식은 JSON / XML / 고정길이 전문(EUC-KR, 건수 × 행 길이 가변 반복) 모두 받는다.
 */
public final class MultiRecord {

    /** 항목 정의. sub 가 있으면 반복 항목(LIST) */
    record F(String name, int len, String type, String countField, int max, String itemTag, List<F> sub) {
        static F n(String name, int len) { return new F(name, len, "N", null, 0, null, null); }
        static F a(String name, int len) { return new F(name, len, "AN", null, 0, null, null); }
        static F list(String name, String countField, int max, String itemTag, F... sub) {
            return new F(name, 0, "LIST", countField, max, itemTag, List.of(sub));
        }
        boolean isList() { return sub != null; }
    }

    static final int MAX = 20;
    private static final List<F> HEAD = List.of(F.n("msg_type", 4), F.a("txn_id", 20), F.a("if_id", 12));

    static final List<F> INQ_REQ = concat(HEAD, F.n("member_no", 10), F.n("from_date", 8), F.n("to_date", 8),
            F.n("req_cnt", 3), F.a("test_flag", 2));
    static final List<F> INQ_RES = concat(HEAD, F.a("resp_code", 2), F.a("resp_msg", 40), F.n("member_no", 10),
            F.n("total_amt", 15), F.n("rec_cnt", 3),
            F.list("records", "rec_cnt", MAX, "rec", F.n("seq", 3), F.n("txn_date", 8), F.a("merchant", 20), F.n("amount", 12)));
    static final List<F> REG_REQ = concat(HEAD, F.a("test_flag", 2), F.n("item_cnt", 3),
            F.list("items", "item_cnt", MAX, "merchant", F.n("merchant_no", 10), F.a("merchant_name", 20), F.n("fee_rate", 4)));
    static final List<F> REG_RES = concat(HEAD, F.a("resp_code", 2), F.a("resp_msg", 40), F.n("item_cnt", 3),
            F.n("ok_cnt", 3), F.n("fail_cnt", 3));

    static final List<F> PAY_REQ = concat(HEAD, F.n("member_no", 10), F.a("cust_name", 20), F.a("test_flag", 2), F.n("item_cnt", 3),
            F.list("items", "item_cnt", MAX, "pay", F.a("card_no", 16), F.n("amount", 12)));
    static final List<F> PAY_RES = concat(HEAD, F.a("resp_code", 2), F.a("resp_msg", 40), F.n("member_no", 10),
            F.n("total_amt", 15), F.n("ok_cnt", 3), F.n("fail_cnt", 3), F.n("item_cnt", 3),
            F.list("items", "item_cnt", MAX, "pay", F.n("seq", 3), F.n("amount", 12), F.a("result", 2)));

    private static final String[] SHOPS = {"편의점 강남점", "주유소 서초", "온라인몰", "카페 역삼", "마트 잠실", "택시", "서점 광화문", "약국"};

    private final Charset cs;
    private final ObjectMapper json = new ObjectMapper();

    MultiRecord(String encoding) {
        this.cs = Charset.forName(encoding);
    }

    static boolean handles(String ifId) {
        return "IF-EAI-007".equals(ifId) || "IF-EAI-008".equals(ifId) || "IF-EAI-009".equals(ifId);
    }

    static List<F> requestLayout(String ifId) {
        return switch (ifId) { case "IF-EAI-007" -> INQ_REQ; case "IF-EAI-009" -> PAY_REQ; default -> REG_REQ; };
    }

    static List<F> responseLayout(String ifId) {
        return switch (ifId) { case "IF-EAI-007" -> INQ_RES; case "IF-EAI-009" -> PAY_RES; default -> REG_RES; };
    }

    private static List<F> concat(List<F> head, F... rest) {
        List<F> out = new ArrayList<>(head);
        out.addAll(List.of(rest));
        return out;
    }

    // ------------------------------------------------------------ 업무 처리
    Map<String, Object> handle(String ifId, Map<String, Object> req, String formatError) {
        Map<String, Object> res = new LinkedHashMap<>();
        res.put("msg_type", "0210");
        res.put("txn_id", str(req.get("txn_id")));
        res.put("if_id", ifId);
        if (formatError != null) {
            return code(res, "30", "포맷 오류: " + formatError);
        }
        String flag = str(req.get("test_flag"));             // 다른 샘플 인터페이스와 같은 연습 규칙
        if ("TO".equals(flag) || "TA".equals(flag)) {
            com.sample.fep.common.ControlState.sleep(8000);  // 도구(3초)는 TIMEOUT
            return code(res, "68", "업무시스템 무응답");
        }
        if ("DL".equals(flag)) {
            com.sample.fep.common.ControlState.sleep(2000);
        }
        if ("IF-EAI-009".equals(ifId)) {
            return payment(req, res, "E1".equals(flag));
        }
        if ("E1".equals(flag) && "IF-EAI-008".equals(ifId)) {
            res.put("item_cnt", "0");
            res.put("ok_cnt", "0");
            res.put("fail_cnt", "0");
            return code(res, "51", "등록 거절");
        }
        return "IF-EAI-007".equals(ifId) ? inquiry(req, res) : register(req, res);
    }

    private Map<String, Object> inquiry(Map<String, Object> req, Map<String, Object> res) {
        String member = str(req.get("member_no"));
        res.put("member_no", member);
        int want = toInt(req.get("req_cnt"), 3);
        List<Map<String, Object>> recs = new ArrayList<>();
        long total = 0;
        if (member.isBlank() || member.chars().allMatch(c -> c == '0')) {
            code(res, "13", "회원 없음");
        } else if ("E1".equals(str(req.get("test_flag")))) {
            code(res, "51", "조회 거절");
        } else if (want > MAX) {
            code(res, "14", "조회 건수 초과 (최대 " + MAX + "건)");
        } else {
            LocalDate d = LocalDate.of(2026, 12, 1);
            int seed = Math.abs(member.hashCode());
            for (int i = 1; i <= want; i++) {
                long amt = 1000L * (1 + (seed / i + i * 7) % 90);
                Map<String, Object> r = new LinkedHashMap<>();
                r.put("seq", String.valueOf(i));
                r.put("txn_date", d.minusDays(i - 1).format(DateTimeFormatter.BASIC_ISO_DATE));
                r.put("merchant", SHOPS[(seed + i) % SHOPS.length]);
                r.put("amount", String.valueOf(amt));
                recs.add(r);
                total += amt;
            }
            code(res, "00", want == 0 ? "조회 결과 없음" : "정상 처리");
        }
        res.put("total_amt", String.valueOf(total));
        res.put("rec_cnt", String.valueOf(recs.size()));
        res.put("records", recs);
        return res;
    }

    private Map<String, Object> register(Map<String, Object> req, Map<String, Object> res) {
        List<Map<String, Object>> items = rows(req.get("items"));
        String cntText = str(req.get("item_cnt"));
        int cnt = cntText.isBlank() ? items.size() : toInt(cntText, -1);
        res.put("item_cnt", String.valueOf(items.size()));
        int ok = 0, fail = 0;
        if (cnt != items.size()) {
            code(res, "30", "포맷 오류: 건수 " + cntText + " ≠ 실제 " + items.size() + "건");
        } else if (items.isEmpty()) {
            code(res, "13", "등록할 자료 없음");
        } else if (items.size() > MAX) {
            code(res, "14", "건수 초과 (최대 " + MAX + "건)");
        } else {
            for (Map<String, Object> it : items) {
                int rate = toInt(it.get("fee_rate"), -1);
                if (str(it.get("merchant_no")).isBlank() || rate < 0 || rate > 1000) {
                    fail++;
                } else {
                    ok++;
                }
            }
            code(res, fail == 0 ? "00" : "52", fail == 0 ? "정상 처리" : "일부 등록 실패 (수수료율 0~1000, 가맹점번호 필수)");
        }
        res.put("ok_cnt", String.valueOf(ok));
        res.put("fail_cnt", String.valueOf(fail));
        return res;
    }

    /** 결제 일괄 승인: 카드번호 없음·금액 0 또는 100만 원 초과인 건은 51, 나머지 00. 하나라도 51이면 전체 52(일부 실패) */
    private Map<String, Object> payment(Map<String, Object> req, Map<String, Object> res, boolean reject) {
        List<Map<String, Object>> items = rows(req.get("items"));
        String member = str(req.get("member_no"));
        String cntText = str(req.get("item_cnt"));
        int cnt = cntText.isBlank() ? items.size() : toInt(cntText, -1);
        res.put("member_no", member);
        List<Map<String, Object>> out = new ArrayList<>();
        long total = 0;
        int ok = 0, fail = 0;
        if (cnt != items.size()) {
            code(res, "30", "포맷 오류: 건수 " + cntText + " ≠ 실제 " + items.size() + "건");
        } else if (member.isBlank() || member.chars().allMatch(c -> c == '0')) {
            code(res, "13", "회원 없음");
        } else if (items.isEmpty()) {
            code(res, "13", "승인할 결제 없음");
        } else if (items.size() > MAX) {
            code(res, "14", "건수 초과 (최대 " + MAX + "건)");
        } else if (reject) {
            code(res, "51", "승인 거절");
        } else {
            int i = 0;
            for (Map<String, Object> it : items) {
                long amt = toLong(it.get("amount"));
                boolean good = !str(it.get("card_no")).isBlank() && amt > 0 && amt <= 1_000_000L;
                Map<String, Object> r = new LinkedHashMap<>();
                r.put("seq", String.valueOf(++i));
                r.put("amount", String.valueOf(Math.max(0, amt)));
                r.put("result", good ? "00" : "51");
                out.add(r);
                if (good) {
                    ok++;
                    total += amt;
                } else {
                    fail++;
                }
            }
            code(res, fail == 0 ? "00" : "52", fail == 0 ? "정상 처리" : "일부 승인 실패 (금액 1~1,000,000원, 카드번호 필수)");
        }
        res.put("total_amt", String.valueOf(total));
        res.put("ok_cnt", String.valueOf(ok));
        res.put("fail_cnt", String.valueOf(fail));
        res.put("item_cnt", String.valueOf(out.size()));
        res.put("items", out);
        return res;
    }

    private static long toLong(Object v) {
        try {
            return Long.parseLong(str(v).trim());
        } catch (NumberFormatException e) {
            return -1;
        }
    }

    private static Map<String, Object> code(Map<String, Object> res, String c, String msg) {
        res.put("resp_code", c);
        res.put("resp_msg", msg);
        return res;
    }

    // ------------------------------------------------------------ 형식: 읽기
    Map<String, Object> parse(byte[] body, String fmt, List<F> layout) throws Exception {
        return switch (fmt) {
            case "xml" -> {
                DocumentBuilderFactory f = DocumentBuilderFactory.newInstance();
                f.setFeature(XMLConstants.FEATURE_SECURE_PROCESSING, true);
                f.setFeature("http://apache.org/xml/features/disallow-doctype-decl", true);
                yield fromXml(f.newDocumentBuilder().parse(new ByteArrayInputStream(body)).getDocumentElement(), layout);
            }
            case "fixed" -> parseFixed(body, layout);
            default -> {
                @SuppressWarnings("unchecked")
                Map<String, Object> m = json.readValue(body.length == 0 ? "{}".getBytes() : body, LinkedHashMap.class);
                yield normalize(m);
            }
        };
    }

    @SuppressWarnings("unchecked")
    private static Map<String, Object> normalize(Map<String, Object> m) {
        Map<String, Object> out = new LinkedHashMap<>();
        m.forEach((k, v) -> {
            if (v instanceof List<?> l) {
                List<Map<String, Object>> rows = new ArrayList<>();
                for (Object o : l) {
                    rows.add(o instanceof Map<?, ?> mm ? normalize((Map<String, Object>) mm) : new LinkedHashMap<>());
                }
                out.put(k, rows);
            } else {
                out.put(k, v == null ? "" : String.valueOf(v));
            }
        });
        return out;
    }

    private static Map<String, Object> fromXml(Element el, List<F> layout) {
        Map<String, Object> out = new LinkedHashMap<>();
        NodeList kids = el.getChildNodes();
        for (int i = 0; i < kids.getLength(); i++) {
            if (!(kids.item(i) instanceof Element c)) continue;
            F def = layout == null ? null : layout.stream().filter(x -> x.name().equals(c.getTagName())).findFirst().orElse(null);
            if (def != null && def.isList()) {
                List<Map<String, Object>> rows = new ArrayList<>();
                NodeList items = c.getChildNodes();
                for (int j = 0; j < items.getLength(); j++) {
                    if (items.item(j) instanceof Element it) rows.add(fromXml(it, def.sub()));
                }
                out.put(c.getTagName(), rows);
            } else {
                out.put(c.getTagName(), c.getTextContent().trim());
            }
        }
        return out;
    }

    private Map<String, Object> parseFixed(byte[] data, List<F> layout) {
        Map<String, Object> vals = new LinkedHashMap<>();
        int end = parseFixed(data, 0, layout, vals);
        if (end != data.length) {
            throw new IllegalArgumentException("전문 길이 " + data.length + " ≠ 건수로 계산한 길이 " + end);
        }
        return vals;
    }

    private int parseFixed(byte[] data, int pos, List<F> layout, Map<String, Object> vals) {
        for (F f : layout) {
            if (f.isList()) {
                int n = toInt(vals.get(f.countField()), 0);
                if (n > f.max()) throw new IllegalArgumentException(f.countField() + " " + n + "건 > 최대 " + f.max());
                List<Map<String, Object>> rows = new ArrayList<>();
                for (int i = 0; i < n; i++) {
                    Map<String, Object> r = new LinkedHashMap<>();
                    pos = parseFixed(data, pos, f.sub(), r);
                    rows.add(r);
                }
                vals.put(f.name(), rows);
                continue;
            }
            if (pos + f.len() > data.length) throw new IllegalArgumentException("전문이 짧음 (" + f.name() + ")");
            String v = new String(data, pos, f.len(), cs).trim();
            if ("N".equals(f.type()) && v.matches("\\d+")) v = v.replaceFirst("^0+(?=\\d)", "");
            vals.put(f.name(), v);
            pos += f.len();
        }
        return pos;
    }

    // ------------------------------------------------------------ 형식: 쓰기
    byte[] render(Map<String, Object> res, String fmt, List<F> layout) throws Exception {
        return switch (fmt) {
            case "xml" -> ("<?xml version=\"1.0\" encoding=\"UTF-8\"?><message>" + toXml(res, layout) + "</message>")
                    .getBytes(StandardCharsets.UTF_8);
            case "fixed" -> {
                ByteArrayOutputStream out = new ByteArrayOutputStream();
                buildFixed(res, layout, out);
                yield out.toByteArray();
            }
            default -> json.writeValueAsBytes(res);
        };
    }

    private static String toXml(Map<String, Object> m, List<F> layout) {
        StringBuilder sb = new StringBuilder();
        m.forEach((k, v) -> {
            sb.append('<').append(k).append('>');
            if (v instanceof List<?> rows) {
                F def = layout.stream().filter(x -> x.name().equals(k)).findFirst().orElse(null);
                String tag = def == null ? "item" : def.itemTag();
                for (Object r : rows) {
                    @SuppressWarnings("unchecked")
                    Map<String, Object> row = (Map<String, Object>) r;
                    sb.append('<').append(tag).append('>').append(toXml(row, def == null ? List.of() : def.sub()))
                            .append("</").append(tag).append('>');
                }
            } else {
                sb.append(String.valueOf(v).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"));
            }
            sb.append("</").append(k).append('>');
        });
        return sb.toString();
    }

    private void buildFixed(Map<String, Object> vals, List<F> layout, ByteArrayOutputStream out) {
        for (F f : layout) {
            if (f.isList()) {
                for (Map<String, Object> r : rows(vals.get(f.name()))) buildFixed(r, f.sub(), out);
                continue;
            }
            String v = str(vals.get(f.name()));
            byte[] b;
            if ("N".equals(f.type())) {
                String d = v.trim();
                if (d.length() > f.len()) d = d.substring(d.length() - f.len());
                b = ("0".repeat(f.len() - d.length()) + d).getBytes(cs);
            } else {
                byte[] raw = v.getBytes(cs);
                b = new byte[f.len()];
                java.util.Arrays.fill(b, (byte) ' ');
                int n = Math.min(raw.length, f.len());
                if (n < raw.length && n > 0 && (raw[n - 1] & 0x80) != 0) {      // 한글 중간에서 자르지 않음
                    int lead = 0;
                    for (int i = 0; i < n; i++) if ((raw[i] & 0x80) != 0) lead++;
                    if (lead % 2 == 1) n--;
                }
                System.arraycopy(raw, 0, b, 0, n);
            }
            out.writeBytes(b);
        }
    }

    // ------------------------------------------------------------ 도움
    @SuppressWarnings("unchecked")
    private static List<Map<String, Object>> rows(Object v) {
        List<Map<String, Object>> out = new ArrayList<>();
        if (v instanceof List<?> l) {
            for (Object o : l) out.add(o instanceof Map<?, ?> m ? (Map<String, Object>) m : new LinkedHashMap<>());
        } else if (v instanceof Map<?, ?> m) {
            out.add((Map<String, Object>) m);
        }
        return out;
    }

    private static String str(Object v) {
        return v == null ? "" : String.valueOf(v);
    }

    private static int toInt(Object v, int dflt) {
        try {
            String s = str(v).trim();
            return s.isEmpty() ? dflt : Integer.parseInt(s);
        } catch (NumberFormatException e) {
            return dflt;
        }
    }
}
