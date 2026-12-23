// SPDX-License-Identifier: MPL-2.0
package nl.hhs.integration.uc3;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertInstanceOf;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertTrue;

import com.fasterxml.jackson.databind.ObjectMapper;
import io.micrometer.prometheusmetrics.PrometheusMeterRegistry;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.Set;
import org.apache.camel.component.kafka.KafkaConstants;
import org.junit.jupiter.api.Test;

class Uc3RouteTest extends RouteTestSupport {

  private static final ObjectMapper MAPPER = new ObjectMapper();
  private static final Set<String> DELIVERED_HEADERS = Set.of("ce_specversion", "ce_id", "ce_source", "ce_type",
      "ce_time", "ce_subject", "content-type", KafkaConstants.KEY, KafkaConstants.MANUAL_COMMIT);
  private static final String SECRET_TEXT = "OEAPI request failed with HTTP 403";

  @Override
  String routeFiles() {
    return "classpath:routes/common.camel.yaml,classpath:routes/deliver.camel.yaml,"
        + "classpath:routes/gold-event.camel.yaml";
  }

  @Override
  Map.Entry<String, String> input() {
    return Map.entry("uc3.gold.uri", "direct:gold");
  }

  /** The meters exist at 0 before the first event, so Prometheus sees a series from the start. */
  @Test
  void metersExistAtZeroBeforeFirstEvent() {
    var succeeded = meters().find("uc3.deliveries").tag("outcome", "succeeded").counter();
    var failed = meters().find("uc3.deliveries").tag("outcome", "failed").counter();
    var dead = meters().find("uc3.dead.letters").counter();
    var timer = meters().find("uc3.delivery.duration").timer();
    assertNotNull(succeeded, "succeeded");
    assertNotNull(failed, "failed");
    assertNotNull(dead, "dead letters");
    assertNotNull(timer, "timer");
    assertEquals(0.0, succeeded.count());
    assertEquals(0.0, failed.count());
    assertEquals(0.0, dead.count());
    assertEquals(0L, timer.count());
  }

  /** The tests measure the same registry type as /observe/metrics serves. */
  @Test
  void metersArePrometheus() {
    assertInstanceOf(PrometheusMeterRegistry.class, meters());
  }

  /** M is after W: one CSV file, one delivery event with the seven headers, one commit. */
  @Test
  void deliversNewEvent() throws Exception {
    store.watermark = WATERMARK;

    sendGold();

    assertEquals(1, sftp().getReceivedCounter(), "sftp");
    var file = sftp().getReceivedExchanges().getFirst();
    assertEquals("hhs-hr-medewerkers-r1.csv", file.getMessage().getHeader("CamelFileName"));
    assertEquals(CSV, text(file));
    assertEquals(List.of(WATERMARK), persons.calls);
    assertEquals(1, delivered().getReceivedCounter(), "delivered");
    var event = delivered().getReceivedExchanges().getFirst().getMessage();
    assertEquals(DELIVERED_HEADERS, event.getHeaders().keySet());
    assertEquals("1.0", event.getHeader("ce_specversion"));
    assertEquals("r1:hhs_uc3/hr_csv_delivery", event.getHeader("ce_id"));
    assertEquals("/srdp/hhs-uc3", event.getHeader("ce_source"));
    assertEquals("srdp.asset.materialized", event.getHeader("ce_type"));
    assertEquals("2026-12-22T08:10:01Z", event.getHeader("ce_time"));
    assertEquals("hhs_uc3/hr_csv_delivery", event.getHeader("ce_subject"));
    assertEquals("application/json", event.getHeader("content-type"));
    assertEquals("hhs_uc3/hr_csv_delivery", event.getHeader(KafkaConstants.KEY));
    var value = MAPPER.readTree(event.getBody(String.class));
    assertEquals(CE_ID, value.get("source_ce_id").asText());
    assertEquals("hhs-hr-medewerkers-r1.csv", value.get("file_name").asText());
    assertEquals("2026-12-22T08:00:00.000000Z", value.get("changed_since").asText());
    assertEquals("2026-12-22T08:09:41.123456Z", value.get("max_modified_at").asText());
    assertFalse(value.get("replay").asBoolean());
    assertEquals(1, value.get("row_count").asInt());
    assertTrue(store.rows.get(CE_ID).reported(), "reported");
    assertEquals(EVENT_MAX, store.watermark);
    assertEquals(1, commits.get(), "commits");
    assertEquals(1.0, count("uc3.deliveries", "succeeded"));
    assertEquals(1L, timerCount());
    assertEquals(1, meters().find("uc3.deliveries").tag("outcome", "succeeded").counters().size());
    assertEquals(1, meters().find("uc3.delivery.duration").timers().size());
  }

