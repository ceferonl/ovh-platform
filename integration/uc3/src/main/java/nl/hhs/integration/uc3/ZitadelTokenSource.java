// SPDX-License-Identifier: MPL-2.0
package nl.hhs.integration.uc3;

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
import java.time.Clock;
import java.time.Duration;
import java.time.Instant;
import java.util.Base64;

/** Fetches Zitadel tokens with the client credentials grant and caches them. */
public class ZitadelTokenSource implements TokenSource {

  /** The client credentials and the Zitadel project of the API. */
  public record ClientCredentials(String clientId, String clientSecret, String projectId) {}

  private static final Duration TIMEOUT = Duration.ofSeconds(10);
  private static final Duration EARLY_REFRESH = Duration.ofSeconds(60);
  private static final ObjectMapper MAPPER = new ObjectMapper();

  private final HttpClient http;
  private final URI tokenUrl;
  private final ClientCredentials credentials;
  private final Clock clock;
  private String cachedToken;
  private Instant refreshAt = Instant.MIN;

  public ZitadelTokenSource(HttpClient http, URI tokenUrl, ClientCredentials credentials, Clock clock) {
    this.http = http;
    this.tokenUrl = tokenUrl;
    this.credentials = credentials;
    this.clock = clock;
  }

  @Override
  public synchronized String token() throws IOException {
    if (cachedToken != null && clock.instant().isBefore(refreshAt)) {
      return cachedToken;
    }
    if (isEmpty(credentials.clientId()) || isEmpty(credentials.clientSecret())) {
      throw new IOException("HHS_UC3_CLIENT_ID or HHS_UC3_CLIENT_SECRET is empty");
    }
    var scope = "openid urn:zitadel:iam:org:project:id:" + credentials.projectId()
        + ":aud urn:zitadel:iam:org:projects:roles";
    var basic = Base64.getEncoder().encodeToString(
        (credentials.clientId() + ":" + credentials.clientSecret()).getBytes(StandardCharsets.UTF_8));
    var request = HttpRequest.newBuilder(tokenUrl)
        .timeout(TIMEOUT)
        .header("Authorization", "Basic " + basic)
        .header("Content-Type", "application/x-www-form-urlencoded")
        .POST(HttpRequest.BodyPublishers.ofString("grant_type=client_credentials&scope="
            + URLEncoder.encode(scope, StandardCharsets.UTF_8)))
        .build();
    var response = send(request);
    var status = response.statusCode();
    if (status == 400 || status == 401) {
      throw new Uc3ConfigurationException("token request failed with HTTP " + status);
    }
    if (status != 200) {
      throw new IOException("token request failed with HTTP " + status);
    }
    JsonNode json;
    try {
      json = MAPPER.readTree(response.body());
    } catch (JsonProcessingException e) {
      throw new IOException("token response is not valid JSON");
    }
    var token = json.path("access_token");
    var expiresIn = json.path("expires_in");
    if (!token.isTextual() || !expiresIn.canConvertToLong()) {
      throw new IOException("token response is incomplete");
    }
    cachedToken = token.asText();
    refreshAt = clock.instant().plusSeconds(expiresIn.asLong()).minus(EARLY_REFRESH);
    return cachedToken;
  }

  private HttpResponse<String> send(HttpRequest request) throws IOException {
    try {
      return http.send(request, HttpResponse.BodyHandlers.ofString());
    } catch (IOException e) {
      throw new IOException("token request failed: " + e.getClass().getSimpleName());
    } catch (InterruptedException e) {
      Thread.currentThread().interrupt();
      throw new IOException("token request interrupted");
    }
  }

  private static boolean isEmpty(String value) {
    return value == null || value.isEmpty();
  }
}
