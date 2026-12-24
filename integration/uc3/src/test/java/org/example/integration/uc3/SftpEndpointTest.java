// SPDX-License-Identifier: MPL-2.0
package org.example.integration.uc3;

import static org.junit.jupiter.api.Assertions.assertArrayEquals;

import java.nio.charset.StandardCharsets;
import org.apache.camel.component.file.remote.SftpEndpoint;
import org.apache.camel.impl.DefaultCamelContext;
import org.junit.jupiter.api.Test;

class SftpEndpointTest {

  /** The SFTP URI of application.properties takes the private key as bytes from the registry. */
  @Test
  void privateKeyComesFromRegistry() throws Exception {
    var key = "synthetic-test-key".getBytes(StandardCharsets.UTF_8);
    var uri = ApplicationPropertiesTest.load().getProperty("uc3.sftp.uri")
        .replace("uc3-sftp-receiver", "localhost");
    try (var context = new DefaultCamelContext()) {
      context.getRegistry().bind("uc3SftpPrivateKey", key);
      context.start();

      var endpoint = (SftpEndpoint) context.getEndpoint(uri);

      assertArrayEquals(key, endpoint.getConfiguration().getPrivateKey());
    }
  }
}
