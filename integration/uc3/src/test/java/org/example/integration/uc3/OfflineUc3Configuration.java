// SPDX-License-Identifier: MPL-2.0
package org.example.integration.uc3;

import org.apache.camel.processor.idempotent.jdbc.JdbcMessageIdRepository;

/** Uc3Configuration without a database: an in-memory delivery store and a repository that does not connect at start. */
public class OfflineUc3Configuration extends Uc3Configuration {

  /** Returns an in-memory delivery store. */
  @Override
  public DeliveryStore deliveryStore() {
    return new FakeDeliveryStore();
  }

  /** Returns a JDBC repository on the data source of Uc3Configuration that skips its table check at start. */
  @Override
  public JdbcMessageIdRepository idempotentRepository() {
    return new JdbcMessageIdRepository(uc3DataSource(), "offline") {
      @Override
      protected void doInit() {}

      @Override
      protected void doStart() {}
    };
  }
}
