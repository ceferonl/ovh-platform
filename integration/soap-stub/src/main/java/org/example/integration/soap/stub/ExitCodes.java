// SPDX-License-Identifier: MPL-2.0
package org.example.integration.soap.stub;

import java.io.IOException;
import java.io.StringReader;
import java.util.Optional;
import javax.xml.namespace.QName;
import javax.xml.parsers.DocumentBuilder;
import javax.xml.parsers.DocumentBuilderFactory;
import javax.xml.parsers.ParserConfigurationException;
import org.w3c.dom.Document;
import org.w3c.dom.Element;
import org.w3c.dom.Node;
import org.w3c.dom.NodeList;
import org.xml.sax.InputSource;
import org.xml.sax.SAXException;
import org.xml.sax.helpers.DefaultHandler;

/** Maps a SOAP 1.1 response to the exit code of the sender (spec section 6.3). */
public final class ExitCodes {

    public static final int CONFIRMED = 0;
    public static final int CLIENT_FAULT = 2;
    public static final int SERVER_FAULT = 3;
    public static final int TRANSPORT_ERROR = 4;

    private static final int HTTP_OK = 200;
    private static final String SOAP_NS = "http://schemas.xmlsoap.org/soap/envelope/";
    private static final QName SERVER_CODE = new QName(SOAP_NS, "Server");

    private ExitCodes() {
    }

    /**
     * Returns the exit code for a response.
     *
     * <p>HTTP 200 is a confirmation. A fault with the code {@code Server} in the SOAP 1.1 envelope
     * namespace gives {@link #SERVER_FAULT}, any other fault {@link #CLIENT_FAULT}. A response
     * without a SOAP fault gives {@link #TRANSPORT_ERROR}.
     */
    public static int forResponse(int httpStatus, String body) {
        if (httpStatus == HTTP_OK) {
            return CONFIRMED;
        }
        return faultCodeElement(body)
                .map(ExitCodes::resolve)
                .map(code -> SERVER_CODE.equals(code) ? SERVER_FAULT : CLIENT_FAULT)
                .orElse(TRANSPORT_ERROR);
    }

    /** Returns the text of the {@code faultcode} element, if the body is a SOAP 1.1 fault. */
    static Optional<String> faultCode(String body) {
        return faultCodeElement(body).map(element -> element.getTextContent().strip());
    }

    private static QName resolve(Element faultCode) {
        String text = faultCode.getTextContent().strip();
        int colon = text.indexOf(':');
        String prefix = colon < 0 ? null : text.substring(0, colon);
        String localPart = text.substring(colon + 1);
        String namespace = faultCode.lookupNamespaceURI(prefix);
        return new QName(namespace == null ? "" : namespace, localPart);
    }

    private static Optional<Element> faultCodeElement(String body) {
        return parse(body).flatMap(ExitCodes::firstFaultCode);
    }

    private static Optional<Element> firstFaultCode(Document document) {
        NodeList faults = document.getElementsByTagNameNS(SOAP_NS, "Fault");
        if (faults.getLength() == 0) {
            return Optional.empty();
        }
        for (Node child = faults.item(0).getFirstChild(); child != null; child = child.getNextSibling()) {
            if (child instanceof Element element
                    && element.getNamespaceURI() == null
                    && "faultcode".equals(element.getLocalName())) {
                return Optional.of(element);
            }
        }
        return Optional.empty();
    }

    private static Optional<Document> parse(String body) {
        try {
            DocumentBuilderFactory factory = DocumentBuilderFactory.newDefaultInstance();
            factory.setNamespaceAware(true);
            factory.setFeature("http://apache.org/xml/features/disallow-doctype-decl", true);
            DocumentBuilder builder = factory.newDocumentBuilder();
            builder.setErrorHandler(new DefaultHandler());
            return Optional.of(builder.parse(new InputSource(new StringReader(body))));
        } catch (SAXException | IOException notXml) {
            return Optional.empty();
        } catch (ParserConfigurationException err) {
            throw new IllegalStateException("JDK XML parser lacks a required feature", err);
        }
    }
}
