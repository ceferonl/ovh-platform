// SPDX-License-Identifier: MPL-2.0
package org.example.integration.soap;

import static org.junit.jupiter.api.Assertions.assertArrayEquals;
import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import java.io.ByteArrayInputStream;
import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.PrintStream;
import java.net.ServerSocket;
import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.nio.charset.StandardCharsets;
import java.nio.file.Path;
import java.time.Instant;
import java.util.Arrays;
import java.util.Comparator;
import java.util.List;
import java.util.Map;
import java.util.Properties;
import java.util.Set;
import java.util.UUID;
import java.util.regex.Pattern;
import java.util.stream.Stream;
import javax.xml.parsers.DocumentBuilderFactory;
import org.apache.camel.Exchange;
import org.apache.camel.component.mock.MockEndpoint;
import org.apache.camel.test.junit5.CamelContextConfiguration;
import org.apache.camel.test.main.junit5.CamelMainTestSupport;
import org.apache.kafka.common.KafkaException;
import org.apache.wss4j.dom.WSConstants;
import org.junit.jupiter.api.AfterAll;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.TestInstance;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.Arguments;
import org.junit.jupiter.params.provider.MethodSource;
import org.w3c.dom.Document;

import org.example.integration.soap.stub.ExitCodes;
import org.example.integration.soap.stub.RequestFactory;
import org.example.integration.soap.stub.SendCase;
import org.example.integration.soap.stub.SenderSettings;

@TestInstance(TestInstance.Lifecycle.PER_CLASS)
class SoapRouteTest extends CamelMainTestSupport {

  private static final String CONTRACT_NS = "urn:demo-hogeschool:hr:contractmutatie:v1";
  private static final Path KEYS = Path.of("target", "test-keys").toAbsolutePath();
  private static final String PASSWORD = "test-only";
  private static final int PORT = freePort();
  private static final URI ENDPOINT =
      URI.create("http://localhost:" + PORT + "/soap/contractmutatie");
  private static final int MAX_REQUEST_BYTES = 262144;
  private static final int TOO_LARGE_BYTES = 300 * 1024;
  private static final ObjectMapper MAPPER = new ObjectMapper();
  private static final Comparator<JsonNode> NUMERIC_BY_VALUE =
      (a, b) ->
          a.isNumber() && b.isNumber()
              ? a.decimalValue().compareTo(b.decimalValue())
              : a.equals(b) ? 0 : 1;
  private static final String EXPECTED_EVENT =
      """
      {"contract_id":"100042-1","employee_id":"100042","org_unit_id":"TEC-ICT",
       "cost_centre_code":"4110","contract_type":"permanent","fte":1.0,
       "start_date":"2019-09-01","end_date":null,"modified_at":"2027-01-04T09:15:00Z"}
      """;
  private static final Set<String> EVENT_HEADERS =
      Set.of(
          "ce_specversion",
          "ce_id",
          "ce_source",
          "ce_type",
          "ce_time",
          "ce_subject",
          "content-type",
          "CamelKafkaKey");
  private static final Pattern WARN_OR_ERROR = Pattern.compile("^\\[[^\\]]+\\] (WARN|ERROR) ");
  private static final Set<String> DEAD_LETTER_HEADERS =
      Set.of("content-type", "dlt_reason", "dlt_detail", "dlt_stage", "dlt_time", "dlt_source");

  private final HttpClient http =
      HttpClient.newBuilder().version(HttpClient.Version.HTTP_1_1).build();
  private final RequestFactory requests =
      new RequestFactory(
          new SenderSettings(
              ENDPOINT,
              KEYS.resolve("sender.p12"),
              KEYS.resolve("untrusted.p12"),
              PASSWORD.toCharArray()));

  private record Response(int status, String body) {
    int exitCode() {
      return ExitCodes.forResponse(status, body);
    }
  }

  private static int freePort() {
    try (ServerSocket socket = new ServerSocket(0)) {
      return socket.getLocalPort();
    } catch (IOException err) {
      throw new IllegalStateException("no free port", err);
    }
  }

  @Override
  public void configureContext(CamelContextConfiguration configuration) {
    super.configureContext(configuration);
    Properties overrides = new Properties();
    overrides.put("soap.address", ENDPOINT.toString());
    overrides.put("soap.events.uri", "mock:events");
    overrides.put("soap.dlt.uri", "mock:dlt");
    overrides.put("soap.truststore.path", KEYS.resolve("truststore.p12").toString());
    overrides.put("soap.truststore.password", PASSWORD);
    overrides.put("soap.kafka.password", PASSWORD);
    configuration.withUseOverridePropertiesWithPropertiesComponent(overrides);
  }

  @BeforeEach
  void resetMocks() {
    MockEndpoint.resetMocks(context());
  }

  @AfterAll
  void closeClient() {
    http.close();
  }

  private MockEndpoint events() {
    return getMockEndpoint("mock:events");
  }

  private MockEndpoint deadLetters() {
    return getMockEndpoint("mock:dlt");
  }

