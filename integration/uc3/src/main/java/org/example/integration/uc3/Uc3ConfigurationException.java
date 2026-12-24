// SPDX-License-Identifier: MPL-2.0
package org.example.integration.uc3;

/** A configuration or credential error that a retry cannot fix. */
public class Uc3ConfigurationException extends RuntimeException {

  public Uc3ConfigurationException(String message) {
    super(message);
  }
}
