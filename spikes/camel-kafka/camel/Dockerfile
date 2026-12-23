# SPDX-License-Identifier: MPL-2.0
FROM dhi.io/maven:3-jdk21-dev@sha256:f522690942da16482bf52f2deeacd09004a75add44b6e9e12c6a86a357c5b9a2 AS builder
WORKDIR /build
COPY pom.xml .
RUN mvn -q -B dependency:go-offline
COPY src/ src/
RUN mvn -q -B -o package

FROM dhi.io/eclipse-temurin:21@sha256:940d52bfd2320ff4c8e4c1281e929afdb7640f15a8851c4ec65047c011aacaa9
WORKDIR /app
COPY --from=builder /build/target/spike.jar /build/target/lib/ /app/
ENTRYPOINT ["java", "-Xmx192m", "-Dotel.java.global-autoconfigure.enabled=true", "-cp", "/app/*", "org.apache.camel.main.Main"]
