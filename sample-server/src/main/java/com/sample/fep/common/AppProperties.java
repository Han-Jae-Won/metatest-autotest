package com.sample.fep.common;

import java.util.ArrayList;
import java.util.List;

import org.springframework.boot.context.properties.ConfigurationProperties;

/** application.yml 의 app.* 설정. */
@ConfigurationProperties(prefix = "app")
public class AppProperties {

    /** 전문 인코딩. 한글은 2바이트로 센다. */
    private String encoding = "EUC-KR";
    /** 전문 앞의 길이 헤더 자릿수(ASCII 숫자). 0이면 헤더 없음. */
    private int lengthHeader = 4;
    /** 관리 포트를 열 주소. 운영처럼 막아 두려면 127.0.0.1, 컨테이너에서는 0.0.0.0 */
    private String adminBind = "127.0.0.1";
    /** 고정길이 전문 레이아웃 (테스트 툴 config 의 layouts.fep_std 와 같아야 한다). */
    private List<FieldDef> layout = new ArrayList<>();
    private Fep fep = new Fep();
    private Institution institution = new Institution();
    private Eai eai = new Eai();

    public static class Fep {
        private String bind = "0.0.0.0";
        private int port = 9100;
        private int adminPort = 9101;
        /** 기관 응답 대기 시간. 넘으면 응답코드 68, 원장은 UNKNOWN */
        private long institutionTimeoutMs = 5000;
        /** 기관 무응답 시 처리: INQUIRY(재조회로 확정, 기본) | NET_CANCEL(망취소 전문 발송) */
        private String timeoutAction = "INQUIRY";
        private Resolver resolver = new Resolver();

        public String getBind() { return bind; }
        public void setBind(String bind) { this.bind = bind; }
        public int getPort() { return port; }
        public void setPort(int port) { this.port = port; }
        public int getAdminPort() { return adminPort; }
        public void setAdminPort(int adminPort) { this.adminPort = adminPort; }
        public long getInstitutionTimeoutMs() { return institutionTimeoutMs; }
        public void setInstitutionTimeoutMs(long v) { this.institutionTimeoutMs = v; }
        public String getTimeoutAction() { return timeoutAction; }
        public void setTimeoutAction(String timeoutAction) { this.timeoutAction = timeoutAction; }
        public Resolver getResolver() { return resolver; }
        public void setResolver(Resolver resolver) { this.resolver = resolver; }
    }

    /** 미확정(UNKNOWN) 거래 자동 재조회 배치 */
    public static class Resolver {
        private boolean enabled = true;
        /** 마지막 갱신 후 이 시간이 지난 UNKNOWN 거래를 재조회 */
        private long minAgeMs = 15000;
        private int batchSize = 50;

        public boolean isEnabled() { return enabled; }
        public void setEnabled(boolean enabled) { this.enabled = enabled; }
        public long getMinAgeMs() { return minAgeMs; }
        public void setMinAgeMs(long minAgeMs) { this.minAgeMs = minAgeMs; }
        public int getBatchSize() { return batchSize; }
        public void setBatchSize(int batchSize) { this.batchSize = batchSize; }
    }

    /** FEP 입장에서는 접속 대상, 기관 프로파일에서는 자기 자신의 리슨 주소 */
    public static class Institution {
        private String host = "127.0.0.1";
        private String bind = "0.0.0.0";
        private int port = 9200;
        private int adminPort = 9201;
        private int connectTimeoutMs = 1000;
        /** 'DL' 플래그 지연 시간 */
        private long delayFlagMs = 2000;

        public String getHost() { return host; }
        public void setHost(String host) { this.host = host; }
        public String getBind() { return bind; }
        public void setBind(String bind) { this.bind = bind; }
        public int getPort() { return port; }
        public void setPort(int port) { this.port = port; }
        public int getAdminPort() { return adminPort; }
        public void setAdminPort(int adminPort) { this.adminPort = adminPort; }
        public int getConnectTimeoutMs() { return connectTimeoutMs; }
        public void setConnectTimeoutMs(int v) { this.connectTimeoutMs = v; }
        public long getDelayFlagMs() { return delayFlagMs; }
        public void setDelayFlagMs(long delayFlagMs) { this.delayFlagMs = delayFlagMs; }
    }

    public static class Eai {
        /** 대내 업무시스템 응답 대기 시간 */
        private long backendTimeoutMs = 5000;
        /** EAI 를 고정길이 전문(text/plain)으로 주고받을 때 쓰는 레이아웃 (테스트 툴 config 의 layouts.eai_json 과 같아야 한다) */
        private List<FieldDef> layout = new ArrayList<>();

        public long getBackendTimeoutMs() { return backendTimeoutMs; }
        public void setBackendTimeoutMs(long v) { this.backendTimeoutMs = v; }
        public List<FieldDef> getLayout() { return layout; }
        public void setLayout(List<FieldDef> layout) { this.layout = layout; }
    }

    public String getEncoding() { return encoding; }
    public void setEncoding(String encoding) { this.encoding = encoding; }
    public int getLengthHeader() { return lengthHeader; }
    public void setLengthHeader(int lengthHeader) { this.lengthHeader = lengthHeader; }
    public String getAdminBind() { return adminBind; }
    public void setAdminBind(String adminBind) { this.adminBind = adminBind; }
    public List<FieldDef> getLayout() { return layout; }
    public void setLayout(List<FieldDef> layout) { this.layout = layout; }
    public Fep getFep() { return fep; }
    public void setFep(Fep fep) { this.fep = fep; }
    public Institution getInstitution() { return institution; }
    public void setInstitution(Institution institution) { this.institution = institution; }
    public Eai getEai() { return eai; }
    public void setEai(Eai eai) { this.eai = eai; }
}
