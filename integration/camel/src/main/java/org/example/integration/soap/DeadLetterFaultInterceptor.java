// SPDX-License-Identifier: MPL-2.0
package org.example.integration.soap;

import java.nio.charset.StandardCharsets;
import java.time.Instant;
import java.util.Collections;
import java.util.IdentityHashMap;
import java.util.Set;
import java.util.regex.Matcher;
import java.util.regex.Pattern;
import org.apache.camel.ProducerTemplate;
import org.apache.cxf.interceptor.Fault;
import org.apache.cxf.message.Exchange;
import org.apache.cxf.message.Message;
import org.apache.cxf.phase.AbstractPhaseInterceptor;
import org.apache.cxf.phase.Phase;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;

/**
 * Sends the raw request of a rejected message to the dead-letter route (spec section 7.4).
 *
 * <p>Runs in the out-fault chain of the endpoint, so every fault passes here once. A failed write
 * logs one line and keeps the fault for the sender.
 */
public final class DeadLetterFaultInterceptor extends AbstractPhaseInterceptor<Message> {

  /** Endpoint of the route that writes the dead-letter topic. */
  public static final String DEAD_LETTER_URI = "direct:soap-dead-letter";

  private static final String SOURCE = "/srdp/integration/soap/contractmutatie";
  private static final String CONTENT_TYPE = "text/xml; charset=utf-8";
  private static final int MAX_DETAIL_LENGTH = 1000;

  private static final Logger LOG = LoggerFactory.getLogger(DeadLetterFaultInterceptor.class);
  private static final String UNKNOWN_BERICHT_ID = "-";
  private static final Pattern BERICHT_ID =
      Pattern.compile(
          "<(?:[A-Za-z_][\\w.-]*:)?BerichtId>\\s*"
              + "([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})\\s*</");

  private final ProducerTemplate producer;

  /**
   * Creates the interceptor.
   *
   * @param producer the template that sends to {@value #DEAD_LETTER_URI}
   */
  public DeadLetterFaultInterceptor(ProducerTemplate producer) {
    super(Phase.SETUP);
    this.producer = producer;
  }

  @Override
  public void handleMessage(Message message) throws Fault {
    Exception fault = message.getContent(Exception.class);
    Exchange exchange = message.getExchange();
    byte[] request = (byte[]) exchange.get(RawRequestCaptureInterceptor.RAW_REQUEST);
    if (fault == null || request == null) {
      return;
    }
    boolean routeStarted = exchange.get(org.apache.camel.Exchange.class) != null;
    DeadLetterClassifier.classify(fault, routeStarted)
        .ifPresent(reason -> send(request, reason, fault));
  }

  private void send(byte[] request, DeadLetterReason reason, Exception fault) {
    org.apache.camel.Exchange result =
        producer.send(
            DEAD_LETTER_URI,
            record -> {
              org.apache.camel.Message out = record.getMessage();
              out.setBody(request);
              out.setHeader("content-type", CONTENT_TYPE);
              out.setHeader("dlt_reason", reason.code());
              out.setHeader("dlt_detail", detail(fault));
              out.setHeader("dlt_stage", reason.stage());
              out.setHeader("dlt_time", Instant.now().toString());
              out.setHeader("dlt_source", SOURCE);
            });
    Exception failure = result.getException();
    if (failure != null) {
      LOG.warn(
          "Dead-letter write failed: reason={} berichtId={} error={}",
          reason.code(),
          berichtId(request),
          failure.getClass().getName());
    }
  }

  /** Returns the message of the deepest cause that has one, at most 1000 characters. */
  private static String detail(Throwable fault) {
    String detail = fault.getClass().getName();
    Set<Throwable> seen = Collections.newSetFromMap(new IdentityHashMap<>());
    for (Throwable current = fault;
        current != null && seen.add(current);
        current = current.getCause()) {
      if (current.getMessage() != null) {
        detail = current.getMessage();
      }
    }
    return detail.length() <= MAX_DETAIL_LENGTH ? detail : detail.substring(0, MAX_DETAIL_LENGTH);
  }

  private static String berichtId(byte[] request) {
    Matcher matcher = BERICHT_ID.matcher(new String(request, StandardCharsets.ISO_8859_1));
    return matcher.find() ? matcher.group(1) : UNKNOWN_BERICHT_ID;
  }
}
