// SPDX-License-Identifier: MPL-2.0
package nl.hhs.integration.uc3;

import com.fasterxml.jackson.core.JsonProcessingException;
import com.fasterxml.jackson.databind.ObjectMapper;
import java.time.OffsetDateTime;
import java.time.ZoneOffset;
import java.time.format.DateTimeFormatter;
import java.time.temporal.ChronoUnit;
import java.util.LinkedHashMap;
import java.util.Map;
import org.apache.camel.component.kafka.KafkaConstants;

/** The CloudEvent that reports a delivery on the topic srdp.uc3.delivered. */
public final class DeliveryEvent {

  private static final String SUBJECT = "hhs_uc3/hr_csv_delivery";
  private static final DateTimeFormatter MICROS =
      DateTimeFormatter.ofPattern("uuuu-MM-dd'T'HH:mm:ss.SSSSSS'Z'");
  private static final DateTimeFormatter SECONDS = DateTimeFormatter.ofPattern("uuuu-MM-dd'T'HH:mm:ss'Z'");
  private static final ObjectMapper MAPPER = new ObjectMapper();

  private final String json;
  private final Map<String, String> headers;

  private DeliveryEvent(String json, Map<String, String> headers) {
    this.json = json;
    this.headers = headers;
  }

  /**
   * Builds the event of a delivery.
   *
   * @param row the delivery row
   * @param runId the run id of the gold event
   * @param replay true when a replay sends the event again
   * @return the event
   */
  public static DeliveryEvent from(DeliveryRow row, String runId, boolean replay) {
    var value = MAPPER.createObjectNode();
    value.putArray("asset_key").add("hhs_uc3").add("hr_csv_delivery");
    value.put("source_ce_id", row.ceId());
    value.put("run_id", runId);
    value.put("file_name", row.fileName());
    value.put("changed_since", formatMicros(row.changedSince()));
    value.put("max_modified_at", formatMicros(row.maxModifiedAt()));
    value.put("replay", replay);
    value.put("row_count", row.rowCount());
    var headers = new LinkedHashMap<String, String>();
    headers.put("ce_specversion", "1.0");
    headers.put("ce_id", runId + ":" + SUBJECT);
    headers.put("ce_source", "/srdp/hhs-uc3");
    headers.put("ce_type", "srdp.asset.materialized");
    headers.put("ce_time", SECONDS.format(row.deliveredAt().withOffsetSameInstant(ZoneOffset.UTC)
        .truncatedTo(ChronoUnit.SECONDS)));
    headers.put("ce_subject", SUBJECT);
    headers.put("content-type", "application/json");
    headers.put(KafkaConstants.KEY, SUBJECT);
    try {
      return new DeliveryEvent(MAPPER.writeValueAsString(value), Map.copyOf(headers));
    } catch (JsonProcessingException e) {
      throw new IllegalStateException("cannot write the delivery event", e);
    }
  }

  /** Returns the JSON value of the event. */
  public String toJson() {
    return json;
  }

  /** Returns the CloudEvents headers and the Kafka key. */
  public Map<String, String> headers() {
    return headers;
  }

  /**
   * Formats a time in UTC with microseconds, or returns null for null.
   *
   * @param time the time
   * @return the text, such as 2026-12-22T08:00:12.000000Z
   */
  static String formatMicros(OffsetDateTime time) {
    return time == null ? null : MICROS.format(time.withOffsetSameInstant(ZoneOffset.UTC));
  }
}
