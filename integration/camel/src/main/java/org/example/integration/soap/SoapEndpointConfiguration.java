// SPDX-License-Identifier: MPL-2.0
package org.example.integration.soap;

import java.util.HashMap;
import java.util.Map;
import java.util.Properties;
import javax.xml.namespace.QName;
import org.apache.camel.BindToRegistry;
import org.apache.camel.CamelConfiguration;
import org.apache.camel.CamelContext;
import org.apache.camel.PropertyInject;
import org.apache.camel.component.cxf.common.DataFormat;
import org.apache.camel.component.cxf.jaxws.CxfEndpoint;
import org.apache.cxf.ws.security.wss4j.DefaultCryptoCoverageChecker;
import org.apache.cxf.ws.security.wss4j.WSS4JInInterceptor;
import org.apache.wss4j.common.ConfigurationConstants;
import org.apache.wss4j.common.crypto.Merlin;
import org.apache.wss4j.dom.WSConstants;

/** Binds the SOAP endpoint of the contract mutation service and its route helpers. */
public class SoapEndpointConfiguration implements CamelConfiguration {

  private static final String NAMESPACE = "urn:demo-hogeschool:hr:contractmutatie:v1";
  private static final String WSDL = "wsdl/contractmutatie.wsdl";
  private static final String TRUSTSTORE_REF = "soapTruststore";
  private static final String TRUSTSTORE_TYPE = "PKCS12";
  private static final String SECURITY_ACTIONS =
      ConfigurationConstants.TIMESTAMP + " " + ConfigurationConstants.SIGNATURE;

  @PropertyInject("soap.address")
  private String address;

  @PropertyInject("soap.max-request-bytes")
  private int maxRequestBytes;

  @PropertyInject("soap.truststore.path")
  private String truststorePath;

  @PropertyInject("soap.truststore.password")
  private String truststorePassword;

  /**
   * Creates the CXF endpoint in {@code PAYLOAD} mode with WS-Security and the dead-letter
   * interceptor.
   *
   * @param context the Camel context that the dead-letter interceptor sends with
   * @return the endpoint for {@code cxf:bean:contractmutatieEndpoint}
   */
  @BindToRegistry("contractmutatieEndpoint")
  public CxfEndpoint contractmutatieEndpoint(CamelContext context) {
    CxfEndpoint endpoint = new CxfEndpoint();
    endpoint.setCamelContext(context);
    endpoint.setAddress(address);
    endpoint.setWsdlURL(WSDL);
    endpoint.setServiceName(new QName(NAMESPACE, "ContractmutatieService").toString());
    endpoint.setPortName(new QName(NAMESPACE, "ContractmutatiePort").toString());
    endpoint.setDataFormat(DataFormat.PAYLOAD);
    endpoint.getInInterceptors().add(new RawRequestCaptureInterceptor(maxRequestBytes));
    endpoint.getInInterceptors().add(new WSS4JInInterceptor(securitySettings()));
    endpoint.getInInterceptors().add(new DefaultCryptoCoverageChecker());
    endpoint
        .getOutFaultInterceptors()
        .add(new DeadLetterFaultInterceptor(context.createProducerTemplate()));
    return endpoint;
  }

  /**
   * Creates the processor that turns a route failure into a SOAP fault.
   *
   * @return the processor for the {@code doCatch} of the route
   */
  @BindToRegistry("routeFaultProcessor")
  public RouteFaultProcessor routeFaultProcessor() {
    return new RouteFaultProcessor();
  }

  private Map<String, Object> securitySettings() {
    Map<String, Object> settings = new HashMap<>();
    settings.put(ConfigurationConstants.ACTION, SECURITY_ACTIONS);
    settings.put(ConfigurationConstants.SIG_VER_PROP_REF_ID, TRUSTSTORE_REF);
    settings.put(TRUSTSTORE_REF, truststore());
    settings.put(ConfigurationConstants.SIG_ALGO, WSConstants.RSA_SHA256);
    settings.put(ConfigurationConstants.SIG_DIGEST_ALGO, WSConstants.SHA256);
    return settings;
  }

  private Properties truststore() {
    Properties merlin = new Properties();
    merlin.put("org.apache.wss4j.crypto.provider", Merlin.class.getName());
    merlin.put(Merlin.PREFIX + Merlin.TRUSTSTORE_FILE, truststorePath);
    merlin.put(Merlin.PREFIX + Merlin.TRUSTSTORE_PASSWORD, truststorePassword);
    merlin.put(Merlin.PREFIX + Merlin.TRUSTSTORE_TYPE, TRUSTSTORE_TYPE);
    return merlin;
  }
}
