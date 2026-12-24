// SPDX-License-Identifier: MPL-2.0
package org.example.integration.uc3;

import java.time.OffsetDateTime;
import java.util.Map;
import java.util.Optional;
import java.util.concurrent.ConcurrentHashMap;

/** A delivery store in memory, with the semantics of JdbcDeliveryStore. */
final class FakeDeliveryStore implements DeliveryStore {

  static final OffsetDateTime DELIVERED_AT = OffsetDateTime.parse("2026-12-22T08:10:01.987654Z");

  final Map<String, DeliveryRow> rows = new ConcurrentHashMap<>();
  volatile OffsetDateTime watermark;

  @Override
  public void createTables() {}

  @Override
  public Optional<DeliveryRow> find(String ceId) {
    return Optional.ofNullable(rows.get(ceId));
  }

  @Override
  public OffsetDateTime watermark() {
    return watermark;
  }

  @Override
  public DeliveryRow record(GoldEvent event, OffsetDateTime changedSince, int rowCount) {
    rows.putIfAbsent(event.sourceCeId(), new DeliveryRow(event.sourceCeId(), event.fileName(), rowCount,
        changedSince, event.maxModifiedAt(), DELIVERED_AT, false));
    if (watermark == null || event.maxModifiedAt().isAfter(watermark)) {
      watermark = event.maxModifiedAt();
    }
    return rows.get(event.sourceCeId());
  }

  @Override
  public void markReported(String ceId) {
    rows.computeIfPresent(ceId, (key, row) -> new DeliveryRow(row.ceId(), row.fileName(), row.rowCount(),
        row.changedSince(), row.maxModifiedAt(), row.deliveredAt(), true));
  }
}
