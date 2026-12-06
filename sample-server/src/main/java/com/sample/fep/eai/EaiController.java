package com.sample.fep.eai;

import java.io.ByteArrayInputStream;
import java.nio.charset.Charset;
import java.nio.charset.StandardCharsets;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

import javax.xml.XMLConstants;
import javax.xml.parsers.DocumentBuilderFactory;

import org.springframework.context.annotation.Profile;
import org.springframework.http.MediaType;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.RequestHeader;
import org.w3c.dom.Element;
import org.w3c.dom.Node;
import org.w3c.dom.NodeList;

import com.fasterxml.jackson.databind.ObjectMapper;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RestController;

import com.sample.fep.common.AppProperties;
import com.sample.fep.common.ControlState;
import com.sample.fep.common.Layout;
import com.sample.fep.common.MessageLog;
import com.sample.fep.fep.LedgerRepository;
import com.sample.fep.fep.TransactionService;

/**
 * EAI 수신부: POST /if/{인터페이스ID} 로 받아 대내 업무시스템으로 중계한다.
 * 요청 형식은 Content-Type 으로 정한다: application/json(기본) | application/xml | text/plain(고정길이 전문, app.eai.layout).
 * 응답 형식은 Accept 로 정한다: application/xml | text/plain(전문) | 그 밖에는 JSON.
 * XML 모양: &lt;message&gt;&lt;msg_type&gt;0200&lt;/msg_type&gt;...&lt;/message&gt; (루트 이름은 아무거나 받고, 응답은 message)
 * 조회용: GET /ledger/{txnId} (원장 행), GET /ledger (상태별 건수),
 *         POST /ledger/status {"txn_ids": [...]} → [[txn_id, status], ...] (테스트 툴 대사용, 같은 거래가 여러 행이면 여러 개)
 */
@RestController
@Profile("!institution")
public class EaiController {

    private final TransactionService service;
    private final InternalBackend backend;
    private final LedgerRepository ledger;
    private final ControlState control;
    private final MessageLog msgLog;
    private final AppProperties props;
    private final Layout eaiLayout;
    private final ObjectMapper json = new ObjectMapper();
    private final MultiRecord multi;

    public EaiController(TransactionService service, InternalBackend backend, LedgerRepository ledger,
                         ControlState control, MessageLog msgLog, AppProperties props) {
        this.service = service;
        this.backend = backend;
        this.ledger = ledger;
        this.control = control;
        this.msgLog = msgLog;
        this.props = props;
        this.eaiLayout = props.getEai().getLayout().isEmpty() ? null : new Layout(props.getEai().getLayout(), props.getEncoding());
        this.multi = new MultiRecord(props.getEncoding());
    }

    @PostMapping("/if/{ifId}")
    public ResponseEntity<byte[]> call(@PathVariable String ifId, @RequestBody(required = false) byte[] body,
                                       @RequestHeader(value = "Content-Type", required = false) String contentType,
                                       @RequestHeader(value = "Accept", required = false) String accept) {
        String reqFmt = requestFormat(contentType, body);
        String resFmt = responseFormat(accept, reqFmt);
        if (MultiRecord.handles(ifId)) {
            return multiCall(ifId, body == null ? new byte[0] : body, reqFmt, resFmt);
        }
        Map<String, String> req;
        try {
            req = parse(body == null ? new byte[0] : body, reqFmt, contentType);
        } catch (Exception e) {
            req = new LinkedHashMap<>();
            req.put("resp_code", "30");
            req.put("resp_msg", "포맷 오류(" + reqFmt + ")");
            msgLog.note("EAI-IN", "", "포맷 오류 " + reqFmt + ": " + e.getMessage());
            return render(req, resFmt);
        }
        req.putIfAbsent("if_id", ifId);
        String txn = req.getOrDefault("txn_id", "");
        msgLog.json("EAI-IN", txn, req);
        Map<String, String> res = service.handle(req, backend, "EAI", props.getEai().getBackendTimeoutMs());
        ControlState.sleep(control.delayMs());
        msgLog.json("EAI-OUT", txn, res);
        return render(res, resFmt);
    }

    /** 다건·조합 연습 인터페이스 (IF-EAI-007 거래내역 조회, IF-EAI-008 가맹점 일괄 등록) */
    private ResponseEntity<byte[]> multiCall(String ifId, byte[] body, String reqFmt, String resFmt) {
        Map<String, Object> req = new LinkedHashMap<>();
        String err = null;
        try {
            req = multi.parse(body, reqFmt, MultiRecord.requestLayout(ifId));
        } catch (Exception e) {
            err = reqFmt + " " + e.getMessage();
        }
        String txn = String.valueOf(req.getOrDefault("txn_id", ""));
        msgLog.note("EAI-IN", txn, ifId + " " + req);
        ControlState.sleep(control.delayMs());
        Map<String, Object> res = multi.handle(ifId, req, err);
        msgLog.note("EAI-OUT", txn, ifId + " " + res);
        try {
            MediaType mt = switch (resFmt) {
                case "xml" -> MediaType.APPLICATION_XML;
                case "fixed" -> new MediaType("text", "plain", Charset.forName(props.getEncoding()));
                default -> MediaType.APPLICATION_JSON;
            };
            return ResponseEntity.ok().contentType(mt).body(multi.render(res, resFmt, MultiRecord.responseLayout(ifId)));
        } catch (Exception e) {
            throw new IllegalStateException(e);
        }
    }

