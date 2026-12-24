package com.lfn.icip.training.rest;

import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;

import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.http.HttpHeaders;
import org.springframework.http.HttpStatus;
import org.springframework.http.MediaType;
import org.springframework.stereotype.Component;

import com.lfn.icip.training.service.TrainingRunService.LogStream;

import jakarta.servlet.http.HttpServletResponse;

/**
 * Pipes an open executor log stream to the HTTP response as chunked {@code text/plain}, flushing after every read
 * so lines reach the browser as the trainer writes them.
 * <p>
 * It writes on the request thread (no async dispatch), so the usual security filters, request scope and error
 * handling apply unchanged and no MVC async timeout or executor needs configuring. The caller must already have
 * opened the stream: whatever can fail with a status code (404, 429, 503) fails before this is called and still
 * produces a normal error response. Once the first byte is committed the status is final, so later problems end the
 * stream quietly and the client's reconnect logic takes over.
 */
@Component
public class LogStreamResponder {

	private static final Logger log = LoggerFactory.getLogger(LogStreamResponder.class);
	private static final int BUFFER_SIZE = 8192;

	/** Tells the client which attempt it is reading (the default is the latest). */
	public static final String ATTEMPT_HEADER = "X-Log-Attempt";

	/** Streams the body to the response and always closes it. Never throws for a client that went away. */
	public void write(LogStream stream, HttpServletResponse response) {
		try (stream) {
			response.setStatus(HttpStatus.OK.value());
			response.setContentType(MediaType.TEXT_PLAIN_VALUE + ";charset=UTF-8");
			// no-transform keeps Tomcat's gzip (enabled in some profiles) from holding output back; X-Accel-Buffering
			// does the same for nginx.
			response.setHeader(HttpHeaders.CACHE_CONTROL, "no-cache, no-transform");
			response.setHeader("X-Accel-Buffering", "no");
			response.setHeader(ATTEMPT_HEADER, String.valueOf(stream.attemptNo()));
			// Commit the headers now so the client knows the stream is live even before the first log line.
			response.flushBuffer();
			pump(stream.runId(), stream.body(), response.getOutputStream());
		} catch (IOException e) {
			// Headers could not be sent, or closing failed: the client is gone.
			log.debug("Log stream for run {} ended: {}", stream.runId(), e.getClass().getSimpleName());
		} catch (RuntimeException e) {
			// The response may already be committed, so an error body is not possible; record it and stop.
			log.error("Log stream for run {} failed", stream.runId(), e);
		}
	}

	private static void pump(String runId, InputStream body, OutputStream out) {
		byte[] buffer = new byte[BUFFER_SIZE];
		while (true) {
			int n;
			try {
				n = body.read(buffer);
			} catch (IOException e) {
				// Executor side: connection reset or a read timeout on a non-followed read.
				log.warn("Log stream for run {} interrupted by the executor: {}", runId, e.getClass().getSimpleName());
				return;
			}
			if (n < 0) {
				return;
			}
			try {
				out.write(buffer, 0, n);
				out.flush();
			} catch (IOException e) {
				// Browser side: tab closed, request aborted, or the proxy dropped the connection.
				log.debug("Log stream for run {} closed by the client", runId);
				return;
			}
		}
	}
}
