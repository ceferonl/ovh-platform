// SPDX-License-Identifier: MPL-2.0
package org.example.integration.soap.stub;

import java.io.ByteArrayInputStream;
import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.security.GeneralSecurityException;
import java.security.KeyStore;
import java.time.Duration;
import java.time.Instant;
import java.util.Collections;
import java.util.List;
import java.util.UUID;
import javax.xml.parsers.DocumentBuilderFactory;
import javax.xml.parsers.ParserConfigurationException;
import javax.xml.transform.OutputKeys;
import javax.xml.transform.Transformer;
import javax.xml.transform.TransformerException;
import javax.xml.transform.TransformerFactory;
import javax.xml.transform.dom.DOMSource;
import javax.xml.transform.stream.StreamResult;
import org.apache.wss4j.common.WSEncryptionPart;
import org.apache.wss4j.common.crypto.Merlin;
import org.apache.wss4j.common.ext.WSSecurityException;
import org.apache.wss4j.dom.WSConstants;
import org.apache.wss4j.dom.engine.WSSConfig;
import org.apache.wss4j.dom.message.WSSecHeader;
import org.apache.wss4j.dom.message.WSSecSignature;
import org.apache.wss4j.dom.message.WSSecTimestamp;
import org.w3c.dom.Document;
import org.xml.sax.SAXException;

/**
 * Builds the SOAP 1.1 requests of the sender test cases (spec section 10).
 *
 * <p>The only I/O is reading the keystores from the settings.
 */
public final class RequestFactory {

    private static final String SOAP_NS = "http://schemas.xmlsoap.org/soap/envelope/";
    private static final String CONTRACT_NS = "urn:demo-hogeschool:hr:contractmutatie:v1";
    private static final String KEYSTORE_TYPE = "PKCS12";
    private static final int TIMESTAMP_TTL_SECONDS = 300;
    private static final Duration EXPIRED_AGE = Duration.ofMinutes(10);
    private static final Duration RESEND_INTERVAL = Duration.ofSeconds(1);
    private static final String VALID_FTE = "1.00";
    private static final String XSD_INVALID_FTE = "1.5";
    private static final String TAMPERED_FTE = "1.10";
    private static final String DOCTYPE = "<!DOCTYPE soap:Envelope>";
    private static final String ENVELOPE = """
            <soap:Envelope xmlns:soap="%s"><soap:Body>\
            <ContractmutatieVerzoek xmlns="%s">\
            <BerichtId>%s</BerichtId>\
            <ContractId>100042-1</ContractId>\
            <Personeelsnummer>100042</Personeelsnummer>\
            <Afdeling>TEC-ICT</Afdeling>\
            <Kostenplaats>4110</Kostenplaats>\
            <Contracttype>vast</Contracttype>\
            <Fte>%s</Fte>\
            <Startdatum>2019-09-01</Startdatum>\
            <Mutatiedatum>2027-01-04T09:15:00Z</Mutatiedatum>\
            </ContractmutatieVerzoek></soap:Body></soap:Envelope>""";

    private final SenderSettings settings;

    /** Creates a factory that signs with the keystores in the settings. */
    public RequestFactory(SenderSettings settings) {
        this.settings = settings;
    }

    /**
     * Builds the requests of one case.
     *
     * @param sendCase the test case
     * @param berichtId the {@code BerichtId} of the request
     * @param now the creation time of the WS-Security timestamp
     * @return one request, or two with the same {@code BerichtId} for {@link SendCase#RESEND}
     * @throws IOException if a keystore cannot be read
     * @throws GeneralSecurityException if a keystore cannot be loaded or signing fails
     */
    public List<byte[]> build(SendCase sendCase, UUID berichtId, Instant now)
            throws IOException, GeneralSecurityException {
        Path sender = settings.senderKeystore();
        return switch (sendCase) {
            case VALID -> List.of(serialize(signed(envelope(berichtId, VALID_FTE), sender, now, true)));
            case XSD_INVALID -> List.of(serialize(signed(envelope(berichtId, XSD_INVALID_FTE), sender, now, true)));
            case TAMPERED -> List.of(serialize(tampered(signed(envelope(berichtId, VALID_FTE), sender, now, true))));
            case UNTRUSTED -> List.of(serialize(
                    signed(envelope(berichtId, VALID_FTE), settings.untrustedKeystore(), now, true)));
            case UNSIGNED -> List.of(serialize(envelope(berichtId, VALID_FTE)));
            case BODY_NOT_SIGNED -> List.of(serialize(signed(envelope(berichtId, VALID_FTE), sender, now, false)));
            case EXPIRED -> List.of(serialize(
                    signed(envelope(berichtId, VALID_FTE), sender, now.minus(EXPIRED_AGE), true)));
            case RESEND -> List.of(
                    serialize(signed(envelope(berichtId, VALID_FTE), sender, now, true)),
                    serialize(signed(envelope(berichtId, VALID_FTE), sender, now.plus(RESEND_INTERVAL), true)));
            case DOCTYPE -> List.of(withDoctype(serialize(signed(envelope(berichtId, VALID_FTE), sender, now, true))));
        };
    }

