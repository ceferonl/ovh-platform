// SPDX-License-Identifier: MPL-2.0
package org.example.integration.uc3;

import java.time.OffsetDateTime;
import java.util.List;
import java.util.concurrent.CopyOnWriteArrayList;

/** A person source that records each watermark it gets and can fail on every call. */
final class FakePersonSource implements PersonSource {

  final List<OffsetDateTime> calls = new CopyOnWriteArrayList<>();
  private final List<Person> persons;
  private volatile RuntimeException failure;

  FakePersonSource(List<Person> persons) {
    this.persons = persons;
  }

  /** Makes every next call throw the exception. */
  void failWith(RuntimeException exception) {
    failure = exception;
  }

  @Override
  public List<Person> changedPersons(OffsetDateTime changedSince) {
    calls.add(changedSince);
    if (failure != null) {
      throw failure;
    }
    return persons;
  }
}
