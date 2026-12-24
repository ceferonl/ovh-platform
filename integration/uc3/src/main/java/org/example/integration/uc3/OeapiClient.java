// SPDX-License-Identifier: MPL-2.0
package org.example.integration.uc3;

import com.fasterxml.jackson.core.JsonProcessingException;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import java.io.IOException;
import java.net.URI;
import java.net.URLEncoder;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.nio.charset.StandardCharsets;
import java.time.Duration;
import java.time.OffsetDateTime;
import java.util.ArrayList;
import java.util.List;

/** Reads employees from the OEAPI persons endpoint, page by page. */
public class OeapiClient implements PersonSource {

  private static final Duration TIMEOUT = Duration.ofSeconds(10);
  private static final int PAGE_SIZE = 250;
  private static final ObjectMapper MAPPER = new ObjectMapper();

  private final HttpClient http;
  private final URI baseUrl;
  private final TokenSource tokens;

  public OeapiClient(HttpClient http, URI baseUrl, TokenSource tokens) {
    this.http = http;
    this.baseUrl = baseUrl;
    this.tokens = tokens;
  }

  @Override
  public List<Person> changedPersons(OffsetDateTime changedSince) throws IOException {
    var persons = new ArrayList<Person>();
    var hasNext = true;
    for (var page = 1; hasNext; page++) {
      var body = fetchPage(page, changedSince);
      body.path("items").forEach(item -> persons.add(Person.fromJson(item)));
      hasNext = body.path("hasNextPage").asBoolean();
    }
    return persons;
  }

  private JsonNode fetchPage(int page, OffsetDateTime changedSince) throws IOException {
    var url = baseUrl + "/persons?affiliations=employee&pageSize=" + PAGE_SIZE + "&pageNumber=" + page;
    if (changedSince != null) {
      url += "&changed_since="
          + URLEncoder.encode(DeliveryEvent.formatMicros(changedSince), StandardCharsets.UTF_8);
    }
    var request = HttpRequest.newBuilder(URI.create(url))
        .timeout(TIMEOUT)
        .header("Authorization", "Bearer " + tokens.token())
        .header("Accept", "application/json")
        .GET()
        .build();
    var response = send(request);
    var status = response.statusCode();
    if (status == 400 || status == 401 || status == 403) {
      throw new Uc3ConfigurationException("OEAPI request failed with HTTP " + status);
    }
    if (status != 200) {
      throw new IOException("OEAPI request failed with HTTP " + status);
    }
    JsonNode body;
    try {
      body = MAPPER.readTree(response.body());
    } catch (JsonProcessingException e) {
      throw new IOException("OEAPI response is not valid JSON");
    }
    if (!body.path("items").isArray() || !body.path("hasNextPage").isBoolean()) {
      throw new IOException("OEAPI response has no persons page");
    }
    return body;
  }

  private HttpResponse<String> send(HttpRequest request) throws IOException {
    try {
      return http.send(request, HttpResponse.BodyHandlers.ofString());
    } catch (IOException e) {
      throw new IOException("OEAPI request failed: " + e.getClass().getSimpleName());
    } catch (InterruptedException e) {
      Thread.currentThread().interrupt();
      throw new IOException("OEAPI request interrupted");
    }
  }
}
