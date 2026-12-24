// SPDX-License-Identifier: MPL-2.0
package org.example.integration.soap.stub;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertNotEquals;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.io.ByteArrayInputStream;
import java.io.InputStream;
import java.math.BigDecimal;
import java.net.URI;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.security.KeyStore;
import java.time.Instant;
import java.util.List;
import java.util.Set;
import java.util.UUID;
import java.util.stream.Collectors;
import javax.xml.XMLConstants;
import javax.xml.parsers.DocumentBuilderFactory;
import javax.xml.transform.dom.DOMSource;
import javax.xml.validation.SchemaFactory;
import org.apache.wss4j.common.crypto.Merlin;
import org.apache.wss4j.common.ext.WSSecurityException;
import org.apache.wss4j.dom.WSConstants;
import org.apache.wss4j.dom.WSDataRef;
import org.apache.wss4j.dom.engine.WSSecurityEngine;
import org.apache.wss4j.dom.engine.WSSecurityEngineResult;
import org.apache.wss4j.dom.handler.WSHandlerResult;
import org.junit.jupiter.api.Test;
import org.w3c.dom.Document;
import org.w3c.dom.Element;

class RequestFactoryTest {

    private static final Path KEYS = Path.of("target", "test-keys");
    private static final char[] PASSWORD = "test-only".toCharArray();
    private static final String CONTRACT_NS = "urn:demo-hogeschool:hr:contractmutatie:v1";
    private static final String XSD = "wsdl/contractmutatie.xsd";
    private static final UUID BERICHT_ID = UUID.fromString("0f8fad5b-d9cb-469f-a165-70867728950e");

    private final RequestFactory factory = new RequestFactory(new SenderSettings(
            URI.create("http://localhost:8080/unused"),
            KEYS.resolve("sender.p12"),
            KEYS.resolve("untrusted.p12"),
            PASSWORD));

    @Test
    void validIsSignedOverBodyAndTimestamp() throws Exception {
        Document request = parse(single(SendCase.VALID));

        assertEquals(Set.of("Body", "Timestamp"), signedElements(verify(request)));
    }

    @Test
    void validCarriesTheT1Mutation() throws Exception {
        Document request = parse(single(SendCase.VALID));

        assertEquals(BERICHT_ID.toString(), contractField(request, "BerichtId"));
        assertEquals("100042-1", contractField(request, "ContractId"));
        assertEquals("100042", contractField(request, "Personeelsnummer"));
        assertEquals("TEC-ICT", contractField(request, "Afdeling"));
        assertEquals("4110", contractField(request, "Kostenplaats"));
        assertEquals("vast", contractField(request, "Contracttype"));
        assertEquals("1.00", contractField(request, "Fte"));
        assertEquals("2019-09-01", contractField(request, "Startdatum"));
        assertEquals("2027-01-04T09:15:00Z", contractField(request, "Mutatiedatum"));
    }

    @Test
    void validBodyMatchesXsd() throws Exception {
        Element verzoek = contractRequest(parse(single(SendCase.VALID)));

        validateAgainstXsd(verzoek);
    }

    @Test
    void tamperedFailsVerification() throws Exception {
        Document request = parse(single(SendCase.TAMPERED));

        assertEquals("1.10", contractField(request, "Fte"));
        WSSecurityException error = assertThrows(WSSecurityException.class, () -> verify(request));
        assertEquals(WSSecurityException.ErrorCode.FAILED_CHECK, error.getErrorCode());
    }

    @Test
    void untrustedSignsWithOtherKey() throws Exception {
        Document request = parse(single(SendCase.UNTRUSTED));

        WSSecurityException error = assertThrows(WSSecurityException.class, () -> verify(request));
        assertEquals(WSSecurityException.ErrorCode.FAILURE, error.getErrorCode());
        assertEquals("certpath", error.getMsgID());
    }

    @Test
    void untrustedIsValidForItsOwnCertificate() throws Exception {
        Document request = parse(single(SendCase.UNTRUSTED));

        assertEquals(Set.of("Body", "Timestamp"), signedElements(verify(request, KEYS.resolve("untrusted.p12"))));
    }

    @Test
    void unsignedHasNoSecurityHeader() throws Exception {
        Document request = parse(single(SendCase.UNSIGNED));

        assertEquals(0, request.getElementsByTagNameNS(WSConstants.WSSE_NS, "Security").getLength());
        assertEquals(BERICHT_ID.toString(), contractField(request, "BerichtId"));
    }

