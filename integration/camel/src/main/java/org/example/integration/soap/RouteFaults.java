// SPDX-License-Identifier: MPL-2.0
package org.example.integration.soap;

import javax.xml.namespace.QName;
import org.apache.camel.ValidationException;
import org.apache.cxf.binding.soap.Soap11;
import org.apache.cxf.binding.soap.SoapFault;
import org.apache.kafka.common.KafkaException;

/** Builds the fixed SOAP faults that the route returns to the sender. */
public final class RouteFaults {

  static final String SCHEMA_MESSAGE = "Bericht voldoet niet aan het schema";
  static final String RETRY_MESSAGE = "Bericht niet verwerkt, probeer het opnieuw";
  static final String GENERIC_MESSAGE = "Bericht niet verwerkt";

  private RouteFaults() {}

  /**
   * Converts a route failure to a SOAP fault with a fixed message.
   *
   * @param cause the failure, kept as the cause of the fault
   * @return a {@code Client} fault for a schema error, otherwise a {@code Server} fault
   */
  public static SoapFault toSoapFault(Throwable cause) {
    QName sender = Soap11.getInstance().getSender();
    QName receiver = Soap11.getInstance().getReceiver();
    if (Causes.find(cause, ValidationException.class).isPresent()) {
      return new SoapFault(SCHEMA_MESSAGE, cause, sender);
    }
    if (Causes.find(cause, KafkaException.class).isPresent()) {
      return new SoapFault(RETRY_MESSAGE, cause, receiver);
    }
    return new SoapFault(GENERIC_MESSAGE, cause, receiver);
  }
}