    private static String requestFormat(String ct, byte[] body) {
        String c = ct == null ? "" : ct.toLowerCase();
        if (c.contains("xml")) return "xml";
        if (c.contains("json")) return "json";
        if (c.startsWith("text/plain")) return "fixed";
        String head = body == null ? "" : new String(body, 0, Math.min(body.length, 8), StandardCharsets.ISO_8859_1).trim();
        return head.startsWith("<") ? "xml" : head.startsWith("{") ? "json" : "fixed";
    }

    private static String responseFormat(String accept, String reqFmt) {
        String a = accept == null ? "" : accept.toLowerCase();
        if (a.contains("xml")) return "xml";
        if (a.contains("text/plain")) return "fixed";
        if (a.contains("json")) return "json";
        return "fixed".equals(reqFmt) ? "fixed" : "json".equals(reqFmt) || a.isEmpty() || a.contains("*/*") ? reqFmt : "json";
    }

    private Map<String, String> parse(byte[] body, String fmt, String ct) throws Exception {
        Map<String, String> m = new LinkedHashMap<>();
        switch (fmt) {
            case "xml" -> {
                DocumentBuilderFactory f = DocumentBuilderFactory.newInstance();
                f.setFeature(XMLConstants.FEATURE_SECURE_PROCESSING, true);
                f.setFeature("http://apache.org/xml/features/disallow-doctype-decl", true);
                Element root = f.newDocumentBuilder().parse(new ByteArrayInputStream(body)).getDocumentElement();
                NodeList kids = root.getChildNodes();
                for (int i = 0; i < kids.getLength(); i++) {
                    Node n = kids.item(i);
                    if (n.getNodeType() == Node.ELEMENT_NODE) {
                        m.put(n.getNodeName(), n.getTextContent().trim());
                    }
                }
            }
            case "fixed" -> {
                if (eaiLayout == null) throw new IllegalStateException("app.eai.layout 이 없어 전문을 읽을 수 없음");
                if (body.length != eaiLayout.length()) {
                    throw new IllegalArgumentException("전문 길이 " + body.length + " ≠ " + eaiLayout.length());
                }
                m.putAll(eaiLayout.parse(body));
                m.values().removeIf(String::isEmpty);
            }
            default -> {
                Map<?, ?> obj = json.readValue(body.length == 0 ? "{}".getBytes() : body, Map.class);
                obj.forEach((k, v) -> m.put(String.valueOf(k), v == null ? "" : String.valueOf(v)));
            }
        }
        return m;
    }

    private ResponseEntity<byte[]> render(Map<String, String> res, String fmt) {
        try {
            return switch (fmt) {
                case "xml" -> {
                    StringBuilder sb = new StringBuilder("<?xml version=\"1.0\" encoding=\"UTF-8\"?><message>");
                    res.forEach((k, v) -> sb.append('<').append(k).append('>').append(escape(v)).append("</").append(k).append('>'));
                    sb.append("</message>");
                    yield ResponseEntity.ok().contentType(MediaType.APPLICATION_XML).body(sb.toString().getBytes(StandardCharsets.UTF_8));
                }
                case "fixed" -> {
                    if (eaiLayout == null) throw new IllegalStateException("app.eai.layout 이 없음");
                    Charset cs = eaiLayout.charset();
                    yield ResponseEntity.ok().contentType(new MediaType("text", "plain", cs)).body(eaiLayout.build(res));
                }
                default -> ResponseEntity.ok().contentType(MediaType.APPLICATION_JSON).body(json.writeValueAsBytes(res));
            };
        } catch (Exception e) {
            throw new IllegalStateException(e);
        }
    }

    private static String escape(String v) {
        return v == null ? "" : v.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;");
    }

    @GetMapping("/ledger/{txnId}")
    public List<LedgerRepository.Row> ledger(@PathVariable String txnId) {
        return ledger.findAll(txnId);
    }

    @PostMapping("/ledger/status")
    public List<List<String>> status(@RequestBody Map<String, List<String>> body) {
        return ledger.statuses(body.getOrDefault("txn_ids", List.of()));
    }

    @GetMapping("/ledger")
    public Map<String, Object> stats() {
        return ledger.stats();
    }
}
