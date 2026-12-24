// SPDX-License-Identifier: MPL-2.0
package org.example.integration.uc3;

import java.net.URI;
import java.net.http.HttpClient;
import java.nio.file.Path;
import java.time.Clock;
import java.time.Duration;
import javax.sql.DataSource;
import org.apache.camel.BindToRegistry;
import org.apache.camel.CamelConfiguration;
import org.apache.camel.CamelContext;
import org.apache.camel.PropertyInject;
import org.apache.camel.processor.idempotent.jdbc.JdbcMessageIdRepository;
import org.postgresql.ds.PGSimpleDataSource;

/** Binds the beans of the UC3 routes: database, OEAPI client, SFTP key and route processors. */
public class Uc3Configuration implements CamelConfiguration {

  private static final String DATABASE_USER = "uc3";
  private static final String PROCESSOR_NAME = "uc3-hr-csv-delivery";
  private static final Duration CONNECT_TIMEOUT = Duration.ofSeconds(10);

  /** Adds the listener that registers the UC3 meters at 0 when the context has started. */
  @Override
  public void configure(CamelContext context) throws Exception {
    context.addStartupListener(new Uc3Meters());
  }

  @PropertyInject("uc3.db-url")
  private String databaseUrl;

  @PropertyInject("uc3.db.password")
  private String databasePassword;

  @PropertyInject("uc3.ca-file")
  private String caFile;

  @PropertyInject("uc3.oeapi.base-url")
  private String oeapiBaseUrl;

  @PropertyInject("uc3.token-url")
  private String tokenUrl;

  @PropertyInject("uc3.client-id")
  private String clientId;

  @PropertyInject("uc3.client-secret")
  private String clientSecret;

  @PropertyInject("uc3.project-id")
  private String projectId;

  @PropertyInject("uc3.sftp.private-key")
  private String sftpPrivateKey;

  @PropertyInject("uc3.halt-after-write")
  private String haltAfterWrite;

  private PGSimpleDataSource dataSource;

  /** Returns the data source of the database uc3, shared by the idempotent repository and the store. */
  @BindToRegistry("uc3DataSource")
  public synchronized DataSource uc3DataSource() {
    if (dataSource == null) {
      dataSource = new PGSimpleDataSource();
      dataSource.setURL(databaseUrl);
      dataSource.setUser(DATABASE_USER);
      dataSource.setPassword(databasePassword);
    }
    return dataSource;
  }

  /** Returns the idempotent repository of both consumers, in the database uc3. */
  @BindToRegistry("idempotentRepository")
  public JdbcMessageIdRepository idempotentRepository() {
    return new JdbcMessageIdRepository(uc3DataSource(), PROCESSOR_NAME);
  }

  /** Returns the delivery store, after it creates its tables. */
  @BindToRegistry("deliveryStore")
  public DeliveryStore deliveryStore() {
    var store = new JdbcDeliveryStore(uc3DataSource(), Clock.systemUTC());
    store.createTables();
    return store;
  }

  /** Returns the OEAPI client with its Zitadel token source, which trust only the CA file. */
  @BindToRegistry("personSource")
  public PersonSource personSource() {
    var http = HttpClient.newBuilder()
        .sslContext(PemTrust.sslContext(Path.of(caFile)))
        .connectTimeout(CONNECT_TIMEOUT)
        .build();
    var credentials = new ZitadelTokenSource.ClientCredentials(clientId, clientSecret, projectId);
    var tokens = new ZitadelTokenSource(http, URI.create(tokenUrl), credentials, Clock.systemUTC());
    return new OeapiClient(http, URI.create(oeapiBaseUrl), tokens);
  }

  /** Returns the SFTP private key as bytes, for the option privateKey of the SFTP URI. */
  @BindToRegistry("uc3SftpPrivateKey")
  public byte[] uc3SftpPrivateKey() {
    return SftpKey.decode(sftpPrivateKey);
  }

  /** Returns the processor that halts the JVM after the SFTP write when the setting is true. */
  @BindToRegistry("haltAfterWrite")
  public HaltAfterWrite haltAfterWrite() {
    return HaltAfterWrite.fromEnvironment(haltAfterWrite);
  }

  /** Returns the processor that ends the JVM after a failed replay. */
  @BindToRegistry("replayAbort")
  public ReplayAbort replayAbort() {
    return ReplayAbort.forJvm();
  }

  /** Returns the processor that reads the gold event. */
  @BindToRegistry("goldEventReader")
  public GoldEventReader goldEventReader() {
    return new GoldEventReader();
  }

  /** Returns the processor that sets the dead-letter headers. */
  @BindToRegistry("deadLetterHeaders")
  public DeadLetterHeaders deadLetterHeaders() {
    return new DeadLetterHeaders();
  }

  /** Returns the processor that keeps the redelivery counter for the dead-letter headers. */
  @BindToRegistry("redeliveryCounter")
  public RedeliveryCounter redeliveryCounter() {
    return new RedeliveryCounter();
  }

  /** Returns the processor that commits the Kafka offset. */
  @BindToRegistry("manualCommit")
  public ManualCommit manualCommit() {
    return new ManualCommit();
  }
}
