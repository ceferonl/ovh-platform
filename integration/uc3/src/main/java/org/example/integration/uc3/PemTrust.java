// SPDX-License-Identifier: MPL-2.0
package org.example.integration.uc3;

import java.io.IOException;
import java.nio.file.Files;
import java.nio.file.Path;
import java.security.GeneralSecurityException;
import java.security.KeyStore;
import java.security.cert.CertificateFactory;
import javax.net.ssl.SSLContext;
import javax.net.ssl.TrustManagerFactory;
import javax.net.ssl.X509TrustManager;

/** Builds TLS trust from one PEM certificate, which is the only trust anchor. */
public final class PemTrust {

  private PemTrust() {}

  /**
   * Creates an SSL context that trusts only the certificate in the file.
   *
   * @param pem path of a PEM file with one X.509 certificate
   * @return the SSL context
   * @throws Uc3ConfigurationException when the file cannot be read as a certificate
   */
  public static SSLContext sslContext(Path pem) {
    try {
      var context = SSLContext.getInstance("TLS");
      context.init(null, new javax.net.ssl.TrustManager[] {trustManager(pem)}, null);
      return context;
    } catch (GeneralSecurityException e) {
      throw new Uc3ConfigurationException("cannot create the TLS context");
    }
  }

  /**
   * Creates a trust manager with the certificate in the file as only trust anchor.
   *
   * @param pem path of a PEM file with one X.509 certificate
   * @return the trust manager
   * @throws Uc3ConfigurationException when the file cannot be read as a certificate
   */
  public static X509TrustManager trustManager(Path pem) {
    try (var in = Files.newInputStream(pem)) {
      var certificate = CertificateFactory.getInstance("X.509").generateCertificate(in);
      var store = KeyStore.getInstance(KeyStore.getDefaultType());
      store.load(null, null);
      store.setCertificateEntry("uc3-ca", certificate);
      var factory = TrustManagerFactory.getInstance(TrustManagerFactory.getDefaultAlgorithm());
      factory.init(store);
      return (X509TrustManager) factory.getTrustManagers()[0];
    } catch (IOException | GeneralSecurityException e) {
      throw new Uc3ConfigurationException("cannot read the trust certificate");
    }
  }
}