  /** An event for gold/hr_contract only commits. */
  @Test
  void skipsOtherSubject() {
    send("gold/hr_contract", GOLD_BODY);

    assertTrue(persons.calls.isEmpty(), "person calls");
    assertEquals(0, sftp().getReceivedCounter(), "sftp");
    assertEquals(1, commits.get(), "commits");
  }

  /** W is set and M equals W: no person call, no file, one commit. */
  @Test
  void skipsEventWithoutNews() {
    store.watermark = EVENT_MAX;

    sendGold();

    assertTrue(persons.calls.isEmpty(), "person calls");
    assertEquals(0, sftp().getReceivedCounter(), "sftp");
    assertEquals(0, delivered().getReceivedCounter(), "delivered");
    assertEquals(1, commits.get(), "commits");
    assertEquals(0.0, count("uc3.deliveries", "succeeded"));
    assertEquals(0L, timerCount());
  }

  /** The row is reported already: no file, and no delivery counted. */
  @Test
  void alreadyReportedCountsNothing() {
    storeRow(true);

    sendGold();

    assertEquals(0, sftp().getReceivedCounter(), "sftp");
    assertEquals(0.0, count("uc3.deliveries", "succeeded"));
    assertEquals(0L, timerCount());
  }

  /** max_modified_at is null: no person call, one commit. */
  @Test
  void skipsNullMaxModifiedAt() {
    send("gold/hr_employee", "{\"run_id\":\"r1\",\"max_modified_at\":null}");

    assertTrue(persons.calls.isEmpty(), "person calls");
    assertEquals(0, sftp().getReceivedCounter(), "sftp");
    assertEquals(1, commits.get(), "commits");
  }

  /** No watermark: the person call has no changed_since, and the watermark becomes M. */
  @Test
  void firstDeliveryHasNoChangedSince() {
    sendGold();

    assertEquals(1, persons.calls.size(), "person calls");
    assertNull(persons.calls.getFirst());
    assertEquals(EVENT_MAX, store.watermark);
    assertNull(store.rows.get(CE_ID).changedSince());
  }

  /** The same ce_id twice: one file, two commits. */
  @Test
  void duplicateCeIdOnlyCommits() {
    sendGold();
    sendGold();

    assertEquals(1, sftp().getReceivedCounter(), "sftp");
    assertEquals(1, persons.calls.size(), "person calls");
    assertEquals(2, commits.get(), "commits");
  }

  /** The delivery event fails once: the retry publishes it again and writes no second file. */
  @Test
  void publishFailureRetriesOnlyTheReport() {
    delivered().whenExchangeReceived(1, exchange -> {
      throw new IOException("broker down");
    });

    sendGold();

    assertEquals(1, sftp().getReceivedCounter(), "sftp");
    assertEquals(1, persons.calls.size(), "person calls");
    assertEquals(2, delivered().getReceivedCounter(), "delivery attempts, of which the first failed");
    assertTrue(store.rows.get(CE_ID).reported(), "reported");
    assertEquals(0, deadLetters().getReceivedCounter(), "dead letters");
    assertEquals(1, commits.get(), "commits");
    assertEquals(1.0, count("uc3.deliveries", "succeeded"));
    assertEquals(1L, timerCount());
  }

  /** The store has the row with reported=false: only the delivery event goes out. */
  @Test
  void unreportedRowOnlyPublishes() {
    storeRow(false);

    sendGold();

    assertTrue(persons.calls.isEmpty(), "person calls");
    assertEquals(0, sftp().getReceivedCounter(), "sftp");
    assertEquals(1, delivered().getReceivedCounter(), "delivered");
    assertTrue(store.rows.get(CE_ID).reported(), "reported");
    assertEquals(1, commits.get(), "commits");
    assertEquals(0.0, count("uc3.deliveries", "succeeded"));
    assertEquals(0L, timerCount());
  }

