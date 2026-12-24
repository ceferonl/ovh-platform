// SPDX-License-Identifier: MPL-2.0
package org.example.integration.uc3;

import java.io.IOException;

/** Supplies a bearer token for the OEAPI. */
public interface TokenSource {

  /**
   * Returns a valid access token.
   *
   * @return the token
   * @throws IOException when the token cannot be fetched and a retry can help
   */
  String token() throws IOException;
}
