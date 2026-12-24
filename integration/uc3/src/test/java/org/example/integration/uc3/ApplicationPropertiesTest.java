// SPDX-License-Identifier: MPL-2.0
package org.example.integration.uc3;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.io.IOException;
import java.util.Properties;
import org.junit.jupiter.api.Test;

class ApplicationPropertiesTest {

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
}