  /** SFTP always fails: five attempts, then the original record on the DLT with uc3_attempts 5. */
  @Test
  void sftpFailureGoesToDltAfterRetries() {
    store.watermark = WATERMARK;
    sftp().whenAnyExchangeReceived(exchange -> {
      throw new IOException("receiver down");
    });

    sendGold();

    assertEquals(5, sftp().getReceivedCounter(), "sftp attempts");
    assertEquals(1, deadLetters().getReceivedCounter(), "dead letters");
    var record = deadLetters().getReceivedExchanges().getFirst().getMessage();
    assertEquals("5", record.getHeader("uc3_attempts"));
    assertEquals(IOException.class.getName(), record.getHeader("uc3_error"));
    assertEquals("srdp.asset.materialized", record.getHeader("ce_type"));
    assertEquals("gold/hr_employee", record.getHeader("ce_subject"));
    assertEquals(CE_ID, record.getHeader("ce_id"));
    assertEquals("gold/hr_employee", record.getHeader(KafkaConstants.KEY));
    assertEquals(GOLD_BODY, record.getBody(String.class));
    assertEquals(0, delivered().getReceivedCounter(), "delivered");
    assertEquals(1, commits.get(), "commits");
    assertEquals(WATERMARK, store.watermark);
    assertFalse(repository.contains(CE_ID), "a replay must still deliver the event");
    assertEquals(1.0, count("uc3.deliveries", "failed"));
    assertEquals(1.0, count("uc3.dead.letters", null));
    assertEquals(0.0, count("uc3.deliveries", "succeeded"));
  }

  /** The person source throws a configuration error: no retry, one dead letter without the message. */
  @Test
  void forbiddenGoesToDltWithoutRetry() {
    persons.failWith(new Uc3ConfigurationException(SECRET_TEXT));

    sendGold();

    assertEquals(1, persons.calls.size(), "person calls");
    assertEquals(1, deadLetters().getReceivedCounter(), "dead letters");
    var record = deadLetters().getReceivedExchanges().getFirst().getMessage();
    assertEquals("1", record.getHeader("uc3_attempts"));
    assertEquals(Uc3ConfigurationException.class.getName(), record.getHeader("uc3_error"));
    record.getHeaders().values().forEach(value -> assertFalse(String.valueOf(value).contains(SECRET_TEXT)));
    assertEquals(1, commits.get(), "commits");
    assertFalse(repository.contains(CE_ID), "a replay must still deliver the event");
    assertEquals(1.0, count("uc3.deliveries", "failed"));
  }

  /** The dead-letter topic fails: no commit, so Kafka gives the record again. */
  @Test
  void deadLetterFailureDoesNotCommit() {
    sftp().whenAnyExchangeReceived(exchange -> {
      throw new IOException("receiver down");
    });
    deadLetters().whenAnyExchangeReceived(exchange -> {
      throw new IOException("broker down");
    });

    var exchange = sendGold();

    assertTrue(exchange.isFailed(), "failed exchange");
    assertEquals(0, commits.get(), "commits");
  }

  /** The dead-letter write fails: the delivery counts as failed, but no dead letter is counted. */
  @Test
  void deadLetterFailureCountsNoDeadLetter() {
    sftp().whenAnyExchangeReceived(exchange -> {
      throw new IOException("receiver down");
    });
    deadLetters().whenAnyExchangeReceived(exchange -> {
      throw new IOException("broker down");
    });

    sendGold();

    assertEquals(1.0, count("uc3.deliveries", "failed"));
    assertEquals(0.0, count("uc3.dead.letters", null));
  }

  /** ce_subject arrives as Kafka header bytes and passes the filter as text. */
  @Test
  void stringHeadersPassTheFilter() {
    var subject = new StringHeaderDeserializer()
        .deserialize("ce_subject", "gold/hr_employee".getBytes(StandardCharsets.UTF_8));

    send(subject, GOLD_BODY);

    assertEquals(1, sftp().getReceivedCounter(), "sftp");
  }

  /** The default setting does not halt, and the route records the delivery. */
  @Test
  void defaultSettingDoesNotHalt() {
    sendGold();

    assertTrue(halts.isEmpty(), "halts");
    assertTrue(store.rows.containsKey(CE_ID), "row");
  }

  /** The halt comes after the SFTP write and before the delivery row. */
  @Test
  void haltComesAfterWriteBeforeRecord() {
    var stateAtHalt = new ArrayList<String>();
    halt = new HaltAfterWrite(true, code -> {
      halts.add(code);
      stateAtHalt.add("sftp=" + sftp().getReceivedCounter() + " rows=" + store.rows.size());
    });

    sendGold();

    assertEquals(List.of(137), halts);
    assertEquals(List.of("sftp=1 rows=0"), stateAtHalt);
  }
}
