# 미리 빌드한 jar 로 이미지를 만든다 (사내망에서 컨테이너 안 Maven 이 막혀도 동작)
#   1) mvn package -DskipTests   또는 공유 폴더의 sample-fep-server.jar 를 target/ 에 복사
#   2) docker compose up -d --build
# 컨테이너 안에서 소스부터 빌드하려면 Dockerfile.build 사용
FROM eclipse-temurin:21-jre
WORKDIR /app
COPY target/sample-fep-server.jar app.jar
ENV TZ=Asia/Seoul
HEALTHCHECK --interval=10s --timeout=3s --start-period=20s --retries=3 \
  CMD bash -c 'exec 3<>/dev/tcp/127.0.0.1/${HC_PORT:-9100}' || exit 1
ENTRYPOINT ["java", "-jar", "/app/app.jar"]
