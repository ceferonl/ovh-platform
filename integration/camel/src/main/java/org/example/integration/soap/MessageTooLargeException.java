// SPDX-License-Identifier: MPL-2.0
package org.example.integration.soap;

/** Signals a request body above the size limit of the endpoint. */
public final class MessageTooLargeException extends RuntimeException {

  private static final long serialVersionUID = 1L;

  /**
   * Creates the exception.
   *
   * @param limitBytes the maximum accepted request size in bytes
   */
  public MessageTooLargeException(long limitBytes) {
    super("Request exceeds " + limitBytes + " bytes");
  }
}
