// SPDX-License-Identifier: MPL-2.0
package nl.hhs.integration.uc3;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.io.IOException;
import java.net.URLDecoder;
import java.net.http.HttpClient;
import java.nio.charset.StandardCharsets;
import java.time.Clock;
import java.time.Duration;
import java.time.Instant;
import java.time.ZoneOffset;
import java.util.Base64;
import org.junit.jupiter.api.Test;

class ZitadelTokenSourceTest {

  private static final Instant START = Instant.parse("2026-12-22T08:00:00Z");
  private static final String TOKEN_BODY = "{\"access_token\":\"tok-1\",\"token_type\":\"Bearer\",\"expires_in\":300}";

  /** A clock the test moves forward. */
  private static final class MovableClock extends Clock {
    private Instant now = START;

    void advance(Duration by) {
      now = now.plus(by);
    }

    @Override
    public ZoneOffset getZone() {
      return ZoneOffset.UTC;
    }

    @Override
    public Clock withZone(java.time.ZoneId zone) {
      return this;
    }

    @Override
    public Instant instant() {
      return now;
    }
  }

  private static ZitadelTokenSource source(StubServer server, MovableClock clock, String id, String secret) {
    return new ZitadelTokenSource(HttpClient.newHttpClient(), server.uri("/oauth/v2/token"),
        new ZitadelTokenSource.ClientCredentials(id, secret, "proj-9"), clock);
  }

  @Test
  void cachesTokenUntilSixtySecondsBeforeExpiry() throws Exception {
    var clock = new MovableClock();
    try (var server = new StubServer(r -> new StubServer.Response(200, TOKEN_BODY))) {
      var tokens = source(server, clock, "id", "secret");
      assertEquals("tok-1", tokens.token());
      clock.advance(Duration.ofSeconds(239));
      assertEquals("tok-1", tokens.token());
      assertEquals(1, server.requests().size());
    }
  }

  @Test
  void refreshesSixtySecondsBeforeExpiry() throws Exception {
    var clock = new MovableClock();
    try (var server = new StubServer(r -> new StubServer.Response(200, TOKEN_BODY))) {
      var tokens = source(server, clock, "id", "secret");
      tokens.token();
      clock.advance(Duration.ofSeconds(241));
      tokens.token();
      assertEquals(2, server.requests().size());
    }
  }

  @Test
  void tokenRequestUsesBasicAuthAndScope() throws Exception {
    try (var server = new StubServer(r -> new StubServer.Response(200, TOKEN_BODY))) {
      source(server, new MovableClock(), "id", "secret").token();
      var request = server.requests().get(0);
      assertEquals("POST", request.method());
      assertEquals("/oauth/v2/token", request.rawPath());
      var expected = "Basic " + Base64.getEncoder().encodeToString("id:secret".getBytes(StandardCharsets.UTF_8));
      assertEquals(expected, request.authorization());
      var form = URLDecoder.decode(request.body(), StandardCharsets.UTF_8);
      assertTrue(form.contains("grant_type=client_credentials"), form);
      assertTrue(form.contains("scope=openid urn:zitadel:iam:org:project:id:proj-9:aud "
          + "urn:zitadel:iam:org:projects:roles"), form);
    }
  }

  @Test
  void emptyClientIdIsRetryable() throws Exception {
    try (var server = new StubServer(r -> new StubServer.Response(200, TOKEN_BODY))) {
      var error = assertThrows(IOException.class, () -> source(server, new MovableClock(), "", "secret").token());
      assertEquals("HHS_UC3_CLIENT_ID or HHS_UC3_CLIENT_SECRET is empty", error.getMessage());
      assertTrue(server.requests().isEmpty());
    }
  }

  @Test
  void emptyClientSecretIsRetryable() throws Exception {
    try (var server = new StubServer(r -> new StubServer.Response(200, TOKEN_BODY))) {
      assertThrows(IOException.class, () -> source(server, new MovableClock(), "id", "").token());
      assertTrue(server.requests().isEmpty());
    }
  }

  @Test
  void rejectedCredentialsAreConfigurationError() throws Exception {
    for (var status : new int[] {400, 401}) {
      try (var server = new StubServer(r -> new StubServer.Response(status, "secret-body"))) {
        var error = assertThrows(Uc3ConfigurationException.class,
            () -> source(server, new MovableClock(), "id", "secret").token());
        assertEquals("token request failed with HTTP " + status, error.getMessage());
      }
    }
  }

  @Test
  void invalidJsonMessageHasNoBody() throws Exception {
    try (var server = new StubServer(r -> new StubServer.Response(200, "secret-body"))) {
      var error = assertThrows(IOException.class, () -> source(server, new MovableClock(), "id", "secret").token());
      assertEquals("token response is not valid JSON", error.getMessage());
      assertFalse(error.getMessage().contains("secret"));
    }
  }

  @Test
  void otherFailureIsRetryable() throws Exception {
    try (var server = new StubServer(r -> new StubServer.Response(503, "secret-body"))) {
      var error = assertThrows(IOException.class, () -> source(server, new MovableClock(), "id", "secret").token());
      assertEquals("token request failed with HTTP 503", error.getMessage());
    }
  }
}