    private Document signed(Document envelope, Path keystore, Instant created, boolean signBody)
            throws IOException, GeneralSecurityException {
        KeyStore keys = loadKeyStore(keystore);
        Merlin crypto = new Merlin();
        crypto.setKeyStore(keys);
        try {
            WSSConfig.init();
            WSSecHeader header = new WSSecHeader(envelope);
            header.insertSecurityHeader();

            WSSecTimestamp timestamp = new WSSecTimestamp(header);
            timestamp.setTimeToLive(TIMESTAMP_TTL_SECONDS);
            timestamp.setWsTimeSource(() -> created);
            timestamp.build();

            WSSecSignature signature = new WSSecSignature(header);
            signature.setUserInfo(signingAlias(keys, keystore), new String(settings.keystorePassword()));
            signature.setKeyIdentifierType(WSConstants.BST_DIRECT_REFERENCE);
            signature.setSignatureAlgorithm(WSConstants.RSA_SHA256);
            signature.setDigestAlgo(WSConstants.SHA256);
            if (signBody) {
                signature.getParts().add(new WSEncryptionPart(WSConstants.ELEM_BODY, SOAP_NS, ""));
            }
            signature.getParts().add(new WSEncryptionPart(WSConstants.TIMESTAMP_TOKEN_LN, WSConstants.WSU_NS, ""));
            return signature.build(crypto);
        } catch (WSSecurityException err) {
            throw new GeneralSecurityException("cannot sign request with keystore " + keystore, err);
        }
    }

    private KeyStore loadKeyStore(Path keystore) throws IOException, GeneralSecurityException {
        KeyStore keys = KeyStore.getInstance(KEYSTORE_TYPE);
        try (InputStream in = Files.newInputStream(keystore)) {
            keys.load(in, settings.keystorePassword());
        }
        return keys;
    }

    private static String signingAlias(KeyStore keys, Path keystore) throws GeneralSecurityException {
        for (String alias : Collections.list(keys.aliases())) {
            if (keys.isKeyEntry(alias)) {
                return alias;
            }
        }
        throw new GeneralSecurityException("keystore " + keystore + " has no private key");
    }

    private static Document tampered(Document signed) {
        signed.getElementsByTagNameNS(CONTRACT_NS, "Fte").item(0).setTextContent(TAMPERED_FTE);
        return signed;
    }

    private static byte[] withDoctype(byte[] request) {
        byte[] doctype = DOCTYPE.getBytes(StandardCharsets.UTF_8);
        byte[] result = new byte[doctype.length + request.length];
        System.arraycopy(doctype, 0, result, 0, doctype.length);
        System.arraycopy(request, 0, result, doctype.length, request.length);
        return result;
    }

    private static Document envelope(UUID berichtId, String fte) {
        String xml = ENVELOPE.formatted(SOAP_NS, CONTRACT_NS, berichtId, fte);
        try {
            DocumentBuilderFactory factory = DocumentBuilderFactory.newDefaultInstance();
            factory.setNamespaceAware(true);
            return factory.newDocumentBuilder().parse(new ByteArrayInputStream(xml.getBytes(StandardCharsets.UTF_8)));
        } catch (ParserConfigurationException | SAXException | IOException err) {
            throw new IllegalStateException("cannot parse the request template", err);
        }
    }

    private static byte[] serialize(Document document) {
        try {
            Transformer transformer = TransformerFactory.newDefaultInstance().newTransformer();
            transformer.setOutputProperty(OutputKeys.OMIT_XML_DECLARATION, "yes");
            transformer.setOutputProperty(OutputKeys.ENCODING, StandardCharsets.UTF_8.name());
            ByteArrayOutputStream out = new ByteArrayOutputStream();
            transformer.transform(new DOMSource(document), new StreamResult(out));
            return out.toByteArray();
        } catch (TransformerException err) {
            throw new IllegalStateException("cannot serialize the request", err);
        }
    }
}
