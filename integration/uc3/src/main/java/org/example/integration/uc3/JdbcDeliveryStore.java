// SPDX-License-Identifier: MPL-2.0
package org.example.integration.uc3;

import java.sql.Connection;
import java.sql.ResultSet;
import java.sql.SQLException;
import java.time.Clock;
import java.time.OffsetDateTime;
import java.time.ZoneOffset;
import java.util.Optional;
import javax.sql.DataSource;

/** Stores the deliveries and the watermark in the Postgres database uc3. */
public class JdbcDeliveryStore implements DeliveryStore {

  private static final String SUBJECT = "gold/hr_employee";
  private static final String CREATE_WATERMARK = """
      CREATE TABLE IF NOT EXISTS uc3_watermark (
        subject text PRIMARY KEY,
        max_modified_at timestamptz NOT NULL)""";
  private static final String CREATE_DELIVERY = """
      CREATE TABLE IF NOT EXISTS uc3_delivery (
        ce_id text PRIMARY KEY,
        file_name text NOT NULL,
        row_count integer NOT NULL,
        changed_since timestamptz,
        max_modified_at timestamptz NOT NULL,
        delivered_at timestamptz NOT NULL,
        reported boolean NOT NULL DEFAULT false)""";
  private static final String SELECT_DELIVERY = """
      SELECT ce_id, file_name, row_count, changed_since, max_modified_at, delivered_at, reported
      FROM uc3_delivery WHERE ce_id = ?""";
  private static final String SELECT_WATERMARK =
      "SELECT max_modified_at FROM uc3_watermark WHERE subject = ?";
  private static final String INSERT_DELIVERY = """
      INSERT INTO uc3_delivery (ce_id, file_name, row_count, changed_since, max_modified_at, delivered_at)
      VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT (ce_id) DO NOTHING""";
  private static final String UPSERT_WATERMARK = """
      INSERT INTO uc3_watermark (subject, max_modified_at) VALUES (?, ?)
      ON CONFLICT (subject) DO UPDATE
      SET max_modified_at = greatest(uc3_watermark.max_modified_at, excluded.max_modified_at)""";
  private static final String MARK_REPORTED = "UPDATE uc3_delivery SET reported = true WHERE ce_id = ?";

  private final DataSource dataSource;
  private final Clock clock;

  public JdbcDeliveryStore(DataSource dataSource, Clock clock) {
    this.dataSource = dataSource;
    this.clock = clock;
  }

  @Override
  public void createTables() {
    try (var connection = dataSource.getConnection(); var statement = connection.createStatement()) {
      statement.execute(CREATE_WATERMARK);
      statement.execute(CREATE_DELIVERY);
    } catch (SQLException e) {
      throw new IllegalStateException("cannot create the UC3 tables: SQLState " + e.getSQLState());
    }
  }

  @Override
  public Optional<DeliveryRow> find(String ceId) {
    try (var connection = dataSource.getConnection()) {
      return find(connection, ceId);
    } catch (SQLException e) {
      throw new IllegalStateException("cannot read uc3_delivery: SQLState " + e.getSQLState());
    }
  }

  @Override
  public OffsetDateTime watermark() {
    try (var connection = dataSource.getConnection();
        var statement = connection.prepareStatement(SELECT_WATERMARK)) {
      statement.setString(1, SUBJECT);
      try (var result = statement.executeQuery()) {
        return result.next() ? result.getObject(1, OffsetDateTime.class) : null;
      }
    } catch (SQLException e) {
      throw new IllegalStateException("cannot read uc3_watermark: SQLState " + e.getSQLState());
    }
  }

  @Override
  public DeliveryRow record(GoldEvent event, OffsetDateTime changedSince, int rowCount) {
    try (var connection = dataSource.getConnection()) {
      connection.setAutoCommit(false);
      try {
        try (var insert = connection.prepareStatement(INSERT_DELIVERY)) {
          insert.setString(1, event.sourceCeId());
          insert.setString(2, event.fileName());
          insert.setInt(3, rowCount);
          insert.setObject(4, changedSince);
          insert.setObject(5, event.maxModifiedAt());
          insert.setObject(6, OffsetDateTime.now(clock).withOffsetSameInstant(ZoneOffset.UTC));
          insert.executeUpdate();
        }
        try (var upsert = connection.prepareStatement(UPSERT_WATERMARK)) {
          upsert.setString(1, SUBJECT);
          upsert.setObject(2, event.maxModifiedAt());
          upsert.executeUpdate();
        }
        var row = find(connection, event.sourceCeId())
            .orElseThrow(() -> new IllegalStateException("uc3_delivery has no row after the insert"));
        connection.commit();
        return row;
      } catch (SQLException | RuntimeException e) {
        connection.rollback();
        throw e;
      }
    } catch (SQLException e) {
      throw new IllegalStateException("cannot record the delivery: SQLState " + e.getSQLState());
    }
  }

  @Override
  public void markReported(String ceId) {
    try (var connection = dataSource.getConnection();
        var statement = connection.prepareStatement(MARK_REPORTED)) {
      statement.setString(1, ceId);
      statement.executeUpdate();
    } catch (SQLException e) {
      throw new IllegalStateException("cannot update uc3_delivery: SQLState " + e.getSQLState());
    }
  }

  private static Optional<DeliveryRow> find(Connection connection, String ceId) throws SQLException {
    try (var statement = connection.prepareStatement(SELECT_DELIVERY)) {
      statement.setString(1, ceId);
      try (var result = statement.executeQuery()) {
        return result.next() ? Optional.of(row(result)) : Optional.empty();
      }
    }
  }

  private static DeliveryRow row(ResultSet result) throws SQLException {
    return new DeliveryRow(
        result.getString("ce_id"),
        result.getString("file_name"),
        result.getInt("row_count"),
        result.getObject("changed_since", OffsetDateTime.class),
        result.getObject("max_modified_at", OffsetDateTime.class),
        result.getObject("delivered_at", OffsetDateTime.class),
        result.getBoolean("reported"));
  }
}
