// SPDX-License-Identifier: MPL-2.0
package org.example.integration.soap;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertSame;

import javax.xml.transform.TransformerException;
import org.apache.camel.ValidationException;
import org.apache.cxf.binding.soap.Soap11;
import org.apache.cxf.binding.soap.SoapFault;
import org.apache.kafka.common.KafkaException;
import org.junit.jupiter.api.Test;

class RouteFaultsTest {

  @Test
  void validationErrorGivesClientFault() {
    Throwable cause = new ValidationException(null, "invalid");
    SoapFault fault = RouteFaults.toSoapFault(cause);
    assertEquals(Soap11.getInstance().getSender(), fault.getFaultCode());
    assertEquals("Bericht voldoet niet aan het schema", fault.getMessage());
    assertSame(cause, fault.getCause());
  }

  @Test
  void kafkaErrorGivesRetryableServerFault() {
    Throwable cause = new IllegalStateException(new KafkaException("down"));
    SoapFault fault = RouteFaults.toSoapFault(cause);
    assertEquals(Soap11.getInstance().getReceiver(), fault.getFaultCode());
    assertEquals("Bericht niet verwerkt, probeer het opnieuw", fault.getMessage());
    assertSame(cause, fault.getCause());
  }

  @Test
  void otherErrorGivesServerFault() {
    Throwable cause = new TransformerException("xslt");
    SoapFault fault = RouteFaults.toSoapFault(cause);
    assertEquals(Soap11.getInstance().getReceiver(), fault.getFaultCode());
    assertEquals("Bericht niet verwerkt", fault.getMessage());
    assertSame(cause, fault.getCause());
  }
}
