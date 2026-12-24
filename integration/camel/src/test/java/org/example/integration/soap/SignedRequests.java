// SPDX-License-Identifier: MPL-2.0
package org.example.integration.soap;

import java.io.ByteArrayInputStream;
import java.io.ByteArrayOutputStream;
import java.io.InputStream;
import java.nio.file.Files;
import java.nio.file.Path;
import java.security.KeyStore;
import java.util.Collections;
import javax.xml.parsers.DocumentBuilderFactory;
import javax.xml.transform.OutputKeys;
import javax.xml.transform.Transformer;
import javax.xml.transform.TransformerFactory;
import javax.xml.transform.dom.DOMSource;
import javax.xml.transform.stream.StreamResult;
import org.apache.wss4j.common.WSEncryptionPart;
import org.apache.wss4j.common.crypto.Merlin;
import org.apache.wss4j.dom.WSConstants;
import org.apache.wss4j.dom.engine.WSSConfig;
import org.apache.wss4j.dom.message.WSSecHeader;
import org.apache.wss4j.dom.message.WSSecSignature;
import org.apache.wss4j.dom.message.WSSecTimestamp;
import org.w3c.dom.Document;

/** Signs a SOAP envelope with chosen algorithms, for requests that no sender case covers. */
final class SignedRequests {

  private static final String SOAP_NS = "http://schemas.xmlsoap.org/soap/envelope/";
  private static final String KEYSTORE_TYPE = "PKCS12";
  private static final int TIMESTAMP_TTL_SECONDS = 300;

  private SignedRequests() {}

  /**
   * Adds a timestamp and a signature over the body and the timestamp.
   *
   * @param unsigned the serialized SOAP 1.1 envelope without a security header
   * @param keystore the PKCS12 keystore with the signing key
   * @param password the password of the keystore and its key
   * @param signatureAlgorithm the URI of the signature algorithm
   * @param digestAlgorithm the URI of the digest algorithm
   * @return the serialized signed envelope
   * @throws Exception if parsing, signing or serializing fails
   */
  static byte[] sign(
      byte[] unsigned,
      Path keystore,
      char[] password,
      String signatureAlgorithm,
      String digestAlgorithm)
      throws Exception {
    DocumentBuilderFactory factory = DocumentBuilderFactory.newDefaultInstance();
    factory.setNamespaceAware(true);
    Document envelope = factory.newDocumentBuilder().parse(new ByteArrayInputStream(unsigned));

    KeyStore keys = KeyStore.getInstance(KEYSTORE_TYPE);
    try (InputStream in = Files.newInputStream(keystore)) {
      keys.load(in, password);
    }
    Merlin crypto = new Merlin();
    crypto.setKeyStore(keys);

    WSSConfig.init();
    WSSecHeader header = new WSSecHeader(envelope);
    header.insertSecurityHeader();
    WSSecTimestamp timestamp = new WSSecTimestamp(header);
    timestamp.setTimeToLive(TIMESTAMP_TTL_SECONDS);
    timestamp.build();

    WSSecSignature signature = new WSSecSignature(header);
    String alias = Collections.list(keys.aliases()).getFirst();
    signature.setUserInfo(alias, new String(password));
    signature.setKeyIdentifierType(WSConstants.BST_DIRECT_REFERENCE);
    signature.setSignatureAlgorithm(signatureAlgorithm);
    signature.setDigestAlgo(digestAlgorithm);
    signature.getParts().add(new WSEncryptionPart(WSConstants.ELEM_BODY, SOAP_NS, ""));
    signature
        .getParts()
        .add(new WSEncryptionPart(WSConstants.TIMESTAMP_TOKEN_LN, WSConstants.WSU_NS, ""));
    Document signed = signature.build(crypto);

    Transformer transformer = TransformerFactory.newDefaultInstance().newTransformer();
    transformer.setOutputProperty(OutputKeys.OMIT_XML_DECLARATION, "yes");
    ByteArrayOutputStream out = new ByteArrayOutputStream();
    transformer.transform(new DOMSource(signed), new StreamResult(out));
    return out.toByteArray();
  }
}
