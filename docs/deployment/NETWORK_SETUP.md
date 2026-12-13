# HW-2 Network Setup Guide

---

## 1. Offline Habitat Wi-Fi Access Point Configuration

Because critical spaceflight habitats cannot rely on WAN/internet access, deploy a dedicated local 2.4 GHz WPA2-PSK (or WPA2/WPA3 transitional) Wi-Fi network:

* **Radio Band:** **2.4 GHz (`802.11b/g/n`, 20 MHz channel 1, 6, or 11)** is mandatory—the `ESP32-WROOM-32` does not support 5 GHz Wi-Fi.
* **Static Base Station IP:** Assign a static DHCP reservation to the Base Computer (e.g., `192.168.50.10`) so wearables and mobile devices never lose the broker/API endpoint across router restarts.
* **Client Isolation:** Disable *AP Client Isolation* if the Astronaut Mobile App accesses the Base Computer directly over Wi-Fi; keep untrusted guest networks on a separate VLAN.
* **Local NTP Time Server (Recommended):** If the habitat router or Base Computer runs an NTP daemon (Windows `W32Time` or Linux `chrony` serving `192.168.50.10`), wearables synchronize `DS3231` UTC automatically at boot. When no NTP server is reachable, wearables fall back seamlessly to `DS3231` hardware RTC (`time_src = "rtc"`) and base-station `down/time` sync frames.

---

## 2. Firewall Rules on the Base Station

Allow inbound traffic **only from the local habitat subnet** (`192.168.50.0/24`):

| Port | Protocol | Direction | Purpose |
|---|---|---|---|
| `1883` | TCP | Inbound (LAN) | Mosquitto MQTT telemetry & downlink control (cleartext LAN) |
| `8883` | TCP | Inbound (LAN) | Mosquitto MQTTS (TLS-encrypted production deployment) |
| `8000` | TCP | Inbound (LAN) | FastAPI REST, WebSocket (`/api/v1/ws`), audio streaming, HTTP telemetry fallback |
| `5173` / `8080` | TCP | Inbound (LAN) | Mission Control Dashboard |
| `5174` / `8081` | TCP | Inbound (LAN) | Astronaut Mobile PWA |

Block inbound external access to PostgreSQL (`5432`), Qdrant (`6333`), and Ollama (`11434`)—bind those three services exclusively to `127.0.0.1` or internal Docker bridge networks.

### Windows Defender Firewall Example (PowerShell Administrator)
```powershell
New-NetFirewallRule -DisplayName "HW2-BaseAPI-LAN" -Direction Inbound -Protocol TCP -LocalPort 8000 -RemoteAddress 192.168.50.0/24 -Action Allow
New-NetFirewallRule -DisplayName "HW2-Mosquitto-LAN" -Direction Inbound -Protocol TCP -LocalPort 1883,8883 -RemoteAddress 192.168.50.0/24 -Action Allow
```

---

## 3. CORS & Mobile LAN Connectivity

1. **CORS Origins (`.env`):** Add the Base Station's LAN IP origins to `CORS_ORIGINS`:
   ```ini
   CORS_ORIGINS=http://localhost:5173,http://localhost:5174,http://192.168.50.10:5173,http://192.168.50.10:5174,http://192.168.50.10:8080,http://192.168.50.10:8081,capacitor://localhost,http://localhost
   ```
2. **Android / Browser Microphone & PWA Secure Contexts:**
   * Browsers require a **Secure Context (`HTTPS` or `localhost`)** for `navigator.mediaDevices.getUserMedia` (voice assistant recording) and Service Worker registration on remote LAN IPs.
   * For LAN mobile deployment, either:
     1. Place Nginx / Caddy in front of `:8000`, `:8080`, and `:8081` using a local habitat CA certificate installed on crew tablets (recommended for production security), **or**
     2. Package the mobile app as a native Android APK via Capacitor (`npx cap sync android`), where the embedded WebView runs on a secure local origin (`https://localhost` / `capacitor://localhost`) and talks to the LAN base URL configured on the app's **Settings** screen.

---

## 4. Enabling TLS on MQTT (`8883`) and HTTPS

1. Run `infra/mosquitto/generate_tls_certs.sh` (or OpenSSL commands documented in `docs/deployment/SECURITY.md`) to generate a local Habitat Root CA (`ca.crt`), server certificate (`server.crt`/`server.key`), and enable the `8883` TLS listener in `mosquitto.conf`.
2. Flash the Habitat Root CA PEM into firmware configuration (`MQTT_TLS` build option) and switch `prov mqtt <BASE_HOST_IP> 8883`.
3. Verify connectivity across all transports with:
   ```powershell
   python scripts/test_connections.py
   ```
