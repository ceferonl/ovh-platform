// SPDX-License-Identifier: MPL-2.0
package org.example.integration.soap;

import java.util.Collections;
import java.util.IdentityHashMap;
import java.util.Optional;
import java.util.Set;

/** Walks the cause chain of a throwable. */
final class Causes {

  private Causes() {}

  /**
   * Finds the first throwable of a type in a cause chain, starting at the throwable itself.
   *
   * @param start the head of the chain
   * @param type the wanted type
   * @return the first match, or empty when none exists. A cycle ends the walk.
   */
  static <T extends Throwable> Optional<T> find(Throwable start, Class<T> type) {
    Set<Throwable> seen = Collections.newSetFromMap(new IdentityHashMap<>());
    for (Throwable current = start;
        current != null && seen.add(current);
        current = current.getCause()) {
      if (type.isInstance(current)) {
        return Optional.of(type.cast(current));
      }
    }
    return Optional.empty();
  }
}
