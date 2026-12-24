# SPDX-License-Identifier: MPL-2.0
FROM dhi.io/maven:3-jdk21-dev@sha256:f522690942da16482bf52f2deeacd09004a75add44b6e9e12c6a86a357c5b9a2 AS builder
WORKDIR /build
COPY . .
RUN mvn -B verify dependency:copy-dependencies -pl soap-stub -am \
    -DincludeScope=runtime -DoutputDirectory=target/lib

FROM dhi.io/eclipse-temurin:21@sha256:940d52bfd2320ff4c8e4c1281e929afdb7640f15a8851c4ec65047c011aacaa9
WORKDIR /app
COPY --from=builder /build/soap-stub/target/soap-stub-1.0.jar /build/soap-stub/target/lib/ /app/
USER 65532
ENTRYPOINT ["java", "-cp", "/app/*", "org.example.integration.soap.stub.SendCommand"]