  private byte[] build(SendCase sendCase, UUID berichtId) throws Exception {
    return requests.build(sendCase, berichtId, Instant.now()).getFirst();
  }

  private Response post(byte[] request) throws Exception {
    HttpRequest httpRequest =
        HttpRequest.newBuilder(ENDPOINT)
            .header("Content-Type", "text/xml; charset=utf-8")
            .header("SOAPAction", "\"\"")
            .POST(HttpRequest.BodyPublishers.ofByteArray(request))
            .build();
    HttpResponse<String> response =
        http.send(httpRequest, HttpResponse.BodyHandlers.ofString(StandardCharsets.UTF_8));
    return new Response(response.statusCode(), response.body());
  }

  private static String text(String xml, String namespace, String localName) throws Exception {
    DocumentBuilderFactory factory = DocumentBuilderFactory.newDefaultInstance();
    factory.setNamespaceAware(true);
    Document document =
        factory
            .newDocumentBuilder()
            .parse(new ByteArrayInputStream(xml.getBytes(StandardCharsets.UTF_8)));
    return document.getElementsByTagNameNS(namespace, localName).item(0).getTextContent();
  }

  private static void assertJsonEquals(String expected, String actual) throws IOException {
    JsonNode expectedJson = MAPPER.readTree(expected);
    JsonNode actualJson = MAPPER.readTree(actual);
    assertTrue(
        expectedJson.equals(NUMERIC_BY_VALUE, actualJson),
        "expected " + expectedJson + " but was " + actualJson);
  }

  private Exchange onlyDeadLetter() {
    assertEquals(0, events().getReceivedCounter(), "events");
    assertEquals(1, deadLetters().getReceivedCounter(), "dead letters");
    return deadLetters().getReceivedExchanges().getFirst();
  }

  private void assertDeadLetter(byte[] request, String reason, String stage) {
    Exchange record = onlyDeadLetter();
    Map<String, Object> headers = record.getIn().getHeaders();
    assertEquals(DEAD_LETTER_HEADERS, headers.keySet());
    assertEquals(reason, headers.get("dlt_reason"));
    assertEquals(stage, headers.get("dlt_stage"));
    assertEquals("text/xml; charset=utf-8", headers.get("content-type"));
    assertEquals("/srdp/integration/soap/contractmutatie", headers.get("dlt_source"));
    Instant.parse((String) headers.get("dlt_time"));
    assertTrue(((String) headers.get("dlt_detail")).length() <= 1000, "dlt_detail length");
    assertArrayEquals(request, record.getIn().getBody(byte[].class));
  }

  @Test
  void validPublishesOneCloudEvent() throws Exception {
    UUID berichtId = UUID.randomUUID();

    Response response = post(build(SendCase.VALID, berichtId));

    assertEquals(200, response.status(), response.body());
    assertEquals(ExitCodes.CONFIRMED, response.exitCode());
    assertEquals("ontvangen", text(response.body(), CONTRACT_NS, "Status"));
    assertEquals(berichtId.toString(), text(response.body(), CONTRACT_NS, "BerichtId"));
    assertEquals(1, events().getReceivedCounter(), "events");
    assertEquals(0, deadLetters().getReceivedCounter(), "dead letters");
    Exchange event = events().getReceivedExchanges().getFirst();
    Map<String, Object> headers = event.getIn().getHeaders();
    assertEquals(EVENT_HEADERS, headers.keySet());
    assertEquals("1.0", headers.get("ce_specversion"));
    assertEquals(berichtId.toString(), headers.get("ce_id"));
    assertEquals("/srdp/integration/soap/contractmutatie", headers.get("ce_source"));
    assertEquals("srdp.hr.contract.changed", headers.get("ce_type"));
    assertEquals("2027-01-04T09:15:00Z", headers.get("ce_time"));
    assertEquals("100042-1", headers.get("ce_subject"));
    assertEquals("application/json", headers.get("content-type"));
    assertEquals("100042-1", headers.get("CamelKafkaKey"));
    assertJsonEquals(EXPECTED_EVENT, event.getIn().getBody(String.class));
  }

  static Stream<Arguments> rejectedCases() {
    return Stream.of(
        Arguments.of(SendCase.XSD_INVALID, "xsd_invalid", "validation"),
        Arguments.of(SendCase.TAMPERED, "signature_invalid", "security"),
        Arguments.of(SendCase.UNTRUSTED, "certificate_untrusted", "security"),
        Arguments.of(SendCase.UNSIGNED, "security_header_invalid", "security"),
        Arguments.of(SendCase.BODY_NOT_SIGNED, "signature_coverage", "security"),
        Arguments.of(SendCase.EXPIRED, "timestamp_expired", "security"),
        Arguments.of(SendCase.DOCTYPE, "soap_invalid", "transport"));
  }

