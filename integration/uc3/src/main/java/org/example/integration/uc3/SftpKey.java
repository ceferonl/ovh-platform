// SPDX-License-Identifier: MPL-2.0
package org.example.integration.uc3;

import java.util.Base64;

/** Decodes the SFTP private key from its base64 text. */
public final class SftpKey {

  private SftpKey() {}

  /**
   * Decodes the key.
   *
   * @param base64 the key as base64 text
   * @return the key bytes
   * @throws Uc3ConfigurationException when the text is empty or not base64
   */
  public static byte[] decode(String base64) {
    if (base64 == null || base64.isBlank()) {
      throw new Uc3ConfigurationException("the SFTP private key is empty");
    }
    try {
      return Base64.getDecoder().decode(base64.strip());
    } catch (IllegalArgumentException e) {
      throw new Uc3ConfigurationException("the SFTP private key is not valid base64");
    }
  }
}
