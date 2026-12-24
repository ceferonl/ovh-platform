// SPDX-License-Identifier: MPL-2.0
package org.example.integration.uc3;

import java.io.IOException;
import java.time.OffsetDateTime;
import java.util.List;

/** Supplies the employees that changed since a watermark. */
public interface PersonSource {

  /**
   * Returns every employee that changed at or after the watermark.
   *
   * @param changedSince the watermark, or null for all employees
   * @return the employees
   * @throws IOException when the source is unavailable and a retry can help
   */
  List<Person> changedPersons(OffsetDateTime changedSince) throws IOException;
}
