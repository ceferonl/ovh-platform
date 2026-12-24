// SPDX-License-Identifier: MPL-2.0
package org.example.integration.uc3;

import java.util.function.IntConsumer;
import org.apache.camel.Exchange;
import org.apache.camel.Processor;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;

/** Logs the event that stops a replay and ends the JVM with exit code 1. */
public class ReplayAbort implements Processor {

  private static final Logger LOG = LoggerFactory.getLogger(ReplayAbort.class);

  private final IntConsumer exiter;

  public ReplayAbort(IntConsumer exiter) {
    this.exiter = exiter;
  }

  /** Creates a processor that ends the JVM with System.exit. */
  public static ReplayAbort forJvm() {
    return new ReplayAbort(System::exit);
  }

  @Override
  public void process(Exchange exchange) {
    LOG.error("replay stops at event {}", exchange.getMessage().getHeader("ce_id", String.class));
    var thread = new Thread(() -> exiter.accept(1), "uc3-replay-exit");
    thread.setDaemon(true);
    thread.start();
  }
}
