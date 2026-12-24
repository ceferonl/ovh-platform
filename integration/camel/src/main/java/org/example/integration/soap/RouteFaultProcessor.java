// SPDX-License-Identifier: MPL-2.0
package org.example.integration.soap;

import org.apache.camel.Exchange;
import org.apache.camel.Processor;

/** Turns the exception caught in the route into the SOAP fault for the sender. */
public final class RouteFaultProcessor implements Processor {

  /**
   * Throws the fault of {@link RouteFaults#toSoapFault} for the caught exception.
   *
   * @throws IllegalStateException if the exchange holds no caught exception
   */
  @Override
  public void process(Exchange exchange) {
    Throwable caught = exchange.getProperty(Exchange.EXCEPTION_CAUGHT, Throwable.class);
    if (caught == null) {
      throw new IllegalStateException(
          "no " + Exchange.EXCEPTION_CAUGHT + " on exchange " + exchange.getExchangeId());
    }
    throw RouteFaults.toSoapFault(caught);
  }
}