  /** T2 to T7 and T10 of spec section 10: no event, one dead letter, a client fault. */
  @ParameterizedTest
  @MethodSource("rejectedCases")
  void rejectedCaseGoesToDeadLetter(SendCase sendCase, String reason, String stage)
      throws Exception {
    byte[] request = build(sendCase, UUID.randomUUID());

    Response response = post(request);

    assertEquals(ExitCodes.CLIENT_FAULT, response.exitCode(), response.body());
    assertDeadLetter(request, reason, stage);
  }

  /** A request of 300 KiB stops at the limit and keeps one byte above it. */
  @Test
  void tooLargeIsRejected() throws Exception {
    byte[] valid = build(SendCase.VALID, UUID.randomUUID());
    byte[] request = Arrays.copyOf(valid, TOO_LARGE_BYTES);
    Arrays.fill(request, valid.length, request.length, (byte) ' ');

    Response response = post(request);

    assertEquals(ExitCodes.CLIENT_FAULT, response.exitCode(), response.body());
    assertTrue(response.body().contains(":Client</faultcode>"), response.body());
    Exchange record = onlyDeadLetter();
    assertEquals("message_too_large", record.getIn().getHeader("dlt_reason"));
    assertEquals("transport", record.getIn().getHeader("dlt_stage"));
    assertArrayEquals(
        Arrays.copyOf(request, MAX_REQUEST_BYTES + 1), record.getIn().getBody(byte[].class));
  }

  /** The dead-letter endpoint fails: the sender gets its fault, and one WARN line is the only log. */
  @Test
  void deadLetterFailureStillFaults() throws Exception {
    deadLetters()
        .whenAnyExchangeReceived(
            exchange -> {
              throw new IllegalStateException("dead-letter topic unreachable");
            });
    UUID berichtId = UUID.randomUUID();
    byte[] request = build(SendCase.XSD_INVALID, berichtId);
    PrintStream stderr = System.err;
    ByteArrayOutputStream captured = new ByteArrayOutputStream();
    Response response;
    System.setErr(new PrintStream(captured, true, StandardCharsets.UTF_8));
    try {
      response = post(request);
    } finally {
      System.setErr(stderr);
    }

    assertEquals(ExitCodes.CLIENT_FAULT, response.exitCode(), response.body());
    assertEquals(0, events().getReceivedCounter(), "events");
    List<String> lines =
        captured
            .toString(StandardCharsets.UTF_8)
            .lines()
            .filter(line -> WARN_OR_ERROR.matcher(line).find())
            .toList();
    assertEquals(1, lines.size(), String.join("\n", lines));
    String line = lines.getFirst();
    assertTrue(line.contains(" WARN " + DeadLetterFaultInterceptor.class.getName() + " - "), line);
    assertTrue(line.contains("xsd_invalid"), line);
    assertTrue(line.contains(berichtId.toString()), line);
    assertFalse(line.contains("TEC-ICT"), line);
  }

  /** A Kafka error gives a server fault and no dead letter (spec section 7.4). */
  @Test
  void kafkaFailureHasNoDeadLetter() throws Exception {
    events()
        .whenAnyExchangeReceived(
            exchange -> {
              throw new KafkaException("broker down");
            });

    Response response = post(build(SendCase.VALID, UUID.randomUUID()));

    assertEquals(ExitCodes.SERVER_FAULT, response.exitCode(), response.body());
    assertEquals(0, deadLetters().getReceivedCounter(), "dead letters");
  }

  /** Review focus 1: a Mutatiedatum with offset +01:00 becomes UTC in ce_time and the value. */
  @Test
  void timezoneOffsetBecomesUtc() throws Exception {
    UUID berichtId = UUID.randomUUID();
    String unsigned =
        new String(build(SendCase.UNSIGNED, berichtId), StandardCharsets.UTF_8)
            .replace("2027-01-04T09:15:00Z", "2027-01-04T10:15:00+01:00");
    byte[] request =
        SignedRequests.sign(
            unsigned.getBytes(StandardCharsets.UTF_8),
            KEYS.resolve("sender.p12"),
            PASSWORD.toCharArray(),
            WSConstants.RSA_SHA256,
            WSConstants.SHA256);

    Response response = post(request);

    assertEquals(200, response.status(), response.body());
    Exchange event = events().getReceivedExchanges().getFirst();
    assertEquals("2027-01-04T09:15:00Z", event.getIn().getHeader("ce_time"));
    assertEquals(
        "2027-01-04T09:15:00Z",
        MAPPER.readTree(event.getIn().getBody(String.class)).get("modified_at").asText());
  }

  /** Spec section 14.2: a signature with RSA-SHA1 and a SHA-1 digest is rejected. */
  @Test
  void sha1SignatureIsRejected() throws Exception {
    byte[] request =
        SignedRequests.sign(
            build(SendCase.UNSIGNED, UUID.randomUUID()),
            KEYS.resolve("sender.p12"),
            PASSWORD.toCharArray(),
            WSConstants.RSA_SHA1,
            WSConstants.SHA1);

    Response response = post(request);

    assertEquals(ExitCodes.CLIENT_FAULT, response.exitCode(), response.body());
    assertDeadLetter(request, "security_header_invalid", "security");
  }
}
