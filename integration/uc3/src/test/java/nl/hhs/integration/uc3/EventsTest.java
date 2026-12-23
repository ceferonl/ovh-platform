// SPDX-License-Identifier: MPL-2.0
package nl.hhs.integration.uc3;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.time.OffsetDateTime;
import org.apache.camel.Exchange;
import org.apache.camel.component.kafka.KafkaConstants;
import org.apache.camel.language.bean.RuntimeBeanExpressionException;
import org.apache.camel.impl.DefaultCamelContext;
import org.apache.camel.support.DefaultExchange;
import org.junit.jupiter.api.Test;

class EventsTest {

  private static final OffsetDateTime T1 = OffsetDateTime.parse("2026-12-22T08:00:00.000000Z");
  private static final OffsetDateTime T2 = OffsetDateTime.parse("2026-12-22T08:09:41.123456Z");

  private static Exchange exchange(String ceId, String body) {
    var exchange = new DefaultExchange(new DefaultCamelContext());
    if (ceId != null) {
      exchange.getMessage().setHeader("ce_id", ceId);
    }
    exchange.getMessage().setBody(body);
    return exchange;
  }

  @Test
  void nullEventMaxIsNotNew() {
    assertFalse(Watermarks.isNew(null, null));
    assertFalse(Watermarks.isNew(null, T1));
  }

  @Test
  void equalToStoredIsNotNew() {
    assertFalse(Watermarks.isNew(T1, T1));
  }

  @Test
  void earlierThanStoredIsNotNew() {
    assertFalse(Watermarks.isNew(T1, T2));
  }

  @Test
  void laterThanStoredIsNew() {
    assertTrue(Watermarks.isNew(T2, T1));
  }

  @Test
  void noStoredIsNew() {
    assertTrue(Watermarks.isNew(T1, null));
  }

  @Test
  void goldEventSetsFileName() throws Exception {
    var exchange = exchange("r1:gold/hr_employee",
        "{\"run_id\":\"r1\",\"max_modified_at\":\"2026-12-22T08:09:41.123456Z\",\"other\":1}");
    new GoldEventReader().process(exchange);
    var event = exchange.getProperty("uc3Event", GoldEvent.class);
    assertEquals("r1:gold/hr_employee", event.sourceCeId());
    assertEquals("r1", event.runId());
    assertEquals(T2, event.maxModifiedAt());
    assertEquals("hhs-hr-medewerkers-r1.csv", event.fileName());
  }

  @Test
  void goldEventWithNullMaxHasNullTime() throws Exception {
    var exchange = exchange("r1:gold/hr_employee", "{\"run_id\":\"r1\",\"max_modified_at\":null}");
    new GoldEventReader().process(exchange);
    assertNull(exchange.getProperty("uc3Event", GoldEvent.class).maxModifiedAt());
  }

  @Test
  void goldEventWithoutRunIdIsConfigurationError() {
    var exchange = exchange("r1:gold/hr_employee", "{\"max_modified_at\":null}");
    assertThrows(Uc3ConfigurationException.class, () -> new GoldEventReader().process(exchange));
  }

  @Test
  void malformedGoldEventIsConfigurationError() {
    var exchange = exchange("r1:gold/hr_employee", "secret-body");
    var error = assertThrows(Uc3ConfigurationException.class, () -> new GoldEventReader().process(exchange));
    assertEquals("gold event body is not valid JSON", error.getMessage());
  }

  @Test
  void nullGoldEventBodyIsConfigurationError() {
    var exchange = exchange("r1:gold/hr_employee", null);
    var error = assertThrows(Uc3ConfigurationException.class, () -> new GoldEventReader().process(exchange));
    assertEquals("gold event body is not valid JSON", error.getMessage());
  }

  @Test
  void goldEventWithoutCeIdIsConfigurationError() {
    var exchange = exchange(null, "{\"run_id\":\"r1\"}");
    assertThrows(Uc3ConfigurationException.class, () -> new GoldEventReader().process(exchange));
  }

