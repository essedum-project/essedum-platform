package com.lfn.icip.dataset.properties;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertThrows;

import java.io.InputStream;
import java.net.InetSocketAddress;
import java.net.URI;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.security.KeyStore;

import javax.net.ssl.KeyManagerFactory;
import javax.net.ssl.SSLContext;
import javax.net.ssl.SSLPeerUnverifiedException;
import javax.net.ssl.TrustManagerFactory;

import org.apache.http.client.methods.HttpGet;
import org.apache.http.impl.client.CloseableHttpClient;
import org.junit.jupiter.api.AfterAll;
import org.junit.jupiter.api.BeforeAll;
import org.junit.jupiter.api.io.TempDir;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;

import com.sun.net.httpserver.HttpsConfigurator;
import com.sun.net.httpserver.HttpsServer;

class HttpClientUtilTest {

    @TempDir
    static Path tempDir;

    private static HttpsServer server;
    private static SSLContext sslContext;

    @BeforeAll
    static void startServer() throws Exception {
        Path keyStorePath = tempDir.resolve("localhost.p12");
        Process keytool = new ProcessBuilder(
                Path.of(System.getProperty("java.home"), "bin", "keytool").toString(),
                "-genkeypair", "-alias", "localhost", "-keyalg", "EC",
                "-dname", "CN=localhost", "-ext", "SAN=dns:localhost",
                "-validity", "2", "-storetype", "PKCS12",
                "-keystore", keyStorePath.toString(), "-storepass", "changeit", "-noprompt")
                .redirectErrorStream(true).start();
        String output = new String(keytool.getInputStream().readAllBytes(), StandardCharsets.UTF_8);
        assertEquals(0, keytool.waitFor(), output);

        KeyStore keyStore = KeyStore.getInstance("PKCS12");
        try (InputStream input = Files.newInputStream(keyStorePath)) {
            keyStore.load(input, "changeit".toCharArray());
        }
        KeyManagerFactory keyManagers = KeyManagerFactory.getInstance(KeyManagerFactory.getDefaultAlgorithm());
        keyManagers.init(keyStore, "changeit".toCharArray());
        TrustManagerFactory trustManagers = TrustManagerFactory.getInstance(TrustManagerFactory.getDefaultAlgorithm());
        trustManagers.init(keyStore);
        sslContext = SSLContext.getInstance("TLS");
        sslContext.init(keyManagers.getKeyManagers(), trustManagers.getTrustManagers(), null);

        server = HttpsServer.create(new InetSocketAddress("127.0.0.1", 0), 0);
        server.setHttpsConfigurator(new HttpsConfigurator(sslContext));
        server.createContext("/", exchange -> {
            exchange.sendResponseHeaders(200, -1);
            exchange.close();
        });
        server.start();
    }

    @AfterAll
    static void stopServer() {
        if (server != null) {
            server.stop(0);
        }
    }

    @ParameterizedTest
    @ValueSource(booleans = {false, true})
    void acceptsMatchingCertificateHostname(boolean customSslContext) throws Exception {
        URI uri = URI.create("https://localhost:" + server.getAddress().getPort() + "/");
        try (CloseableHttpClient client = createClient(uri, customSslContext);
                var response = client.execute(new HttpGet(uri))) {
            assertEquals(200, response.getStatusLine().getStatusCode());
        }
    }

    @ParameterizedTest
    @ValueSource(booleans = {false, true})
    void rejectsMismatchedCertificateHostname(boolean customSslContext) throws Exception {
        URI uri = URI.create("https://127.0.0.1:" + server.getAddress().getPort() + "/");
        try (CloseableHttpClient client = createClient(uri, customSslContext)) {
            assertThrows(SSLPeerUnverifiedException.class, () -> client.execute(new HttpGet(uri)));
        }
    }

    private CloseableHttpClient createClient(URI uri, boolean customSslContext) throws Exception {
        ProxyProperties proxy = new ProxyProperties();
        proxy.setHttpProxyConfiguration(null);
        return HttpClientUtil.getHttpClient("BearerToken", "", "", uri, proxy,
                customSslContext ? sslContext : null);
    }
}
