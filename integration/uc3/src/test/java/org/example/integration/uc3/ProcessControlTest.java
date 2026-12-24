// SPDX-License-Identifier: MPL-2.0
package org.example.integration.uc3;

import static org.junit.jupiter.api.Assertions.assertArrayEquals;
import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotSame;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.nio.charset.StandardCharsets;
import java.nio.file.Path;
import java.security.cert.X509Certificate;
import java.util.ArrayList;
import java.util.Base64;
import java.util.List;
import java.util.concurrent.CopyOnWriteArrayList;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicReference;
import org.apache.camel.impl.DefaultCamelContext;
import org.apache.camel.support.DefaultExchange;
import org.junit.jupiter.api.Test;

class ProcessControlTest {

  private static DefaultExchange exchange() {
    return new DefaultExchange(new DefaultCamelContext());
  }

  @Test
  void defaultDoesNotHalt() throws Exception {
    var codes = new ArrayList<Integer>();
    HaltAfterWrite.fromEnvironment("false", codes::add).process(exchange());
    assertTrue(codes.isEmpty());
  }

  @Test
  void enabledHaltsWith137() throws Exception {
    var codes = new ArrayList<Integer>();
    new HaltAfterWrite(true, codes::add).process(exchange());
    assertEquals(List.of(137), codes);
  }

  @Test
  void trueEnablesHalt() throws Exception {
    var codes = new ArrayList<Integer>();
    HaltAfterWrite.fromEnvironment("true", codes::add).process(exchange());
    assertEquals(List.of(137), codes);
  }

  @Test
  void otherHaltValueIsConfigurationError() {
    for (var value : new String[] {"yes", "TRUE", "", null}) {
      assertThrows(Uc3ConfigurationException.class, () -> HaltAfterWrite.fromEnvironment(value));
    }
  }

  @Test
  void replayAbortExitsWithOne() throws Exception {
    var codes = new CopyOnWriteArrayList<Integer>();
    var thread = new AtomicReference<Thread>();
    var done = new CountDownLatch(1);
    var exchange = exchange();
    exchange.getMessage().setHeader("ce_id", "r1:gold/hr_employee");
    new ReplayAbort(code -> {
      codes.add(code);
      thread.set(Thread.currentThread());
      done.countDown();
    }).process(exchange);
    assertTrue(done.await(5, TimeUnit.SECONDS));
    assertEquals(List.of(1), codes);
    assertNotSame(Thread.currentThread(), thread.get());
    assertTrue(thread.get().isDaemon());
  }

  @Test
  void sftpKeyDecodesBase64() {
    var raw = "key-bytes".getBytes(StandardCharsets.UTF_8);
    assertArrayEquals(raw, SftpKey.decode(Base64.getEncoder().encodeToString(raw)));
  }

  @Test
  void emptySftpKeyIsConfigurationError() {
    assertThrows(Uc3ConfigurationException.class, () -> SftpKey.decode(""));
    assertThrows(Uc3ConfigurationException.class, () -> SftpKey.decode(null));
  }

  @Test
  void badSftpKeyHidesInput() {
    var error = assertThrows(Uc3ConfigurationException.class, () -> SftpKey.decode("not base64 !!SECRET"));
    assertFalse(error.getMessage().contains("SECRET"));
  }

  @Test
  void trustsOnlyTheGivenCa() throws Exception {
    var pem = Path.of(getClass().getResource("/test-ca.pem").toURI());
    X509Certificate expected;
    try (var in = java.nio.file.Files.newInputStream(pem)) {
      expected = (X509Certificate) java.security.cert.CertificateFactory.getInstance("X.509").generateCertificate(in);
    }
    var issuers = PemTrust.trustManager(pem).getAcceptedIssuers();
    assertEquals(1, issuers.length);
    assertEquals(expected, issuers[0]);
    assertEquals("TLS", PemTrust.sslContext(pem).getProtocol());
  }

  @Test
  void missingPemIsConfigurationError() {
    assertThrows(Uc3ConfigurationException.class, () -> PemTrust.sslContext(Path.of("/nonexistent/ca.pem")));
  }
}
