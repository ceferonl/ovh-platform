// SPDX-License-Identifier: MPL-2.0
package org.example.integration.soap;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertTrue;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import java.io.IOException;
import java.io.InputStream;
import java.io.StringReader;
import java.io.StringWriter;
import java.util.Comparator;
import java.util.Set;
import java.util.TreeSet;
import javax.xml.transform.Transformer;
import javax.xml.transform.TransformerFactory;
import javax.xml.transform.stream.StreamResult;
import javax.xml.transform.stream.StreamSource;
import net.sf.saxon.s9api.Processor;
import net.sf.saxon.s9api.SaxonApiException;
import net.sf.saxon.s9api.Serializer;
import net.sf.saxon.s9api.XsltExecutable;
import net.sf.saxon.s9api.XsltTransformer;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.CsvSource;

class CanonicalTransformTest {

    private static final String XSLT = "xslt/contractmutatie-to-canonical.xsl";
    private static final ObjectMapper MAPPER = new ObjectMapper();
    private static final Comparator<JsonNode> NUMERIC_BY_VALUE = (a, b) ->
            a.isNumber() && b.isNumber() ? a.decimalValue().compareTo(b.decimalValue()) : a.equals(b) ? 0 : 1;

    private static final String EXPECTED_T1 = """
            {"contract_id":"100042-1","employee_id":"100042","org_unit_id":"TEC-ICT",
             "cost_centre_code":"4110","contract_type":"permanent","fte":1.0,
             "start_date":"2019-09-01","end_date":null,"modified_at":"2027-01-04T09:15:00Z"}
            """;

    private static String request(String contractType, String modified, boolean withCostCentre) {
        return """
                <ContractmutatieVerzoek xmlns="urn:demo-hogeschool:hr:contractmutatie:v1">
                  <BerichtId>3f2b8c1e-5a47-4d0e-9b6a-1c2d3e4f5a6b</BerichtId>
                  <ContractId>100042-1</ContractId>
                  <Personeelsnummer>100042</Personeelsnummer>
                  <Afdeling>TEC-ICT</Afdeling>
                  %s
                  <Contracttype>%s</Contracttype>
                  <Fte>1.00</Fte>
                  <Startdatum>2019-09-01</Startdatum>
                  <Mutatiedatum>%s</Mutatiedatum>
                </ContractmutatieVerzoek>
                """.formatted(withCostCentre ? "<Kostenplaats>4110</Kostenplaats>" : "", contractType, modified);
    }

    private static String t1() {
        return request("V", "2027-01-04T09:15:00Z", true);
    }

    private static String transform(String xml) throws SaxonApiException, IOException {
        Processor processor = new Processor(false);
        try (InputStream xsl = CanonicalTransformTest.class.getClassLoader().getResourceAsStream(XSLT)) {
            XsltExecutable executable = processor.newXsltCompiler().compile(new StreamSource(xsl));
            XsltTransformer transformer = executable.load();
            transformer.setSource(new StreamSource(new StringReader(xml)));
            StringWriter out = new StringWriter();
            transformer.setDestination(processor.newSerializer(out));
            transformer.transform();
            return out.toString();
        }
    }

    private static JsonNode transformToJson(String xml) throws Exception {
        return MAPPER.readTree(transform(xml));
    }

    private static void assertJsonEquals(JsonNode expected, JsonNode actual) {
        assertTrue(expected.equals(NUMERIC_BY_VALUE, actual), "expected " + expected + " but was " + actual);
    }

    @Test
    void t1ProducesCanonicalJson() throws Exception {
        assertJsonEquals(MAPPER.readTree(EXPECTED_T1), transformToJson(t1()));
    }

    @Test
    void t1ThroughJaxpMatches() throws Exception {
        TransformerFactory factory = new net.sf.saxon.TransformerFactoryImpl();
        try (InputStream xsl = getClass().getClassLoader().getResourceAsStream(XSLT)) {
            Transformer transformer = factory.newTransformer(new StreamSource(xsl));
            StringWriter out = new StringWriter();
            transformer.transform(new StreamSource(new StringReader(t1())), new StreamResult(out));
            assertJsonEquals(MAPPER.readTree(EXPECTED_T1), MAPPER.readTree(out.toString()));
        }
    }

    @ParameterizedTest
    @CsvSource({"V,permanent", "vast,permanent", "T,temporary_fixed", "tijdelijk,temporary_fixed"})
    void contracttypeMapping(String source, String expected) throws Exception {
        JsonNode json = transformToJson(request(source, "2027-01-04T09:15:00Z", true));
        assertEquals(expected, json.get("contract_type").asText());
    }

    @Test
    void offsetIsConvertedToUtc() throws Exception {
        JsonNode json = transformToJson(request("V", "2027-01-04T10:15:00+01:00", true));
        assertEquals("2027-01-04T09:15:00Z", json.get("modified_at").asText());
    }

    @Test
    void absentOptionalsBecomeNull() throws Exception {
        JsonNode json = transformToJson(request("V", "2027-01-04T09:15:00Z", false));
        assertTrue(json.get("cost_centre_code").isNull());
        assertTrue(json.get("end_date").isNull());
    }

    @Test
    void exactlyNineFields() throws Exception {
        Set<String> names = new TreeSet<>();
        transformToJson(t1()).fieldNames().forEachRemaining(names::add);
        assertEquals(new TreeSet<>(Set.of("contract_id", "employee_id", "org_unit_id", "cost_centre_code",
                "contract_type", "fte", "start_date", "end_date", "modified_at")), names);
    }
}
