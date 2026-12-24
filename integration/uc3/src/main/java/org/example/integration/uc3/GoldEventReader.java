// SPDX-License-Identifier: MPL-2.0
package org.example.integration.uc3;

import com.fasterxml.jackson.core.JsonProcessingException;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import java.time.OffsetDateTime;
import java.time.format.DateTimeParseException;
import org.apache.camel.Exchange;
import org.apache.camel.Processor;

/** Reads the gold event from the message and sets the exchange property uc3Event. */
public class GoldEventReader implements Processor {

  private static final ObjectMapper MAPPER = new ObjectMapper();

  @Override
  public void process(Exchange exchange) {
    var ceId = exchange.getMessage().getHeader("ce_id", String.class);
    if (ceId == null || ceId.isBlank()) {
      throw new Uc3ConfigurationException("gold event has no ce_id header");
    }
    var text = exchange.getMessage().getBody(String.class);
    JsonNode body;
    try {
      body = text == null ? null : MAPPER.readTree(text);
    } catch (JsonProcessingException e) {
      throw new Uc3ConfigurationException("gold event body is not valid JSON");
    }
    if (body == null) {
      throw new Uc3ConfigurationException("gold event body is not valid JSON");
    }
    var runId = body.path("run_id");
    if (!runId.isTextual() || runId.asText().isBlank()) {
      throw new Uc3ConfigurationException("gold event has no run_id");
    }
    var max = body.path("max_modified_at");
    try {
      exchange.setProperty("uc3Event", new GoldEvent(ceId, runId.asText(),
          max.isTextual() ? OffsetDateTime.parse(max.asText()) : null));
    } catch (DateTimeParseException e) {
      throw new Uc3ConfigurationException("gold event has an invalid max_modified_at");
    }
  }
}
