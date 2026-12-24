// SPDX-License-Identifier: MPL-2.0
package org.example.integration.soap;

import java.io.ByteArrayInputStream;
import java.io.IOException;
import java.io.InputStream;
import org.apache.cxf.binding.soap.Soap11;
import org.apache.cxf.binding.soap.SoapFault;
import org.apache.cxf.interceptor.AttachmentInInterceptor;
import org.apache.cxf.interceptor.Fault;
import org.apache.cxf.message.Message;
import org.apache.cxf.phase.AbstractPhaseInterceptor;
import org.apache.cxf.phase.Phase;

/**
 * Keeps the raw request bytes on the CXF exchange and rejects a request above the size limit.
 *
 * <p>Reads at most the limit plus one byte, so a large request never fills the heap. Runs before
 * {@link AttachmentInInterceptor}, so it sees the raw stream.
 */
public final class RawRequestCaptureInterceptor extends AbstractPhaseInterceptor<Message> {

  /** Exchange key of the raw request bytes. */
  public static final String RAW_REQUEST =
      RawRequestCaptureInterceptor.class.getName() + ".RAW_REQUEST";

  private final int maxRequestBytes;

  /**
   * Creates the interceptor.
   *
   * @param maxRequestBytes the largest accepted request in bytes
   */
  public RawRequestCaptureInterceptor(int maxRequestBytes) {
    super(Phase.RECEIVE);
    addBefore(AttachmentInInterceptor.class.getName());
    this.maxRequestBytes = maxRequestBytes;
  }

  /**
   * Replaces the request stream with the captured bytes.
   *
   * @throws SoapFault a {@code Client} fault with a {@link MessageTooLargeException} as cause when
   *     the request exceeds the limit, or with the {@link IOException} when it cannot be read
   */
  @Override
  public void handleMessage(Message message) throws Fault {
    InputStream in = message.getContent(InputStream.class);
    if (in == null) {
      return;
    }
    byte[] request;
    try {
      request = in.readNBytes(maxRequestBytes + 1);
    } catch (IOException err) {
      throw new SoapFault("Request cannot be read", err, Soap11.getInstance().getSender());
    }
    message.getExchange().put(RAW_REQUEST, request);
    if (request.length > maxRequestBytes) {
      MessageTooLargeException tooLarge = new MessageTooLargeException(maxRequestBytes);
      throw new SoapFault(tooLarge.getMessage(), tooLarge, Soap11.getInstance().getSender());
    }
    message.setContent(InputStream.class, new ByteArrayInputStream(request));
  }
}
