// SPDX-License-Identifier: MPL-2.0
package org.example.integration.uc3;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;

import com.fasterxml.jackson.databind.ObjectMapper;
import java.io.IOException;
import java.util.Map;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.TimeUnit;
import org.apache.camel.spi.Registry;
import org.junit.jupiter.api.Test;

class ReplayRouteTest extends RouteTestSupport {

  private static final ObjectMapper MAPPER = new ObjectMapper();
  private static final long EXIT_WAIT_SECONDS = 5;

  private final CompletableFuture<Integer> exitCode = new CompletableFuture<>();

  @Override
  String routeFiles() {
    return "classpath:routes/common.camel.yaml,classpath:routes/deliver.camel.yaml,"
        + "classpath:routes/replay.camel.yaml";
  }

  @Override
  Map.Entry<String, String> input() {
    return Map.entry("uc3.replay.uri", "direct:dlt-in");
  }

  @Override
  protected void bindToRegistry(Registry registry) {
    super.bindToRegistry(registry);
    registry.bind("replayAbort", new ReplayAbort(exitCode::complete));
  }

  /** A dead letter is delivered again, with replay true in the delivery event. */
  @Test
  void replayDeliversWithReplayFlag() throws Exception {
    sendGold();

    assertEquals(1, sftp().getReceivedCounter(), "sftp");
    assertEquals(1, delivered().getReceivedCounter(), "delivered");
    var value = MAPPER.readTree(delivered().getReceivedExchanges().getFirst().getMessage().getBody(String.class));
    assertTrue(value.get("replay").asBoolean(), value.toString());
    assertEquals(1, commits.get(), "commits");
  }

  /** A replay has no running timer, yet the delivery still goes out and counts. */
  @Test
  void replayWithoutTimerStillDelivers() {
    sendGold();

    assertEquals(1, sftp().getReceivedCounter(), "sftp");
    assertEquals(1.0, count("uc3.deliveries", "succeeded"));
  }

  /** The row is reported already: the replay only commits. */
  @Test
  void replayOfReportedEventOnlyCommits() {
    storeRow(true);

    sendGold();

    assertTrue(persons.calls.isEmpty(), "person calls");
    assertEquals(0, sftp().getReceivedCounter(), "sftp");
    assertEquals(0, delivered().getReceivedCounter(), "delivered");
    assertEquals(1, commits.get(), "commits");
  }

  /** SFTP always fails: five attempts, no commit, no dead letter, and the JVM exits with 1. */
  @Test
  void failedReplayAbortsWithoutCommit() throws Exception {
    sftp().whenAnyExchangeReceived(exchange -> {
      throw new IOException("receiver down");
    });

    sendGold();

    assertEquals(5, sftp().getReceivedCounter(), "sftp attempts");
    assertEquals(0, commits.get(), "commits");
    assertEquals(0, deadLetters().getReceivedCounter(), "dead letters");
    assertEquals(1, exitCode.get(EXIT_WAIT_SECONDS, TimeUnit.SECONDS));
    assertFalse(repository.contains(CE_ID), "a failed replay must stay replayable");
  }

  /** A configuration error stops the replay at once: one person call, no commit, exit 1. */
  @Test
  void forbiddenReplayAbortsWithoutRetry() throws Exception {
    persons.failWith(new Uc3ConfigurationException("OEAPI request failed with HTTP 403"));

    sendGold();

    assertEquals(1, persons.calls.size(), "person calls");
    assertEquals(0, commits.get(), "commits");
    assertEquals(0, deadLetters().getReceivedCounter(), "dead letters");
    assertEquals(1, exitCode.get(EXIT_WAIT_SECONDS, TimeUnit.SECONDS));
    assertFalse(repository.contains(CE_ID), "a failed replay must stay replayable");
  }
}
