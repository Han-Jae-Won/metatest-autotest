package com.sample.fep;

import java.io.File;

import org.springframework.boot.SpringApplication;
import org.springframework.boot.autoconfigure.SpringBootApplication;
import org.springframework.boot.context.properties.ConfigurationPropertiesScan;
import org.springframework.scheduling.annotation.EnableScheduling;

/**
 * 샘플 FEP·EAI 중계 서버.
 *
 * <pre>
 *  [테스트 툴 / 대내 채널] --TCP 고정길이(9100)--> [FEP] --TCP 고정길이(9200)--> [가상 대외기관]
 *  [테스트 툴 / 대내 채널] --HTTP JSON(9102)----> [EAI] --> [대내 업무시스템(내장 스텁)]
 * </pre>
 *
 * 실행 역할은 스프링 프로파일로 고른다.
 * <ul>
 *   <li>기본(프로파일 없음): FEP + EAI</li>
 *   <li>{@code --spring.profiles.active=institution}: 가상 대외기관</li>
 * </ul>
 */
@SpringBootApplication
@EnableScheduling
@ConfigurationPropertiesScan
public class SampleServerApplication {

    public static void main(String[] args) {
        new File("data").mkdirs();   // SQLite 파일은 폴더가 있어야 만들어진다
        new File("logs").mkdirs();
        SpringApplication.run(SampleServerApplication.class, args);
    }
}
