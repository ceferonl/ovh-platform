// SPDX-License-Identifier: MPL-2.0
package org.example.integration.soap;

/** Reason and stage of a record on the dead-letter topic. */
public enum DeadLetterReason {
  MESSAGE_TOO_LARGE("message_too_large", "transport"),
  SIGNATURE_INVALID("signature_invalid", "security"),
  CERTIFICATE_UNTRUSTED("certificate_untrusted", "security"),
  TIMESTAMP_EXPIRED("timestamp_expired", "security"),
  SECURITY_HEADER_INVALID("security_header_invalid", "security"),
  SECURITY_ERROR("security_error", "security"),
  SIGNATURE_COVERAGE("signature_coverage", "security"),
  XSD_INVALID("xsd_invalid", "validation"),
  TRANSFORM_FAILED("transform_failed", "transform"),
  SOAP_INVALID("soap_invalid", "transport");

  private final String code;
  private final String stage;

  DeadLetterReason(String code, String stage) {
    this.code = code;
    this.stage = stage;
  }

  /** Returns the value of the {@code dlt_reason} header. */
  public String code() {
    return code;
  }

  /** Returns the value of the {@code dlt_stage} header. */
  public String stage() {
    return stage;
  }
}
