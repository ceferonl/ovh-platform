// SPDX-License-Identifier: MPL-2.0
package org.example.integration.soap.contract;

import static org.junit.jupiter.api.Assertions.assertDoesNotThrow;
import static org.junit.jupiter.api.Assertions.assertThrows;

import java.io.StringReader;
import java.net.URL;
import java.util.UUID;
import javax.xml.XMLConstants;
import javax.xml.transform.stream.StreamSource;
import javax.xml.validation.Schema;
import javax.xml.validation.SchemaFactory;
import org.junit.jupiter.api.Test;
import org.xml.sax.SAXException;

class ContractSchemaTest {

    private static final String NS = "urn:demo-hogeschool:hr:contractmutatie:v1";

    private static Schema loadSchema() throws SAXException {
        URL xsd = ContractSchemaTest.class.getResource("/wsdl/contractmutatie.xsd");
        if (xsd == null) {
            throw new IllegalStateException("classpath resource /wsdl/contractmutatie.xsd is missing");
        }
        SchemaFactory factory = SchemaFactory.newInstance(XMLConstants.W3C_XML_SCHEMA_NS_URI);
        return factory.newSchema(xsd);
    }

    private static String request(String berichtId, String fte, String contracttype,
            String mutatiedatum, boolean withAfdeling, boolean withOptionals) {
        StringBuilder xml = new StringBuilder();
        xml.append("<ContractmutatieVerzoek xmlns=\"").append(NS).append("\">");
        xml.append("<BerichtId>").append(berichtId).append("</BerichtId>");
        xml.append("<ContractId>100042-1</ContractId>");
        xml.append("<Personeelsnummer>100042</Personeelsnummer>");
        if (withAfdeling) {
            xml.append("<Afdeling>TEC-ICT</Afdeling>");
        }
        if (withOptionals) {
            xml.append("<Kostenplaats>4110</Kostenplaats>");
        }
        xml.append("<Contracttype>").append(contracttype).append("</Contracttype>");
        xml.append("<Fte>").append(fte).append("</Fte>");
        xml.append("<Startdatum>2019-09-01</Startdatum>");
        xml.append("<Mutatiedatum>").append(mutatiedatum).append("</Mutatiedatum>");
        xml.append("</ContractmutatieVerzoek>");
        return xml.toString();
    }

    private static String valid() {
        return request(UUID.randomUUID().toString(), "1.00", "vast", "2027-01-04T09:15:00Z", true, true);
    }

    private static void validate(String xml) throws Exception {
        loadSchema().newValidator().validate(new StreamSource(new StringReader(xml)));
    }

    private static void assertInvalid(String xml) {
        assertThrows(SAXException.class, () -> validate(xml));
    }

    @Test
    void validRequestPasses() {
        assertDoesNotThrow(() -> validate(valid()));
    }

    @Test
    void fteAboveMaxFails() {
        assertInvalid(request(UUID.randomUUID().toString(), "1.5", "vast", "2027-01-04T09:15:00Z", true, true));
    }

    @Test
    void fteZeroFails() {
        assertInvalid(request(UUID.randomUUID().toString(), "0", "vast", "2027-01-04T09:15:00Z", true, true));
    }

    @Test
    void fteThreeDecimalsFails() {
        assertInvalid(request(UUID.randomUUID().toString(), "0.333", "vast", "2027-01-04T09:15:00Z", true, true));
    }

    @Test
    void unknownContracttypeFails() {
        assertInvalid(request(UUID.randomUUID().toString(), "1.00", "X", "2027-01-04T09:15:00Z", true, true));
    }

    @Test
    void mutatiedatumWithoutZoneFails() {
        assertInvalid(request(UUID.randomUUID().toString(), "1.00", "vast", "2027-01-04T09:15:00", true, true));
    }

    @Test
    void berichtIdUppercaseFails() {
        assertInvalid(request(UUID.randomUUID().toString().toUpperCase(), "1.00", "vast",
                "2027-01-04T09:15:00Z", true, true));
    }

    @Test
    void missingAfdelingFails() {
        assertInvalid(request(UUID.randomUUID().toString(), "1.00", "vast", "2027-01-04T09:15:00Z", false, true));
    }

    @Test
    void optionalElementsMayBeAbsent() {
        assertDoesNotThrow(() -> validate(request(UUID.randomUUID().toString(), "1.00", "vast",
                "2027-01-04T09:15:00Z", true, false)));
    }
}
