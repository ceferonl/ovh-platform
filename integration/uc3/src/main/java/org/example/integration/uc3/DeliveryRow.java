// SPDX-License-Identifier: MPL-2.0
package org.example.integration.uc3;

import java.time.OffsetDateTime;

/** One row of the table uc3_delivery. */
public record DeliveryRow(
    String ceId,
    String fileName,
    int rowCount,
    OffsetDateTime changedSince,
    OffsetDateTime maxModifiedAt,
    OffsetDateTime deliveredAt,
    boolean reported) {}
