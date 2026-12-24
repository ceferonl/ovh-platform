// SPDX-License-Identifier: MPL-2.0
package org.example.integration.uc3;

import java.time.Clock;
import java.time.Instant;
import java.time.ZoneOffset;
import java.time.format.DateTimeFormatter;
import java.time.temporal.ChronoUnit;
import org.apache.camel.Exchange;
import org.apache.camel.Processor;
import org.apache.camel.RuntimeCamelException;
import org.apache.camel.component.kafka.KafkaConstants;

/**
 * Sets the dead-letter headers, without the text of the exception.
 *
 * <p>uc3_attempts is the counter that {@link RedeliveryCounter} kept plus one, or 1 without a counter.
 * uc3_error is the class of the first cause that is not a Camel wrapper exception.
 */
public class DeadLetterHeaders implements Processor {

  private static final DateTimeFormatter SECONDS =
      DateTimeFormatter.ofPattern("uuuu-MM-dd'T'HH:mm:ss'Z'").withZone(ZoneOffset.UTC);

  private final Clock clock;

  public DeadLetterHeaders() {
    this(Clock.systemUTC());
  }

  DeadLetterHeaders(Clock clock) {
    this.clock = clock;
  }

  @Override
  public void process(Exchange exchange) {
    var message = exchange.getMessage();
    var cause = exchange.getProperty(Exchange.EXCEPTION_CAUGHT, Throwable.class);
    while (cause instanceof RuntimeCamelException && cause.getCause() != null) {
      cause = cause.getCause();
    }
    var counter = exchange.getProperty(RedeliveryCounter.PROPERTY, 0, Integer.class);
    message.setHeader("uc3_error", cause == null ? "unknown" : cause.getClass().getName());
    message.setHeader("uc3_failed_at", SECONDS.format(Instant.now(clock).truncatedTo(ChronoUnit.SECONDS)));
    message.setHeader("uc3_attempts", Integer.toString(counter + 1));
    message.setHeader(KafkaConstants.KEY, message.getHeader("ce_subject", String.class));
  }
}
