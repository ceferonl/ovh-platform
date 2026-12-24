// SPDX-License-Identifier: MPL-2.0
package org.example.integration.soap.stub;

import static org.junit.jupiter.api.Assertions.assertEquals;

import org.junit.jupiter.api.Test;

class ExitCodesTest {

    private static final String SOAP_NS = "http://schemas.xmlsoap.org/soap/envelope/";
    private static final String WSSE_NS =
            "http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-wssecurity-secext-1.0.xsd";

    @Test
    void confirmationIsZero() {
        String body = """
                <soap:Envelope xmlns:soap="%s"><soap:Body>\
                <ContractmutatieBevestiging xmlns="urn:demo-hogeschool:hr:contractmutatie:v1">\
                <BerichtId>0f8fad5b-d9cb-469f-a165-70867728950e</BerichtId><Status>ontvangen</Status>\
                </ContractmutatieBevestiging></soap:Body></soap:Envelope>""".formatted(SOAP_NS);

        assertEquals(0, ExitCodes.forResponse(200, body));
    }

    @Test
    void clientFaultIsTwo() {
        assertEquals(2, ExitCodes.forResponse(500, fault("soap:Client", "")));
    }

    @Test
    void wssFaultWithAnyPrefixIsTwo() {
        assertEquals(2, ExitCodes.forResponse(500, fault("ns1:FailedCheck", declare("ns1", WSSE_NS))));
    }

    @Test
    void serverFaultIsThree() {
        assertEquals(3, ExitCodes.forResponse(500, fault("soap:Server", "")));
    }

    @Test
    void serverFaultWithOtherPrefixIsThree() {
        assertEquals(3, ExitCodes.forResponse(500, fault("env:Server", declare("env", SOAP_NS))));
    }

    @Test
    void serverInOtherNamespaceIsTwo() {
        assertEquals(2, ExitCodes.forResponse(500, fault("ns1:Server", declare("ns1", WSSE_NS))));
    }

    @Test
    void noSoapAnswerIsTransportError() {
        assertEquals(ExitCodes.TRANSPORT_ERROR, ExitCodes.forResponse(502, "Bad Gateway"));
    }

    @Test
    void faultCodeIsTheRawText() {
        assertEquals("ns1:FailedCheck", ExitCodes.faultCode(fault("ns1:FailedCheck", declare("ns1", WSSE_NS))).orElseThrow());
    }

    private static String fault(String faultCode, String declarations) {
        return """
                <soap:Envelope xmlns:soap="%s"%s><soap:Body><soap:Fault>\
                <faultcode>%s</faultcode><faultstring>synthetic</faultstring>\
                </soap:Fault></soap:Body></soap:Envelope>""".formatted(SOAP_NS, declarations, faultCode);
    }

    private static String declare(String prefix, String namespace) {
        return " xmlns:%s=\"%s\"".formatted(prefix, namespace);
    }
}
