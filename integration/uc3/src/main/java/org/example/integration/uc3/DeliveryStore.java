// SPDX-License-Identifier: MPL-2.0
package org.example.integration.uc3;

import java.time.OffsetDateTime;
import java.util.Optional;

/** Stores the deliveries and the watermark of gold/hr_employee. */
public interface DeliveryStore {

  /** Creates the tables uc3_watermark and uc3_delivery when they do not exist. */
  void createTables();

  /**
   * Finds the delivery of a gold event.
   *
   * @param ceId the ce_id of the gold event
   * @return the delivery row, or empty when the event has no delivery
   */
  Optional<DeliveryRow> find(String ceId);

  /**
   * Returns the watermark of gold/hr_employee.
   *
   * @return the highest delivered modification time, or null without a delivery
   */
  OffsetDateTime watermark();

  /**
   * Records a written delivery and raises the watermark, in one transaction.
   *
   * @param event the gold event
   * @param changedSince the watermark that the delivery used, or null
   * @param rowCount the number of CSV rows
   * @return the delivery row as it is in the table
   */
  DeliveryRow record(GoldEvent event, OffsetDateTime changedSince, int rowCount);

  /**
   * Marks the delivery as reported on the topic srdp.uc3.delivered.
   *
   * @param ceId the ce_id of the gold event
   */
  void markReported(String ceId);
}
