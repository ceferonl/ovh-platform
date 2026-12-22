// SPDX-License-Identifier: MPL-2.0
package nl.hhs.integration.soap;

import java.util.Collections;
import java.util.IdentityHashMap;
import java.util.Optional;
import java.util.Set;
import javax.xml.transform.TransformerException;
import org.apache.camel.ValidationException;
import org.apache.cxf.binding.soap.SoapFault;
import org.apache.kafka.common.KafkaException;
import org.apache.wss4j.common.ext.WSSecurityException;
import org.apache.wss4j.common.ext.WSSecurityException.ErrorCode;

/** Maps the cause chain of a fault to a dead-letter reason. */
public final class DeadLetterClassifier {

  private static final String CERTPATH_MSG_ID = "certpath";
  private static final String COVERAGE_PREFIX = "No ";
  private static final String COVERAGE_MARKER = "element found matching XPath";

  private DeadLetterClassifier() {}

  /**
   * Picks the first reason that fits the fault.
   *
   * @param fault the fault raised for the request
   * @param routeStarted whether the route ran, so the XSD check passed
   * @return the reason, or empty when the cause chain holds a {@link KafkaException}
   */
  public static Optional<DeadLetterReason> classify(Throwable fault, boolean routeStarted) {
    if (find(fault, KafkaException.class) != null) {
      return Optional.empty();
    }
    if (find(fault, MessageTooLargeException.class) != null) {
      return Optional.of(DeadLetterReason.MESSAGE_TOO_LARGE);
    }
    WSSecurityException security = find(fault, WSSecurityException.class);
    if (security != null) {
      return Optional.of(securityReason(security));
    }
    if (isCoverageFault(fault)) {
      return Optional.of(DeadLetterReason.SIGNATURE_COVERAGE);
    }
    if (find(fault, ValidationException.class) != null) {
      return Optional.of(DeadLetterReason.XSD_INVALID);
    }
    if (routeStarted || find(fault, TransformerException.class) != null) {
      return Optional.of(DeadLetterReason.TRANSFORM_FAILED);
    }
    return Optional.of(DeadLetterReason.SOAP_INVALID);
  }

  private static DeadLetterReason securityReason(WSSecurityException exception) {
    ErrorCode code = exception.getErrorCode();
    if (code == ErrorCode.FAILED_CHECK) {
      return DeadLetterReason.SIGNATURE_INVALID;
    }
    if (code == ErrorCode.FAILED_AUTHENTICATION
        || (code == ErrorCode.FAILURE && CERTPATH_MSG_ID.equals(exception.getMsgID()))) {
      return DeadLetterReason.CERTIFICATE_UNTRUSTED;
    }
    if (code == ErrorCode.MESSAGE_EXPIRED) {
      return DeadLetterReason.TIMESTAMP_EXPIRED;
    }
    if (code == ErrorCode.INVALID_SECURITY
        || code == ErrorCode.INVALID_SECURITY_TOKEN
        || code == ErrorCode.SECURITY_TOKEN_UNAVAILABLE
        || code == ErrorCode.UNSUPPORTED_ALGORITHM) {
      return DeadLetterReason.SECURITY_HEADER_INVALID;
    }
    return DeadLetterReason.SECURITY_ERROR;
  }

  private static boolean isCoverageFault(Throwable fault) {
    SoapFault soapFault = find(fault, SoapFault.class);
    if (soapFault == null) {
      return false;
    }
    String message = soapFault.getMessage();
    return message != null
        && message.startsWith(COVERAGE_PREFIX)
        && message.contains(COVERAGE_MARKER);
  }

  private static <T extends Throwable> T find(Throwable start, Class<T> type) {
    Set<Throwable> seen = Collections.newSetFromMap(new IdentityHashMap<>());
    for (Throwable current = start; current != null && seen.add(current);
        current = current.getCause()) {
      if (type.isInstance(current)) {
        return type.cast(current);
      }
    }
    return null;
  }
}
