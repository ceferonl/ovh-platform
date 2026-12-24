// SPDX-License-Identifier: MPL-2.0
package org.example.integration.soap;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.io.IOException;
import java.net.ServerSocket;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.security.GeneralSecurityException;
import java.security.KeyStore;
import java.util.Base64;
import java.util.List;
import java.util.Map;
import java.util.concurrent.TimeUnit;
import org.junit.jupiter.api.BeforeAll;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;

/** Starts the SOAP app in its own JVM with synthetic secrets in the environment and reads its log. */
class StartupLogTest {

  private static final long TIMEOUT_SECONDS = 90;
  private static final String UNREACHABLE_BROKER = "127.0.0.1:1";
  private static final Path TEST_TRUSTSTORE = Path.of("target", "test-keys", "truststore.p12");
  private static final String TEST_TRUSTSTORE_PASSWORD = "test-only";
  private static final Path TEST_SENDER_KEYS = Path.of("target", "test-keys", "sender.p12");
  private static final String SASL_PASSWORD = "KAFKA_CAMEL_SOAP_PASSWORD";
  private static final Map<String, String> SECRETS = Map.of(
      "SOAP_TRUSTSTORE_PASSWORD", "synthetic-truststore-password-2e9d",
      SASL_PASSWORD, "synthetic-kafka-password-c47a");

  @TempDir
  static Path keys;

  private static Run sasl;
  private static Run ssl;
  private static String kafkaKey;

  /** The exit code and the log of one start of the app. */
  private record Run(int exitCode, String log) {}

  /** Starts the app once with SASL, as Compose does, and once with SSL and the test sender key. */
  @BeforeAll
  static void runApps() throws Exception {
    copyTruststore(keys.resolve("truststore.p12"), SECRETS.get("SOAP_TRUSTSTORE_PASSWORD"));
    var password = TEST_TRUSTSTORE_PASSWORD.toCharArray();
    var store = KeyStore.getInstance(TEST_SENDER_KEYS.toFile(), password);
    kafkaKey = pem("PRIVATE KEY", store.getKey("sender", password).getEncoded());
    var certificate = pem("CERTIFICATE", store.getCertificate("sender").getEncoded());
    var ca = Files.writeString(keys.resolve("ca.pem"), certificate);
    sasl = runApp(Map.of(), "startup-log.txt");
    ssl = runApp(Map.of(
        "KAFKA_SECURITY_PROTOCOL", "SSL",
        "KAFKA_SSL_TRUSTSTORE_LOCATION", ca.toString(),
        "KAFKA_SSL_KEYSTORE_KEY", kafkaKey,
        "KAFKA_SSL_KEYSTORE_CERTIFICATE_CHAIN", certificate), "startup-log-ssl.txt");
  }

  /** Runs Camel Main with the SOAP route for three seconds, without Kafka. */
  private static Run runApp(Map<String, String> kafkaEnv, String logFile) throws IOException, InterruptedException {
    var java = Path.of(System.getProperty("java.home"), "bin", "java").toString();
    var builder = new ProcessBuilder(java, "-cp", System.getProperty("java.class.path"),
        "-Dcamel.component.kafka.brokers=" + UNREACHABLE_BROKER, "org.apache.camel.main.Main");
    var env = builder.environment();
    env.putAll(SECRETS);
    env.put("SOAP_ADDRESS", "http://127.0.0.1:" + freePort() + "/soap/contractmutatie");
    env.put("SOAP_TRUSTSTORE_PATH", keys.resolve("truststore.p12").toString());
    env.put("CAMEL_MAIN_DURATIONMAXSECONDS", "3");
    if (!kafkaEnv.isEmpty()) {
      env.remove(SASL_PASSWORD);
      env.putAll(kafkaEnv);
    }
    var process = builder.redirectErrorStream(true).start();
    var output = process.getInputStream().readAllBytes();
    if (!process.waitFor(TIMEOUT_SECONDS, TimeUnit.SECONDS)) {
      process.destroyForcibly();
      throw new IllegalStateException("the SOAP app did not stop within " + TIMEOUT_SECONDS + " s");
    }
    var log = new String(output, StandardCharsets.UTF_8);
    Files.writeString(Path.of("target", logFile), log);
    return new Run(process.exitValue(), log);
  }

  /** Writes the test truststore to the target with a new password. */
  private static void copyTruststore(Path target, String password) throws IOException, GeneralSecurityException {
    var store = KeyStore.getInstance("PKCS12");
    try (var in = Files.newInputStream(TEST_TRUSTSTORE)) {
      store.load(in, TEST_TRUSTSTORE_PASSWORD.toCharArray());
    }
    try (var out = Files.newOutputStream(target)) {
      store.store(out, password.toCharArray());
    }
  }

  private static int freePort() throws IOException {
    try (var socket = new ServerSocket(0)) {
      return socket.getLocalPort();
    }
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
    assertTrue(run.log().contains("Started soap-contractmutatie"), run.log());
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
