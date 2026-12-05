package com.sample.fep.fep;

import java.util.LinkedHashMap;
import java.util.Map;

import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.context.annotation.Profile;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Component;

import com.sample.fep.common.AppProperties;
import com.sample.fep.common.Codes;
import com.sample.fep.eai.InternalBackend;

/**
 * 미확정 거래 자동 재조회 배치.
 * 기관 무응답으로 UNKNOWN 이 된 거래를 주기적으로 결과 조회(0600)해 APPROVED/REJECTED 로 확정한다.
 * 이 배치가 꺼져 있거나 실패하면 대사에서 '상태 불명'으로 남는다.
 */
@Component
@Profile("!institution")
public class UnknownTxnResolver {

    private static final Logger log = LoggerFactory.getLogger(UnknownTxnResolver.class);

    private final LedgerRepository ledger;
    private final InstitutionClient institution;
    private final InternalBackend internal;
    private final AppProperties props;

    public UnknownTxnResolver(LedgerRepository ledger, InstitutionClient institution, InternalBackend internal,
                              AppProperties props) {
        this.ledger = ledger;
        this.institution = institution;
        this.internal = internal;
        this.props = props;
    }

    @Scheduled(fixedDelayString = "${app.fep.resolver.interval-ms:10000}", initialDelay = 10000)
    public void run() {
        AppProperties.Resolver rp = props.getFep().getResolver();
        if (!rp.isEnabled()) {
            return;
        }
        var rows = ledger.unresolved(rp.getMinAgeMs(), rp.getBatchSize());
        if (rows.isEmpty()) {
            return;
        }
        int done = 0;
        for (var r : rows) {
            Map<String, String> req = new LinkedHashMap<>();
            req.put("msg_type", Codes.MT_INQUIRY);
            req.put("txn_id", r.txnId());
            req.put("if_id", r.ifId());
            req.put("amount", r.amount());
            req.put("card_no", r.cardNo());
            Backend b = "EAI".equals(r.channel()) ? internal : institution;
            try {
                Map<String, String> res = b.call(req, props.getFep().getInstitutionTimeoutMs());
                String code = res.getOrDefault("resp_code", "");
                // 00 = 기관이 승인해 둔 거래, 25 = 기관이 받지 못한 거래(미처리 확정), 그 밖 = 거절
                String st = Codes.OK.equals(code) ? Codes.APPROVED : Codes.REJECTED_ST;
                if (ledger.transition(r.txnId(), st, code, Codes.UNKNOWN, Codes.PENDING) > 0) {
                    done++;
                    log.info("재조회 확정 txn={} {} → {} ({})", r.txnId(), r.status(), st, code);
                }
            } catch (Exception e) {
                log.warn("재조회 실패 txn={}: {}", r.txnId(), e.getMessage());
            }
        }
        log.info("미확정 거래 재조회: 대상 {}건, 확정 {}건", rows.size(), done);
    }
}
