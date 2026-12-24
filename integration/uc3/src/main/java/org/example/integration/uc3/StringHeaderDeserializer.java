// SPDX-License-Identifier: MPL-2.0
package org.example.integration.uc3;

import java.nio.charset.StandardCharsets;
import org.apache.camel.component.kafka.serde.KafkaHeaderDeserializer;

/** Turns every Kafka header value into a UTF-8 string, so CloudEvents headers reach Camel as text. */
public class StringHeaderDeserializer implements KafkaHeaderDeserializer {

  @Override
  public Object deserialize(String key, byte[] value) {
    return value == null ? null : new String(value, StandardCharsets.UTF_8);
  }
}