  @Test
  void deliveryEventFollowsContract() throws Exception {
    var row = new DeliveryRow("r1:gold/hr_employee", "hhs-hr-medewerkers-r1.csv", 3, null, T2,
        OffsetDateTime.parse("2026-12-22T08:10:01.987654Z"), false);
    var event = DeliveryEvent.from(row, "r1", false);
    assertEquals("{\"asset_key\":[\"hhs_uc3\",\"hr_csv_delivery\"],\"source_ce_id\":\"r1:gold/hr_employee\","
        + "\"run_id\":\"r1\",\"file_name\":\"hhs-hr-medewerkers-r1.csv\",\"changed_since\":null,"
        + "\"max_modified_at\":\"2026-12-22T08:09:41.123456Z\",\"replay\":false,\"row_count\":3}", event.toJson());
    var headers = event.headers();
    assertEquals("1.0", headers.get("ce_specversion"));
    assertEquals("r1:hhs_uc3/hr_csv_delivery", headers.get("ce_id"));
    assertEquals("/srdp/hhs-uc3", headers.get("ce_source"));
    assertEquals("srdp.asset.materialized", headers.get("ce_type"));
    assertEquals("2026-12-22T08:10:01Z", headers.get("ce_time"));
    assertEquals("hhs_uc3/hr_csv_delivery", headers.get("ce_subject"));
    assertEquals("application/json", headers.get("content-type"));
    assertEquals("hhs_uc3/hr_csv_delivery", headers.get(KafkaConstants.KEY));
  }

  @Test
  void deliveryEventWritesChangedSinceAndReplay() throws Exception {
    var row = new DeliveryRow("r1:gold/hr_employee", "f.csv", 1, T1, T2, T2, true);
    var json = DeliveryEvent.from(row, "r1", true).toJson();
    assertTrue(json.contains("\"changed_since\":\"2026-12-22T08:00:00.000000Z\""), json);
    assertTrue(json.contains("\"replay\":true"), json);
  }

  @Test
  void deadLetterHeadersHaveNoMessage() throws Exception {
    var exchange = exchange("r1:gold/hr_employee", "{}");
    exchange.setProperty(Exchange.EXCEPTION_CAUGHT, new java.io.IOException("token=abc"));
    exchange.setProperty(RedeliveryCounter.PROPERTY, 4);
    exchange.getMessage().setHeader("ce_subject", "gold/hr_employee");
    new DeadLetterHeaders().process(exchange);
    var headers = exchange.getMessage().getHeaders();
    assertEquals("java.io.IOException", headers.get("uc3_error"));
    assertEquals("5", headers.get("uc3_attempts"));
    assertEquals("gold/hr_employee", headers.get(KafkaConstants.KEY));
    assertTrue(headers.get("uc3_failed_at").toString().matches("\\d{4}-\\d{2}-\\d{2}T\\d{2}:\\d{2}:\\d{2}Z"));
    headers.values().forEach(v -> assertFalse(String.valueOf(v).contains("abc")));
  }

  @Test
  void missingCounterGivesOneAttempt() throws Exception {
    var exchange = exchange("r1:gold/hr_employee", "{}");
    exchange.setProperty(Exchange.EXCEPTION_CAUGHT, new IllegalStateException("x"));
    new DeadLetterHeaders().process(exchange);
    assertEquals("1", exchange.getMessage().getHeader("uc3_attempts"));
  }

  @Test
  void deadLetterErrorSkipsCamelWrapper() throws Exception {
    var exchange = exchange("r1:gold/hr_employee", "{}");
    exchange.setProperty(Exchange.EXCEPTION_CAUGHT,
        new RuntimeBeanExpressionException(exchange, "personSource", "changedPersons",
            new Uc3ConfigurationException("x")));
    new DeadLetterHeaders().process(exchange);
    assertEquals(Uc3ConfigurationException.class.getName(), exchange.getMessage().getHeader("uc3_error"));
  }

  @Test
  void redeliveryCounterBecomesProperty() {
    var exchange = exchange("r1:gold/hr_employee", "{}");
    exchange.getMessage().setHeader(Exchange.REDELIVERY_COUNTER, 3);
    new RedeliveryCounter().process(exchange);
    assertEquals(3, exchange.getProperty(RedeliveryCounter.PROPERTY));
  }

  @Test
  void headerBytesBecomeText() {
    var deserializer = new StringHeaderDeserializer();
    assertEquals("gold/hr_employee",
        deserializer.deserialize("ce_subject", "gold/hr_employee".getBytes(java.nio.charset.StandardCharsets.UTF_8)));
    assertNull(deserializer.deserialize("ce_subject", null));
  }
}
