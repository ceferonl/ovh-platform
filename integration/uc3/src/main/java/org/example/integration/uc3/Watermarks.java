// SPDX-License-Identifier: MPL-2.0
package org.example.integration.uc3;

import java.time.OffsetDateTime;

/** Compares the highest modification time of an event with the stored watermark. */
public final class Watermarks {

  private Watermarks() {}

  /**
   * Tells whether the event carries changes after the stored watermark.
   *
   * @param eventMax the highest modification time of the event, or null
   * @param stored the stored watermark, or null
   * @return true when the event is newer than the watermark
   */
  public static boolean isNew(OffsetDateTime eventMax, OffsetDateTime stored) {
    if (eventMax == null) {
      return false;
    }
    return stored == null || eventMax.isAfter(stored);
  }
}
