// SPDX-License-Identifier: MPL-2.0
package org.example.integration.uc3;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.io.IOException;
import java.util.Map;
import java.util.Properties;
import org.apache.camel.impl.DefaultCamelContext;
import org.apache.camel.spi.PropertiesFunction;
import org.junit.jupiter.api.Test;

class ApplicationPropertiesTest {

  private static final Map<String, String> SSL_ENV = Map.of(
      "KAFKA_BOOTSTRAP_SERVERS", "kafka.example:20001",
      "KAFKA_SECURITY_PROTOCOL", "SSL",
      "KAFKA_SSL_TRUSTSTORE_LOCATION", "/etc/kafka/ca.crt",
      "KAFKA_SSL_KEYSTORE_KEY", "synthetic-key",
      "KAFKA_SSL_KEYSTORE_CERTIFICATE_CHAIN", "synthetic-chain");

  /** Reads application.properties from the classpath. */
  static Properties load() throws IOException {
    var properties = new Properties();
    try (var in = ApplicationPropertiesTest.class.getResourceAsStream("/application.properties")) {
      if (in == null) {
        throw new IOException("application.properties is not on the classpath");
      }
      properties.load(in);
    }
    return properties;
  }

  /** Reads env: placeholders from a map in place of the process environment. */
  private record EnvFunction(Map<String, String> env) implements PropertiesFunction {

    @Override
    public String getName() {
      return "env";
    }

    @Override
    public String apply(String remainder) {
      var parts = remainder.split(":", 2);
      return env.getOrDefault(parts[0], parts.length == 2 ? parts[1] : null);
    }
  }

  /** Resolves every option of the Kafka component with only the given environment. */
  private static Properties kafkaOptions(Map<String, String> env) throws Exception {
    var properties = load();
    var resolved = new Properties();
    try (var context = new DefaultCamelContext()) {
      context.getPropertiesComponent().setInitialProperties(properties);
      context.getPropertiesComponent().addPropertiesFunction(new EnvFunction(env));
      for (var key : properties.stringPropertyNames()) {
        if (key.startsWith("camel.component.kafka.")) {
          resolved.setProperty(key, context.resolvePropertyPlaceholders(properties.getProperty(key)));
        }
      }
    }
    return resolved;
  }

  /** The consumer URIs carry the group ids and the session settings of the replay. */
  @Test
  void consumerUrisKeepGroupAndTimeouts() throws Exception {
    var properties = load();
    var gold = properties.getProperty("uc3.gold.uri");
    var replay = properties.getProperty("uc3.replay.uri");

    assertTrue(gold.contains("groupId=uc3-hr-csv-delivery"), gold);
    assertTrue(replay.contains("groupId=uc3-replay"), replay);
    assertTrue(replay.contains("sessionTimeoutMs=6000"), replay);
    assertTrue(replay.contains("heartbeatIntervalMs=2000"), replay);
  }

  /** A poll error, such as a missing ACL at the first start, reconnects the consumer instead of stopping it. */
  @Test
  void pollErrorReconnects() throws Exception {
    assertEquals("RECONNECT", load().getProperty("camel.component.kafka.poll-on-error"));
  }

  /** The management server serves Prometheus metrics on port 9876. */
  @Test
  void managementServesMetrics() throws Exception {
    var properties = load();
    assertEquals("true", properties.getProperty("camel.management.enabled"));
    assertEquals("9876", properties.getProperty("camel.management.port"));
    assertEquals("true", properties.getProperty("camel.management.metrics-enabled"));
    assertEquals("true", properties.getProperty("camel.metrics.enabled"));
  }

  /** The database URL is a property with the Compose host as default. */
  @Test
  void databaseUrlIsAProperty() throws Exception {
    assertEquals("{{env:UC3_DB_URL:jdbc:postgresql://postgres:5432/uc3}}", load().getProperty("uc3.db-url"));
  }

  /** The Kafka options and the SASL password are placeholders with the Compose value as default. */
  @Test
  void kafkaOptionsDefaultToCompose() throws Exception {
    var properties = load();
    assertEquals("{{env:KAFKA_BOOTSTRAP_SERVERS:kafka:9092}}", properties.getProperty("camel.component.kafka.brokers"));
    assertEquals("{{env:KAFKA_SECURITY_PROTOCOL:SASL_PLAINTEXT}}",
        properties.getProperty("camel.component.kafka.security-protocol"));
    assertEquals("{{env:KAFKA_SSL_TRUSTSTORE_LOCATION:}}",
        properties.getProperty("camel.component.kafka.ssl-truststore-location"));
    assertEquals("{{env:KAFKA_UC3_PASSWORD:}}", properties.getProperty("uc3.kafka.password"));
  }

  /** Every Kafka option resolves with only the environment of SSL, so without a SASL password. */
  @Test
  void kafkaOptionsResolveWithSslOnly() throws Exception {
    var options = kafkaOptions(SSL_ENV);
    assertEquals("kafka.example:20001", options.getProperty("camel.component.kafka.brokers"));
    assertEquals("SSL", options.getProperty("camel.component.kafka.security-protocol"));
    assertEquals("/etc/kafka/ca.crt", options.getProperty("camel.component.kafka.ssl-truststore-location"));
    assertEquals("PEM", options.getProperty("camel.component.kafka.ssl-truststore-type"));
    assertEquals("PEM", options.getProperty("camel.component.kafka.ssl-keystore-type"));
  }

  /** The SFTP host and port and the CA file are placeholders with the Compose value as default. */
  @Test
  void sftpAndCaFileDefaultToCompose() throws Exception {
    var properties = load();
    var sftp = properties.getProperty("uc3.sftp.uri");
    var receiver = "sftp://{{env:UC3_SFTP_HOST:uc3-sftp-receiver}}:{{env:UC3_SFTP_PORT:2222}}/upload/hr?";
    assertTrue(sftp.startsWith(receiver), sftp);
    assertEquals("{{env:UC3_CA_FILE:/etc/certs/mkcert-root-ca.pem}}", properties.getProperty("uc3.ca-file"));
  }
}
