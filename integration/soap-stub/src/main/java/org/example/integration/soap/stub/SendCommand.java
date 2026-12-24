// SPDX-License-Identifier: MPL-2.0
package org.example.integration.soap.stub;

import java.io.IOException;
import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.nio.charset.StandardCharsets;
import java.security.GeneralSecurityException;
import java.time.Duration;
import java.time.Instant;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;

/**
 * Command line entry point: {@code send <case>}.
 *
 * <p>Writes {@code bericht_id=<uuid>} to stdout, then one line {@code status=<http-status> fault=<faultcode|->}
 * per request. Exits with the highest exit code of {@link ExitCodes}, or {@value #SETUP_ERROR} on a usage,
 * settings or keystore error.
 */
public final class SendCommand {

    static final int SETUP_ERROR = 1;

    private static final Logger LOG = LoggerFactory.getLogger(SendCommand.class);
    private static final Duration TIMEOUT = Duration.ofSeconds(30);
    private static final String USAGE = "usage: send <case>";

    private SendCommand() {
    }

    /** Runs the command and exits the JVM with its exit code. */
    public static void main(String[] args) {
        System.exit(run(args, System.getenv()));
    }

    private static int run(String[] args, Map<String, String> env) {
        if (args.length != 2 || !"send".equals(args[0])) {
            LOG.error(USAGE);
            return SETUP_ERROR;
        }
        UUID berichtId = UUID.randomUUID();
        SenderSettings settings;
        List<byte[]> requests;
        try {
            SendCase sendCase = SendCase.parse(args[1]);
            settings = SenderSettings.fromEnv(env);
            requests = new RequestFactory(settings).build(sendCase, berichtId, Instant.now());
        } catch (IllegalArgumentException | IOException | GeneralSecurityException err) {
            LOG.error("cannot build the request: {}", err.getMessage());
            return SETUP_ERROR;
        }

        System.out.println("bericht_id=" + berichtId);
        int exitCode = ExitCodes.CONFIRMED;
        try (HttpClient client = HttpClient.newBuilder()
                .version(HttpClient.Version.HTTP_1_1)
                .connectTimeout(TIMEOUT)
                .build()) {
            for (byte[] request : requests) {
                exitCode = Math.max(exitCode, send(client, settings.endpoint(), request, berichtId));
            }
        }
        return exitCode;
    }

    private static int send(HttpClient client, URI endpoint, byte[] request, UUID berichtId) {
        HttpRequest httpRequest = HttpRequest.newBuilder(endpoint)
                .timeout(TIMEOUT)
                .header("Content-Type", "text/xml; charset=utf-8")
                .header("SOAPAction", "\"\"")
                .POST(HttpRequest.BodyPublishers.ofByteArray(request))
                .build();
        try {
            HttpResponse<String> response =
                    client.send(httpRequest, HttpResponse.BodyHandlers.ofString(StandardCharsets.UTF_8));
            String faultCode = ExitCodes.faultCode(response.body()).orElse("-");
            System.out.println("status=" + response.statusCode() + " fault=" + faultCode);
            return ExitCodes.forResponse(response.statusCode(), response.body());
        } catch (IOException err) {
            LOG.warn("no SOAP response for bericht_id={}: {}", berichtId, err.toString());
        } catch (InterruptedException err) {
            Thread.currentThread().interrupt();
            LOG.warn("interrupted while sending bericht_id={}", berichtId);
        }
        System.out.println("status=- fault=-");
        return ExitCodes.TRANSPORT_ERROR;
    }
}
