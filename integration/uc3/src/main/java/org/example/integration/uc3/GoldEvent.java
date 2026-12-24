// SPDX-License-Identifier: MPL-2.0
package org.example.integration.uc3;

import java.time.OffsetDateTime;

/** The part of a gold event that the delivery uses. */
public record GoldEvent(String sourceCeId, String runId, OffsetDateTime maxModifiedAt) {

  /** Returns the name of the CSV file for this event. */
  public String fileName() {
    return "hr-medewerkers-" + runId + ".csv";
  }
}
