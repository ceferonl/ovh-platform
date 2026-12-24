// SPDX-License-Identifier: MPL-2.0
package org.example.integration.uc3;

import java.util.function.IntConsumer;
import org.apache.camel.Exchange;
import org.apache.camel.Processor;

/** Halts the JVM with exit code 137 when enabled, to test a crash after the SFTP write. */
public class HaltAfterWrite implements Processor {

  private static final int KILLED = 137;

  private final boolean enabled;
  private final IntConsumer halter;

  public HaltAfterWrite(boolean enabled, IntConsumer halter) {
    this.enabled = enabled;
    this.halter = halter;
  }

  /**
   * Reads the setting and halts the real JVM when it is true.
   *
   * @param value the text true or false
   * @return the processor
   * @throws Uc3ConfigurationException when the value is neither true nor false
   */
  public static HaltAfterWrite fromEnvironment(String value) {
    return fromEnvironment(value, Runtime.getRuntime()::halt);
  }

  static HaltAfterWrite fromEnvironment(String value, IntConsumer halter) {
    if ("true".equals(value)) {
      return new HaltAfterWrite(true, halter);
    }
    if ("false".equals(value)) {
      return new HaltAfterWrite(false, halter);
    }
    throw new Uc3ConfigurationException("the halt setting must be true or false");
  }

  @Override
  public void process(Exchange exchange) {
    if (enabled) {
      halter.accept(KILLED);
    }
  }
}
