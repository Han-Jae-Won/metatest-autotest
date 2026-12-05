// 자동 생성: python -m metatest export-k6   (인터페이스목록 시트 기준, HTTP 인터페이스 1개)
// 실행 예:
//   k6 run -e SCENARIO=mix   -e TPS=200 -e DURATION=10m load_k6.js     인터페이스 혼합 일정 부하
//   k6 run -e SCENARIO=ramp  -e TPS=200 load_k6.js                     목표의 50%→200% 단계 증가
//   k6 run -e SCENARIO=burst -e BURST=50 -e IF=IF-EAI-001 load_k6.js        같은 거래번호 동시 발사 (승인 1건 이하여야 통과)
// TCP(고정길이 전문) 인터페이스 1개는 k6 기본 기능으로 보낼 수 없어 뺐습니다 → load.jmx(JMeter)로 수행하세요.
// IF-FEP-001
import http from 'k6/http';
import { check } from 'k6';
import { Counter } from 'k6/metrics';

const INTERFACES = [
 {
  "id": "IF-EAI-001",
  "name": "회원정보 조회",
  "url": "http://127.0.0.1:9102/if/IF-EAI-001",
  "timeout": "3s",
  "data": {
   "amount": 10000
  }
 }
];
const CODE_FIELD = 'resp_code';
const TXN_FIELD = 'txn_id';
const OK = ["00"];
const DUP = ["94"];
const TPS = Number(__ENV.TPS || 200);
const SCENARIO = __ENV.SCENARIO || 'mix';
const BURST = Number(__ENV.BURST || 30);

const approved = new Counter('burst_approved');
const bizFail = new Counter('biz_fail');

const scenarios = {
  mix: { executor: 'constant-arrival-rate', rate: TPS, timeUnit: '1s', duration: __ENV.DURATION || '10m',
         preAllocatedVUs: Math.max(10, TPS), maxVUs: TPS * 10 },
  ramp: { executor: 'ramping-arrival-rate', startRate: Math.round(TPS * 0.5), timeUnit: '1s',
          preAllocatedVUs: Math.max(10, TPS), maxVUs: TPS * 20,
          stages: [0.75, 1.0, 1.25, 1.5, 1.75, 2.0].flatMap(x => [
            { target: Math.round(TPS * x), duration: __ENV.STEP_RAMP || '30s' },
            { target: Math.round(TPS * x), duration: __ENV.STEP || '10m' }]) },
  burst: { executor: 'per-vu-iterations', vus: BURST, iterations: 1, maxDuration: '1m' },
};

export const options = {
  scenarios: { [SCENARIO]: scenarios[SCENARIO] },
  thresholds: SCENARIO === 'burst'
    ? { burst_approved: ['count<=1'] }
    : { http_req_failed: ['rate<0.001'], http_req_duration: ['p(95)<1000', 'avg<300'], biz_fail: ['count<1'] },
};

function txn() {
  return (Date.now().toString() + Math.floor(Math.random() * 1e7).toString().padStart(7, '0')).slice(0, 20);
}

export function setup() {
  return { burstTxn: txn() };
}

function send(itf, txnId) {
  const body = Object.assign({}, itf.data, { [TXN_FIELD]: txnId });
  const res = http.post(itf.url, JSON.stringify(body), {
    headers: { 'Content-Type': 'application/json; charset=utf-8' }, timeout: itf.timeout, tags: { if_id: itf.id } });
  let code = '';
  try { code = String(res.json(CODE_FIELD)); } catch (e) { code = 'NO_JSON'; }
  return { res, code };
}

export default function (data) {
  if (SCENARIO === 'burst') {
    const itf = INTERFACES.find(i => i.id === __ENV.IF) || INTERFACES[0];
    const { code } = send(itf, data.burstTxn);
    if (OK.includes(code)) approved.add(1);
    check(code, { '승인 또는 중복 거절': c => OK.includes(c) || DUP.includes(c) });
    return;
  }
  const itf = INTERFACES[Math.floor(Math.random() * INTERFACES.length)];
  const { res, code } = send(itf, txn());
  const ok = check(res, { [`${itf.id} 응답코드 정상`]: () => OK.includes(code) });
  if (!ok) bizFail.add(1, { if_id: itf.id });
}
