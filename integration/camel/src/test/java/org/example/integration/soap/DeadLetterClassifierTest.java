// SPDX-License-Identifier: MPL-2.0
package org.example.integration.soap;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.util.Optional;
import java.util.stream.Stream;
import javax.xml.transform.TransformerException;
import org.apache.camel.ValidationException;
import org.apache.cxf.binding.soap.Soap11;
import org.apache.cxf.binding.soap.SoapFault;
import org.apache.kafka.common.KafkaException;
import org.apache.wss4j.common.ext.WSSecurityException;
import org.apache.wss4j.common.ext.WSSecurityException.ErrorCode;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.Arguments;
import org.junit.jupiter.params.provider.MethodSource;

class DeadLetterClassifierTest {

  private static SoapFault wrap(Throwable cause) {
    return new SoapFault("fault", cause, Soap11.getInstance().getSender());
  }

  private static Arguments row(Throwable fault, boolean started, DeadLetterReason expected) {
    return Arguments.of(fault, started, expected);
  }

  static Stream<Arguments> rows() {
    return Stream.of(
        row(wrap(new MessageTooLargeException(262144)), false, DeadLetterReason.MESSAGE_TOO_LARGE),
        row(wrap(new WSSecurityException(ErrorCode.FAILED_CHECK)), false,
            DeadLetterReason.SIGNATURE_INVALID),
        row(wrap(new WSSecurityException(ErrorCode.FAILED_AUTHENTICATION)), false,
            DeadLetterReason.CERTIFICATE_UNTRUSTED),
        row(wrap(new WSSecurityException(ErrorCode.FAILURE, "certpath")), false,
            DeadLetterReason.CERTIFICATE_UNTRUSTED),
        row(wrap(new WSSecurityException(ErrorCode.MESSAGE_EXPIRED)), false,
            DeadLetterReason.TIMESTAMP_EXPIRED),
        row(wrap(new WSSecurityException(ErrorCode.INVALID_SECURITY)), false,
            DeadLetterReason.SECURITY_HEADER_INVALID),
        row(wrap(new WSSecurityException(ErrorCode.INVALID_SECURITY_TOKEN)), false,
            DeadLetterReason.SECURITY_HEADER_INVALID),
        row(wrap(new WSSecurityException(ErrorCode.SECURITY_TOKEN_UNAVAILABLE)), false,
            DeadLetterReason.SECURITY_HEADER_INVALID),
        row(wrap(new WSSecurityException(ErrorCode.UNSUPPORTED_ALGORITHM)), false,
            DeadLetterReason.SECURITY_HEADER_INVALID),
        row(wrap(new WSSecurityException(ErrorCode.FAILURE, "noKeyInAlgo")), false,
            DeadLetterReason.SECURITY_ERROR),
        row(wrap(new WSSecurityException(ErrorCode.FAILURE)), false,
            DeadLetterReason.SECURITY_ERROR),
        row(new SoapFault("No Body element found matching XPath /soapenv:Envelope/soapenv:Body",
                Soap11.getInstance().getSender()),
            false, DeadLetterReason.SIGNATURE_COVERAGE),
        row(wrap(new ValidationException(null, "invalid")), true, DeadLetterReason.XSD_INVALID),
        row(wrap(new TransformerException("xslt")), true, DeadLetterReason.TRANSFORM_FAILED),
        row(wrap(new IllegalStateException("after validation")), true,
            DeadLetterReason.TRANSFORM_FAILED),
        row(new SoapFault("Error reading XMLStreamReader", Soap11.getInstance().getSender()),
            false, DeadLetterReason.SOAP_INVALID));
  }

  @ParameterizedTest
  @MethodSource("rows")
  void classifiesEachRow(Throwable fault, boolean started, DeadLetterReason expected) {
    assertEquals(Optional.of(expected), DeadLetterClassifier.classify(fault, started));
  }

  @Test
  void kafkaExceptionGivesNoRecord() {
    SoapFault fault = wrap(new KafkaException("broker down"));
    assertTrue(DeadLetterClassifier.classify(fault, true).isEmpty());
  }

  @Test
  void cyclicCauseChainTerminates() {
    Exception a = new Exception("a");
    Exception b = new Exception("b", a);
    a.initCause(b);
    assertEquals(
        Optional.of(DeadLetterReason.SOAP_INVALID), DeadLetterClassifier.classify(a, false));
  }

  @Test
  void reasonsHaveCodeAndStage() {
    assertEquals("signature_invalid", DeadLetterReason.SIGNATURE_INVALID.code());
    assertEquals("security", DeadLetterReason.SIGNATURE_INVALID.stage());
    assertEquals(10, DeadLetterReason.values().length);
  }
}
