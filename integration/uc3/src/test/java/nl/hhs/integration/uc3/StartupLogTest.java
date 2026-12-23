// SPDX-License-Identifier: MPL-2.0
package nl.hhs.integration.uc3;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.io.IOException;
import java.net.URISyntaxException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.Base64;
import java.util.Map;
import java.util.concurrent.TimeUnit;
import org.junit.jupiter.api.BeforeAll;
import org.junit.jupiter.api.Test;

/** Starts the UC3 app in its own JVM with synthetic secrets in the environment and reads its log. */
class StartupLogTest {

  private static final long TIMEOUT_SECONDS = 90;
  private static final Path LOG_FILE = Path.of("target", "startup-log.txt");
  private static final String UNREACHABLE_BROKER = "127.0.0.1:1";
  private static final Map<String, String> SECRETS = Map.of(
      "UC3_DB_PASSWORD", "synthetic-db-password-7f3a",
      "KAFKA_UC3_PASSWORD", "synthetic-kafka-password-91c2",
      "UC3_SFTP_CLIENT_PRIVATE_KEY",
      Base64.getEncoder().encodeToString("synthetic-sftp-key-4d8e".getBytes(StandardCharsets.UTF_8)),
      "HHS_UC3_CLIENT_SECRET", "synthetic-client-secret-b605");

  private static int exitCode;
  private static String log;

  /** Runs Camel Main with every route file for three seconds, without Kafka, Postgres, SFTP or Zitadel. */
  @BeforeAll
  static void runApp() throws IOException, InterruptedException, URISyntaxException {
    var java = Path.of(System.getProperty("java.home"), "bin", "java").toString();
    var builder = new ProcessBuilder(java, "-cp", System.getProperty("java.class.path"),
        "-Dcamel.component.kafka.brokers=" + UNREACHABLE_BROKER, "org.apache.camel.main.Main");
    var env = builder.environment();
    env.putAll(SECRETS);
    env.put("HHS_UC3_CLIENT_ID", "synthetic-client-id");
    env.put("SRDP_PROJECT_ID", "synthetic-project");
    env.put("HHS_UC3_OEAPI_BASE_URL", "http://127.0.0.1:1/v2/oeapi");
    env.put("HHS_UC3_TOKEN_URL", "http://127.0.0.1:1/oauth/v2/token");
    env.put("UC3_CA_FILE", Path.of(StartupLogTest.class.getResource("/test-ca.pem").toURI()).toString());
    env.put("CAMEL_MAIN_CONFIGURATIONCLASSES", OfflineUc3Configuration.class.getName());
    env.put("CAMEL_MAIN_ROUTESINCLUDEPATTERN", "classpath:routes/*.camel.yaml");
    env.put("CAMEL_MAIN_DURATIONMAXSECONDS", "3");
    env.put("CAMEL_MANAGEMENT_ENABLED", "false");
    var process = builder.redirectErrorStream(true).start();
    var output = process.getInputStream().readAllBytes();
    if (!process.waitFor(TIMEOUT_SECONDS, TimeUnit.SECONDS)) {
      process.destroyForcibly();
      throw new IllegalStateException("the UC3 app did not stop within " + TIMEOUT_SECONDS + " s");
    }
    exitCode = process.exitValue();
    log = new String(output, StandardCharsets.UTF_8);
    Files.writeString(LOG_FILE, log);
  }

  /** The app starts all routes and stops at the maximum duration with exit code 0. */
  @Test
  void appStartsAndStops() {
    assertEquals(0, exitCode, log);
    assertTrue(log.contains("Property-placeholders summary"), log);
    assertTrue(log.contains("Started uc3-replay"), log);
  }

  /** No value of a secret from the environment appears in the log. */
  @Test
  void logHasNoSecretValue() {
    SECRETS.forEach((name, value) -> assertFalse(log.contains(value), name + " appears in the log"));
  }
}
