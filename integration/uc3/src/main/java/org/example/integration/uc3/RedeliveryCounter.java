// SPDX-License-Identifier: MPL-2.0
package org.example.integration.uc3;

import org.apache.camel.Exchange;
import org.apache.camel.Processor;

/**
 * Copies the redelivery counter into an exchange property before each redelivery.
 *
 * <p>The dead letter channel removes the header CamelRedeliveryCounter before it calls the dead-letter
 * route, and it keeps the exchange properties.
 */
public class RedeliveryCounter implements Processor {

  /** The exchange property with the number of redeliveries so far. */
  public static final String PROPERTY = "uc3RedeliveryCounter";

  @Override
  public void process(Exchange exchange) {
    exchange.setProperty(PROPERTY, exchange.getMessage().getHeader(Exchange.REDELIVERY_COUNTER, Integer.class));
  }
}
