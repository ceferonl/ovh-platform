// SPDX-License-Identifier: MPL-2.0
package org.example.integration.uc3;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertInstanceOf;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.io.IOException;
import java.math.BigDecimal;
import java.net.URLDecoder;
import java.net.http.HttpClient;
import java.nio.charset.StandardCharsets;
import java.time.OffsetDateTime;
import java.util.stream.Collectors;
import java.util.stream.IntStream;
import org.junit.jupiter.api.Test;

class OeapiClientTest {

  private static final String EMPTY_LAST_PAGE =
      "{\"pageSize\":250,\"pageNumber\":2,\"hasPreviousPage\":true,\"hasNextPage\":false,\"items\":[]}";

  private static OeapiClient client(StubServer server) {
    return new OeapiClient(HttpClient.newHttpClient(), server.uri("/v2/oeapi"), () -> "tok-1");
  }

  private static String item(int n) {
    return "{\"personId\":\"p" + n + "\",\"primaryCode\":{\"code\":\"" + n + "\"},\"givenName\":\"G\","
        + "\"surname\":\"S\",\"displayName\":\"G S\",\"ext\":{\"x-ceda-hr\":{\"fte\":0.8}}}";
  }

  @Test
  void followsPagesUntilNoNextPage() throws Exception {
    var items = IntStream.range(0, 250).mapToObj(OeapiClientTest::item).collect(Collectors.joining(","));
    var pageOne = "{\"pageSize\":250,\"pageNumber\":1,\"hasPreviousPage\":false,\"hasNextPage\":true,\"items\":["
        + items + "]}";
    try (var server = new StubServer(r -> new StubServer.Response(200,
        r.rawQuery().contains("pageNumber=1") ? pageOne : EMPTY_LAST_PAGE))) {
      var persons = client(server).changedPersons(null);
      assertEquals(250, persons.size());
      assertEquals(2, server.requests().size());
      assertTrue(server.requests().get(1).rawQuery().contains("pageNumber=2"));
    }
  }

  @Test
  void sendsChangedSinceOnlyWithWatermark() throws Exception {
    try (var server = new StubServer(r -> new StubServer.Response(200, EMPTY_LAST_PAGE))) {
      var oeapi = client(server);
      oeapi.changedPersons(null);
      oeapi.changedPersons(OffsetDateTime.parse("2026-12-22T09:00:12+01:00"));
      var first = server.requests().get(0);
      var second = server.requests().get(1);
      assertEquals("/v2/oeapi/persons", first.rawPath());
      assertEquals("affiliations=employee&pageSize=250&pageNumber=1", first.rawQuery());
      assertEquals("affiliations=employee&pageSize=250&pageNumber=1&changed_since=2026-12-22T08%3A00%3A12.000000Z",
          second.rawQuery());
      assertTrue(URLDecoder.decode(second.rawQuery(), StandardCharsets.UTF_8)
          .contains("changed_since=2026-12-22T08:00:12.000000Z"));
    }
  }

  @Test
  void sendsBearerToken() throws Exception {
    try (var server = new StubServer(r -> new StubServer.Response(200, EMPTY_LAST_PAGE))) {
      client(server).changedPersons(null);
      assertEquals("Bearer tok-1", server.requests().get(0).authorization());
    }
  }

  @Test
  void readsPersonFields() throws Exception {
    var body = "{\"hasNextPage\":false,\"items\":[{\"personId\":\"p1\",\"primaryCode\":{\"code\":\"100042\"},"
        + "\"givenName\":\"Jan\",\"surnamePrefix\":\"van\",\"surname\":\"Vries\",\"displayName\":\"Jan van Vries\","
        + "\"ext\":{\"x-ceda-hr\":{\"fte\":1.0}},\"unknown\":42}]}";
    try (var server = new StubServer(r -> new StubServer.Response(200, body))) {
      var person = client(server).changedPersons(null).get(0);
      assertEquals(new Person("p1", "100042", "Jan", "van", "Vries", "Jan van Vries", new BigDecimal("1.0")), person);
    }
  }

  @Test
  void missingOptionalFieldsAreNull() throws Exception {
    var body = "{\"hasNextPage\":false,\"items\":[{\"personId\":\"p1\",\"primaryCode\":{\"code\":\"1\"}}]}";
    try (var server = new StubServer(r -> new StubServer.Response(200, body))) {
      var person = client(server).changedPersons(null).get(0);
      assertNull(person.surnamePrefix());
      assertNull(person.fte());
    }
  }

  @Test
  void forbiddenIsConfigurationError() throws Exception {
    for (var status : new int[] {400, 401, 403}) {
      try (var server = new StubServer(r -> new StubServer.Response(status, "secret-body"))) {
        var error = assertThrows(Uc3ConfigurationException.class, () -> client(server).changedPersons(null));
        assertEquals("OEAPI request failed with HTTP " + status, error.getMessage());
      }
    }
  }

  @Test
  void unavailableIsRetryable() throws Exception {
    for (var status : new int[] {503, 429}) {
      try (var server = new StubServer(r -> new StubServer.Response(status, "secret-body"))) {
        var error = assertThrows(IOException.class, () -> client(server).changedPersons(null));
        assertEquals("OEAPI request failed with HTTP " + status, error.getMessage());
      }
    }
  }

  @Test
  void invalidJsonMessageHasNoBody() throws Exception {
    try (var server = new StubServer(r -> new StubServer.Response(200, "secret-body"))) {
      var error = assertThrows(IOException.class, () -> client(server).changedPersons(null));
      assertEquals("OEAPI response is not valid JSON", error.getMessage());
      assertFalse(error.getMessage().contains("secret"));
    }
  }

  @Test
  void responseWithoutPersonsPageIsRejected() throws Exception {
    for (var body : new String[] {"", "{}", "{\"items\":{},\"hasNextPage\":false}", "{\"items\":[]}"}) {
      try (var server = new StubServer(r -> new StubServer.Response(200, body))) {
        var error = assertThrows(IOException.class, () -> client(server).changedPersons(null));
        assertEquals("OEAPI response has no persons page", error.getMessage(), body);
      }
    }
  }

  @Test
  void connectionFailureMessageHasNoUrl() throws Exception {
    var server = new StubServer(r -> new StubServer.Response(200, EMPTY_LAST_PAGE));
    var base = server.uri("/v2/oeapi");
    server.close();
    var error = assertThrows(IOException.class,
        () -> new OeapiClient(HttpClient.newHttpClient(), base, () -> "tok-1").changedPersons(null));
    assertFalse(error.getMessage().contains("127.0.0.1"), error.getMessage());
    assertInstanceOf(IOException.class, error);
  }
}
