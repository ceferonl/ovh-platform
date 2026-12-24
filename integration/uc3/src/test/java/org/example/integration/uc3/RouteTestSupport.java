// SPDX-License-Identifier: MPL-2.0
package org.example.integration.uc3;

import java.math.BigDecimal;
import java.nio.charset.StandardCharsets;
import java.time.OffsetDateTime;
import java.util.List;
import java.util.Map;
import java.util.Properties;
import java.util.concurrent.CopyOnWriteArrayList;
import java.util.concurrent.atomic.AtomicInteger;
import io.micrometer.core.instrument.Counter;
import io.micrometer.core.instrument.MeterRegistry;
import io.micrometer.core.instrument.Timer;
import org.apache.camel.CamelConfiguration;
import org.apache.camel.CamelContext;
import org.apache.camel.Exchange;
import org.apache.camel.Processor;
import org.apache.camel.component.kafka.KafkaConstants;
import org.apache.camel.component.kafka.consumer.KafkaManualCommit;
import org.apache.camel.component.micrometer.MicrometerComponent;
import org.apache.camel.component.mock.MockEndpoint;
import org.apache.camel.spi.Registry;
import org.apache.camel.support.processor.idempotent.MemoryIdempotentRepository;
import org.apache.camel.test.junit5.CamelContextConfiguration;
import org.apache.camel.test.main.junit5.CamelMainTestSupport;

/** Runs the UC3 routes with fake beans and mock endpoints in place of Kafka, SFTP and Postgres. */
abstract class RouteTestSupport extends CamelMainTestSupport {

  static final String CE_ID = "r1:gold/hr_employee";
  static final OffsetDateTime WATERMARK = OffsetDateTime.parse("2026-12-22T08:00:00Z");
  static final OffsetDateTime EVENT_MAX = OffsetDateTime.parse("2026-12-22T08:09:41.123456Z");
  static final String GOLD_BODY =
      "{\"asset_key\":[\"gold\",\"hr_employee\"],\"run_id\":\"r1\",\"max_modified_at\":\"2026-12-22T08:09:41.123456Z\"}";
  static final Person PERSON =
      new Person("p-100042", "100042", "Anna", "van", "Dijk", "Anna van Dijk", new BigDecimal("1.0"));
  static final String CSV = "person_id,employee_number,given_name,surname_prefix,surname,display_name,fte\r\n"
      + "p-100042,100042,Anna,van,Dijk,Anna van Dijk,1.0\r\n";

  /** Replaces Uc3Configuration, because Camel Main rejects an empty list of configuration classes. */
  public static final class NoConfiguration implements CamelConfiguration {

    @Override
    public void configure(CamelContext context) throws Exception {
      context.addStartupListener(new Uc3Meters());
    }
  }

  final FakeDeliveryStore store = new FakeDeliveryStore();
  final FakePersonSource persons = new FakePersonSource(List.of(PERSON));
  final MemoryIdempotentRepository repository = new MemoryIdempotentRepository();
  final AtomicInteger commits = new AtomicInteger();
  final List<Integer> halts = new CopyOnWriteArrayList<>();
  volatile HaltAfterWrite halt = new HaltAfterWrite(false, halts::add);

  /** Returns the route files that the container of the test loads. */
  abstract String routeFiles();

  /** Returns the property of the consumer URI and the direct URI that replaces it. */
  abstract Map.Entry<String, String> input();

  @Override
  public void configureContext(CamelContextConfiguration configuration) {
    super.configureContext(configuration);
    var overrides = new Properties();
    overrides.put("camel.main.configuration-classes", NoConfiguration.class.getName());
    overrides.put("camel.main.routes-include-pattern", routeFiles());
    overrides.put(input().getKey(), input().getValue());
    overrides.put("camel.management.enabled", "false");
    overrides.put("uc3.dlt.uri", "mock:dlt");
    overrides.put("uc3.delivered.uri", "mock:delivered");
    overrides.put("uc3.sftp.uri", "mock:sftp");
    overrides.put("uc3.redelivery-delay", "1");
    overrides.put("uc3.kafka.password", "test-only");
    configuration.withUseOverridePropertiesWithPropertiesComponent(overrides);
  }

  @Override
  protected void bindToRegistry(Registry registry) {
    registry.bind("deliveryStore", store);
    registry.bind("personSource", persons);
    registry.bind("idempotentRepository", repository);
    registry.bind("manualCommit", new ManualCommit());
    registry.bind("haltAfterWrite", (Processor) exchange -> halt.process(exchange));
    registry.bind("goldEventReader", new GoldEventReader());
    registry.bind("deadLetterHeaders", new DeadLetterHeaders());
    registry.bind("redeliveryCounter", new RedeliveryCounter());
  }

  /** Returns the registry that the micrometer component fills, as /observe/metrics serves it. */
  MeterRegistry meters() {
    return context.getComponent("micrometer", MicrometerComponent.class).getMetricsRegistry();
  }

  /** Returns the counter value for the name and outcome tag; a missing meter counts as 0. */
  double count(String name, String outcome) {
    var search = meters().find(name);
    if (outcome != null) {
      search = search.tag("outcome", outcome);
    }
    return search.counters().stream().mapToDouble(Counter::count).sum();
  }

  /** Returns the number of recorded delivery durations; a missing timer counts as 0. */
  long timerCount() {
    return meters().find("uc3.delivery.duration").timers().stream().mapToLong(Timer::count).sum();
  }

  MockEndpoint sftp() {
    return getMockEndpoint("mock:sftp");
  }

  MockEndpoint delivered() {
    return getMockEndpoint("mock:delivered");
  }

  MockEndpoint deadLetters() {
    return getMockEndpoint("mock:dlt");
  }

  /** Sends a gold event with the subject and body to the consumer URI of the test. */
  Exchange send(Object subject, String body) {
    return template.send(input().getValue(), exchange -> {
      var message = exchange.getMessage();
      message.setHeader("ce_type", "srdp.asset.materialized");
      message.setHeader("ce_subject", subject);
      message.setHeader("ce_id", CE_ID);
      message.setHeader(KafkaConstants.MANUAL_COMMIT, (KafkaManualCommit) commits::incrementAndGet);
      message.setBody(body);
    });
  }

  Exchange sendGold() {
    return send("gold/hr_employee", GOLD_BODY);
  }

  /** Stores a delivery row for the gold event, as a delivery before this one did. */
  void storeRow(boolean reported) {
    store.rows.put(CE_ID, new DeliveryRow(CE_ID, "hr-medewerkers-r1.csv", 1, WATERMARK, EVENT_MAX,
        FakeDeliveryStore.DELIVERED_AT, reported));
  }

  static String text(Exchange exchange) {
    return new String(exchange.getMessage().getBody(byte[].class), StandardCharsets.UTF_8);
  }
}
