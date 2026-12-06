package com.sample.fep.eai;

import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

import org.springframework.context.annotation.Profile;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RestController;

import com.sample.fep.common.AppProperties;
import com.sample.fep.common.ControlState;
import com.sample.fep.common.MessageLog;
import com.sample.fep.fep.LedgerRepository;
import com.sample.fep.fep.TransactionService;

/**
 * EAI 수신부: POST /if/{인터페이스ID} 에 JSON 필드를 받아 대내 업무시스템으로 중계한다.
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

    public EaiController(TransactionService service, InternalBackend backend, LedgerRepository ledger,
                         ControlState control, MessageLog msgLog, AppProperties props) {
        this.service = service;
        this.backend = backend;
        this.ledger = ledger;
        this.control = control;
        this.msgLog = msgLog;
        this.props = props;
    }

    @PostMapping("/if/{ifId}")
    public Map<String, String> call(@PathVariable String ifId, @RequestBody Map<String, Object> body) {
        Map<String, String> req = new LinkedHashMap<>();
        body.forEach((k, v) -> req.put(k, v == null ? "" : String.valueOf(v)));
        req.putIfAbsent("if_id", ifId);
        String txn = req.getOrDefault("txn_id", "");
        msgLog.json("EAI-IN", txn, req);
        Map<String, String> res = service.handle(req, backend, "EAI", props.getEai().getBackendTimeoutMs());
        ControlState.sleep(control.delayMs());
        msgLog.json("EAI-OUT", txn, res);
        return res;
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
