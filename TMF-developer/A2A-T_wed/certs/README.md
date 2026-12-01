
---

# Client Certificate Setup Guide

This folder contains your credentials for accessing **agent-fabric.boyle-rc.org**. 
Your access is secured via Mutual TLS (mTLS), which requires your browser or application to present a valid certificate.

### Contents of this Bundle:
*   `[NAME].cert.pem`: Your public client certificate.
*   `[NAME].key.pem`: Your private key (**Keep this secret!**).
*   `[NAME].p12`: A password-protected (blank at the moment) bundle (Cert + Key + CA) for easy import.
*   `ca-chain.cert.pem`: The Certificate Authority chain to trust the server.

---

## 💻 Web Browsers (Desktop)

### Windows (Chrome & Edge)
1.  Locate the file `[NAME].p12`.
2.  Double-click it to open the **Certificate Import Wizard**.
3.  Store Location: **Current User** -> Next.
4.  Confirm file path -> Next.
5.  **Enter the password** provided with this bundle.
6.  Select **"Automatically select the certificate store"** -> Next -> Finish.
7.  Restart your browser and go to: [https://agent-fabric.boyle-rc.org/](https://agent-fabric.boyle-rc.org/)

### macOS (Chrome & Safari)
1.  Double-click `[NAME].p12`.
2.  **Keychain Access** will open. Select the **login** keychain and click **Add**.
3.  Enter the certificate password.
4.  **Important:** Double-click `ca-chain.cert.pem`, expand the **Trust** section, and set "When using this certificate" to **Always Trust**.
5.  Restart your browser and go to: [https://agent-fabric.boyle-rc.org/](https://agent-fabric.boyle-rc.org/)

### Linux (Chrome & Firefox)
*   **Chrome:** 
    1. Go to `Settings` -> `Privacy and Security` -> `Security` -> `Manage Certificates`.
    2. Import `[NAME].p12` under the **Your Certificates** tab.
*   **Firefox:**
    1. Go to `Settings` -> `Privacy and Security`.
    2. Scroll to **Certificates** -> `View Certificates`.
    3. Tab **Your Certificates** -> `Import` -> Select `[NAME].p12`.
    4. Tab **Authorities** -> `Import` -> Select `ca-chain.cert.pem` -> Check **"Trust this CA to identify websites"**.

---

## 🛠 Command Line & Development

### Curl
To test the API health check, use the individual PEM files:

```bash
curl -v https://agent-fabric-api.boyle-rc.org/rest/v1/health \
  --cert [NAME].cert.pem \
  --key [NAME].key.pem \
  --cacert ca-chain.cert.pem
```

### Python (Requests)
To use this in a Python script, you can provide the certificate and key as a tuple.

```python
import requests

url = "https://agent-fabric-api.boyle-rc.org/rest/v1/health"

# Path to your files
cert_bundle = ('[NAME].cert.pem', '[NAME].key.pem')
ca_chain = 'ca-chain.cert.pem'

try:
    response = requests.get(url, cert=cert_bundle, verify=ca_chain)
    print(f"Status: {response.status_code}")
    print(response.json())
except Exception as e:
    print(f"Connection Failed: {e}")
```

---

## ⚠️ Troubleshooting
*   **400 Bad Request:** This usually means the browser didn't send the certificate. Restart the browser or clear the "SSL State" in your OS settings.
*   **Untrusted Connection:** Ensure you have imported/trusted the `ca-chain.cert.pem` file.
*   **Certificate Selector:** When prompted by the browser, ensure you select the certificate named `[NAME]`.

