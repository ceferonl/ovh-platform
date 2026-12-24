// SPDX-License-Identifier: MPL-2.0
package org.example.integration.uc3;

import io.micrometer.core.instrument.Counter;
import io.micrometer.core.instrument.Tags;
import io.micrometer.core.instrument.Timer;
import org.apache.camel.CamelContext;
import org.apache.camel.StartupListener;
import org.apache.camel.component.micrometer.MicrometerComponent;

/**
 * Registers the UC3 meters at 0 when the context has started, so Prometheus sees each series before the first event.
 * The tags equal the tags of the micrometer producer, so the producer reuses these meters.
 */
public class Uc3Meters implements StartupListener {

  static final String DELIVERIES = "uc3.deliveries";
  static final String DEAD_LETTERS = "uc3.dead.letters";
  static final String DELIVERY_DURATION = "uc3.delivery.duration";
  static final String OUTCOME = "outcome";
  static final String CONTEXT_TAG = "camelContext";

  @Override
  public void onCamelContextStarted(CamelContext context, boolean alreadyStarted) {
    // The interface requires this method; the meters register in onCamelContextFullyStarted.
  }

  @Override
  public void onCamelContextFullyStarted(CamelContext context, boolean alreadyStarted) {
    var registry = context.getComponent("micrometer", MicrometerComponent.class).getMetricsRegistry();
    var contextTags = Tags.of(CONTEXT_TAG, context.getName());
    for (var outcome : new String[] {"succeeded", "failed"}) {
      Counter.builder(DELIVERIES).tags(contextTags.and(OUTCOME, outcome)).register(registry);
    }
    Counter.builder(DEAD_LETTERS).tags(contextTags).register(registry);
    Timer.builder(DELIVERY_DURATION).tags(contextTags).register(registry);
  }
}
