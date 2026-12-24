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
import java.util.Map;
import java.util.concurrent.TimeUnit;
import org.junit.jupiter.api.BeforeAll;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;

/** Starts the SOAP app in its own JVM with synthetic secrets in the environment and reads its log. */
class StartupLogTest {

  private static final long TIMEOUT_SECONDS = 90;
  private static final Path LOG_FILE = Path.of("target", "startup-log.txt");
  private static final String UNREACHABLE_BROKER = "127.0.0.1:1";
  private static final Path TEST_TRUSTSTORE = Path.of("target", "test-keys", "truststore.p12");
  private static final String TEST_TRUSTSTORE_PASSWORD = "test-only";
  private static final Map<String, String> SECRETS = Map.of(
      "SOAP_TRUSTSTORE_PASSWORD", "synthetic-truststore-password-2e9d",
      "KAFKA_CAMEL_SOAP_PASSWORD", "synthetic-kafka-password-c47a");

  @TempDir
  static Path keys;

  private static int exitCode;
  private static String log;

  /** Runs Camel Main with the SOAP route for three seconds, without Kafka. */
  @BeforeAll
  static void runApp() throws IOException, InterruptedException, GeneralSecurityException {
    var truststore = keys.resolve("truststore.p12");
    copyTruststore(truststore, SECRETS.get("SOAP_TRUSTSTORE_PASSWORD"));
    var java = Path.of(System.getProperty("java.home"), "bin", "java").toString();
    var builder = new ProcessBuilder(java, "-cp", System.getProperty("java.class.path"),
        "-Dcamel.component.kafka.brokers=" + UNREACHABLE_BROKER, "org.apache.camel.main.Main");
    var env = builder.environment();
    env.putAll(SECRETS);
    env.put("SOAP_ADDRESS", "http://127.0.0.1:" + freePort() + "/soap/contractmutatie");
    env.put("SOAP_TRUSTSTORE_PATH", truststore.toString());
    env.put("CAMEL_MAIN_DURATIONMAXSECONDS", "3");
    var process = builder.redirectErrorStream(true).start();
    var output = process.getInputStream().readAllBytes();
    if (!process.waitFor(TIMEOUT_SECONDS, TimeUnit.SECONDS)) {
      process.destroyForcibly();
      throw new IllegalStateException("the SOAP app did not stop within " + TIMEOUT_SECONDS + " s");
    }
    exitCode = process.exitValue();
    log = new String(output, StandardCharsets.UTF_8);
    Files.writeString(LOG_FILE, log);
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

  /** The app starts the SOAP route and stops at the maximum duration with exit code 0. */
  @Test
  void appStartsAndStops() {
    assertEquals(0, exitCode, log);
    assertTrue(log.contains("Property-placeholders summary"), log);
    assertTrue(log.contains("Started soap-contractmutatie"), log);
  }

  /** No value of a secret from the environment appears in the log. */
  @Test
  void logHasNoSecretValue() {
    SECRETS.forEach((name, value) -> assertFalse(log.contains(value), name + " appears in the log"));
  }
}
