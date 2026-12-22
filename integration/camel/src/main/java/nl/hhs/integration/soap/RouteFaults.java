// SPDX-License-Identifier: MPL-2.0
package nl.hhs.integration.soap;

import java.util.Collections;
import java.util.IdentityHashMap;
import java.util.Set;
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
    if (hasCause(cause, ValidationException.class)) {
      return new SoapFault(SCHEMA_MESSAGE, cause, sender);
    }
    if (hasCause(cause, KafkaException.class)) {
      return new SoapFault(RETRY_MESSAGE, cause, receiver);
    }
    return new SoapFault(GENERIC_MESSAGE, cause, receiver);
  }

  private static boolean hasCause(Throwable start, Class<? extends Throwable> type) {
    Set<Throwable> seen = Collections.newSetFromMap(new IdentityHashMap<>());
    for (Throwable current = start; current != null && seen.add(current);
        current = current.getCause()) {
      if (type.isInstance(current)) {
        return true;
      }
    }
    return false;
  }
}
