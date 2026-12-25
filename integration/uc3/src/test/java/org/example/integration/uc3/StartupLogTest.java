// SPDX-License-Identifier: MPL-2.0
package org.example.integration.uc3;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.io.IOException;
import java.net.URISyntaxException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.security.KeyPairGenerator;
import java.util.Base64;
import java.util.List;
import java.util.Map;
import java.util.concurrent.TimeUnit;
import org.junit.jupiter.api.BeforeAll;
import org.junit.jupiter.api.Test;

/** Starts the UC3 app in its own JVM with synthetic secrets in the environment and reads its log. */
class StartupLogTest {

  private static final long TIMEOUT_SECONDS = 90;
  private static final String UNREACHABLE_BROKER = "127.0.0.1:1";
  private static final String SASL_PASSWORD = "KAFKA_UC3_PASSWORD";
  private static final Map<String, String> SECRETS = Map.of(
      "UC3_DB_PASSWORD", "synthetic-db-password-7f3a",
      SASL_PASSWORD, "synthetic-kafka-password-91c2",
      "UC3_SFTP_CLIENT_PRIVATE_KEY",
      Base64.getEncoder().encodeToString("synthetic-sftp-key-4d8e".getBytes(StandardCharsets.UTF_8)),
      "UC3_CLIENT_SECRET", "synthetic-client-secret-b605");

  private static Run sasl;
  private static Run ssl;
  private static String kafkaKey;

  /** The exit code and the log of one start of the app. */
  private record Run(int exitCode, String log) {}

  /** Starts the app once with SASL, as Compose does, and once with SSL and a synthetic client key. */
  @BeforeAll
  static void runApps() throws Exception {
    var ca = Path.of(StartupLogTest.class.getResource("/test-ca.pem").toURI());
    kafkaKey = pem("PRIVATE KEY", KeyPairGenerator.getInstance("RSA").generateKeyPair().getPrivate().getEncoded());
    sasl = runApp(Map.of(), "startup-log.txt");
    ssl = runApp(Map.of(
        "KAFKA_SECURITY_PROTOCOL", "SSL",
        "KAFKA_SSL_TRUSTSTORE_LOCATION", ca.toString(),
        "KAFKA_SSL_KEYSTORE_KEY", kafkaKey,
        "KAFKA_SSL_KEYSTORE_CERTIFICATE_CHAIN", Files.readString(ca)), "startup-log-ssl.txt");
  }

  /** Runs Camel Main with every route file for three seconds, without Kafka, Postgres, SFTP or Zitadel. */
  private static Run runApp(Map<String, String> kafkaEnv, String logFile)
      throws IOException, InterruptedException, URISyntaxException {
    var java = Path.of(System.getProperty("java.home"), "bin", "java").toString();
    var builder = new ProcessBuilder(java, "-cp", System.getProperty("java.class.path"),
        "-Dcamel.component.kafka.brokers=" + UNREACHABLE_BROKER, "org.apache.camel.main.Main");
    var env = builder.environment();
    env.putAll(SECRETS);
    env.put("UC3_CLIENT_ID", "synthetic-client-id");
    env.put("SRDP_PROJECT_ID", "synthetic-project");
    env.put("UC3_OEAPI_BASE_URL", "http://127.0.0.1:1/v2/oeapi");
    env.put("UC3_TOKEN_URL", "http://127.0.0.1:1/oauth/v2/token");
    env.put("UC3_CA_FILE", Path.of(StartupLogTest.class.getResource("/test-ca.pem").toURI()).toString());
    env.put("CAMEL_MAIN_CONFIGURATIONCLASSES", OfflineUc3Configuration.class.getName());
    env.put("CAMEL_MAIN_ROUTESINCLUDEPATTERN", "classpath:routes/*.camel.yaml");
    env.put("CAMEL_MAIN_DURATIONMAXSECONDS", "3");
    env.put("CAMEL_MANAGEMENT_ENABLED", "false");
    if (!kafkaEnv.isEmpty()) {
      env.remove(SASL_PASSWORD);
      env.putAll(kafkaEnv);
    }
    var process = builder.redirectErrorStream(true).start();
    var output = process.getInputStream().readAllBytes();
    if (!process.waitFor(TIMEOUT_SECONDS, TimeUnit.SECONDS)) {
      process.destroyForcibly();
      throw new IllegalStateException("the UC3 app did not stop within " + TIMEOUT_SECONDS + " s");
    }
    var log = new String(output, StandardCharsets.UTF_8);
    Files.writeString(Path.of("target", logFile), log);
    return new Run(process.exitValue(), log);
  }

  /** Writes one DER value as a PEM block. */
  private static String pem(String type, byte[] der) {
    var body = Base64.getMimeEncoder(64, new byte[] {'\n'}).encodeToString(der);
    return "-----BEGIN " + type + "-----\n" + body + "\n-----END " + type + "-----\n";
  }

  /** The app starts its routes and stops at the maximum duration with exit code 0. */
  @Test
  void appStartsAndStops() {
    assertStarted(sasl);
  }

  /** With SSL the Kafka clients load the PEM key, certificate and trust store, without a SASL password. */
  @Test
  void appStartsWithSsl() {
    assertStarted(ssl);
    for (var option : List.of("security.protocol = SSL", "ssl.keystore.key = [hidden]",
        "ssl.keystore.certificate.chain = [hidden]", "ssl.truststore.location = /")) {
      assertTrue(ssl.log().contains(option), option + " is not in the log\n" + ssl.log());
    }
  }

  private static void assertStarted(Run run) {
    assertEquals(0, run.exitCode(), run.log());
    assertTrue(run.log().contains("Property-placeholders summary"), run.log());
    assertTrue(run.log().contains("Started uc3-replay"), run.log());
  }

  /** No value of a secret from the environment appears in the log. */
  @Test
  void logHasNoSecretValue() {
    SECRETS.forEach((name, value) -> assertFalse(sasl.log().contains(value), name + " appears in the log"));
  }

  /** No line of the private key for Kafka appears in the log. */
  @Test
  void sslLogHasNoPrivateKey() {
    assertFalse(ssl.log().contains("PRIVATE KEY"), "the PEM header of the key appears in the log");
    kafkaKey.lines().forEach(line -> assertFalse(ssl.log().contains(line), "a line of the key appears in the log"));
  }
}