    @Test
    void bodyNotSignedSignsOnlyTimestamp() throws Exception {
        Document request = parse(single(SendCase.BODY_NOT_SIGNED));

        assertEquals(Set.of("Timestamp"), signedElements(verify(request)));
    }

    @Test
    void expiredTimestampIsInThePast() throws Exception {
        Instant now = Instant.now();
        Document request = parse(factory.build(SendCase.EXPIRED, BERICHT_ID, now).getFirst());

        Instant expires = Instant.parse(timestampField(request, "Expires"));
        assertTrue(expires.isBefore(now), "Expires " + expires + " is not before " + now);
    }

    @Test
    void xsdInvalidHasFte150() throws Exception {
        Document request = parse(single(SendCase.XSD_INVALID));

        assertEquals(0, new BigDecimal("1.5").compareTo(new BigDecimal(contractField(request, "Fte"))));
        assertEquals(Set.of("Body", "Timestamp"), signedElements(verify(request)));
    }

    @Test
    void doctypeStartsWithDoctype() throws Exception {
        String request = new String(single(SendCase.DOCTYPE), StandardCharsets.UTF_8);

        assertTrue(request.startsWith("<!DOCTYPE"), "request starts with " + request.substring(0, 20));
    }

    @Test
    void resendHasTwoRequestsSameId() throws Exception {
        List<byte[]> requests = factory.build(SendCase.RESEND, BERICHT_ID, Instant.now());

        assertEquals(2, requests.size());
        Document first = parse(requests.get(0));
        Document second = parse(requests.get(1));
        assertEquals(BERICHT_ID.toString(), contractField(first, "BerichtId"));
        assertEquals(BERICHT_ID.toString(), contractField(second, "BerichtId"));
        assertNotEquals(timestampField(first, "Created"), timestampField(second, "Created"));
    }

    private byte[] single(SendCase sendCase) throws Exception {
        List<byte[]> requests = factory.build(sendCase, BERICHT_ID, Instant.now());
        assertEquals(1, requests.size());
        return requests.getFirst();
    }

    private static Document parse(byte[] request) throws Exception {
        DocumentBuilderFactory factory = DocumentBuilderFactory.newDefaultInstance();
        factory.setNamespaceAware(true);
        factory.setFeature("http://apache.org/xml/features/disallow-doctype-decl", true);
        return factory.newDocumentBuilder().parse(new ByteArrayInputStream(request));
    }

    private static WSHandlerResult verify(Document request) throws Exception {
        return verify(request, KEYS.resolve("truststore.p12"));
    }

    private static WSHandlerResult verify(Document request, Path truststore) throws Exception {
        Merlin trust = new Merlin();
        trust.setTrustStore(loadKeyStore(truststore));
        return new WSSecurityEngine().processSecurityHeader(request, null, null, trust);
    }

    private static Set<String> signedElements(WSHandlerResult result) {
        List<WSSecurityEngineResult> signatures = result.getActionResults().get(WSConstants.SIGN);
        assertEquals(1, signatures.size());
        @SuppressWarnings("unchecked")
        List<WSDataRef> references =
                (List<WSDataRef>) signatures.getFirst().get(WSSecurityEngineResult.TAG_DATA_REF_URIS);
        return references.stream().map(reference -> reference.getName().getLocalPart()).collect(Collectors.toSet());
    }

    private static KeyStore loadKeyStore(Path path) throws Exception {
        KeyStore store = KeyStore.getInstance("PKCS12");
        try (InputStream in = Files.newInputStream(path)) {
            store.load(in, PASSWORD);
        }
        return store;
    }

    private static Element contractRequest(Document request) {
        return (Element) request.getElementsByTagNameNS(CONTRACT_NS, "ContractmutatieVerzoek").item(0);
    }

    private static String contractField(Document request, String name) {
        return request.getElementsByTagNameNS(CONTRACT_NS, name).item(0).getTextContent();
    }

    private static String timestampField(Document request, String name) {
        return request.getElementsByTagNameNS(WSConstants.WSU_NS, name).item(0).getTextContent();
    }

    private static void validateAgainstXsd(Element element) throws Exception {
        SchemaFactory schemas = SchemaFactory.newDefaultInstance();
        schemas.setProperty(XMLConstants.ACCESS_EXTERNAL_SCHEMA, "");
        schemas.setProperty(XMLConstants.ACCESS_EXTERNAL_DTD, "");
        schemas.newSchema(RequestFactoryTest.class.getClassLoader().getResource(XSD))
                .newValidator()
                .validate(new DOMSource(element));
    }
}
