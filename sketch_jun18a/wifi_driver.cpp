/*
 * wifi_driver.cpp — WiFi connection and the setup page.
 *
 * If there are stored credentials it tries them; otherwise, or after all the
 * retries fail, it starts an access point serving a small page that lists
 * nearby networks and takes a password.
 */
#include "wifi_driver.h"
#include <WiFi.h>
#include <WebServer.h>
#include <string.h>
#include <stdio.h>

// ─── File-static state ────────────────────────────────────────────────────────
static WifiState state = WIFI_BOOTING;

static char ssid[33]     = {0};
static char password[65] = {0};

static uint16_t     g_espId = 0;
static WifiCredLoad  credLoad  = nullptr;
static WifiCredSave  credSave  = nullptr;
static WifiCredClear credClear = nullptr;

static uint8_t  attemptCount     = 0;
static uint32_t lastAttemptMs    = 0;
static bool     waitingForAttempt = false; // an attempt is in progress

static WebServer server(80);
static bool      apServerRunning = false;
static bool      apSaveRequested = false;   // set by /save, handled in the loop
static char      apSaveSsid[33]  = {0};
static char      apSavePass[65]  = {0};
static char      apSsid[16]      = {0};     // "AC-IR-XX"

// ─── Forward declarations ─────────────────────────────────────────────────────
static void enterConnecting(bool reloadCreds);
static void enterConnected();
static void enterApProvisioning();
static void leaveApProvisioning();
static void startConnectAttempt();
static bool loadCredsIntoWorkingBuffers();
static void handleRoot();
static void handleSave();
static void htmlEscapeInto(char* out, size_t outLen, const char* in);

// ─── Public API ────────────────────────────────────────────────────────────────

void wifiDriverBegin(uint16_t espId, WifiCredLoad load, WifiCredSave save, WifiCredClear clear) {
  g_espId   = espId;
  credLoad  = load;
  credSave  = save;
  credClear = clear;

  ssid[0]     = '\0';
  password[0] = '\0';
  attemptCount = 0;
  lastAttemptMs = 0;
  waitingForAttempt = false;
  apServerRunning = false;
  apSaveRequested = false;

  snprintf(apSsid, sizeof(apSsid), "%s%02X", AP_SSID_PREFIX, (unsigned)(espId & 0xFF));

  state = WIFI_BOOTING;

  if (loadCredsIntoWorkingBuffers()) {
    Serial.printf("[wifi] stored credentials found for '%s' -> connecting\n", ssid);
    attemptCount = 0;
    waitingForAttempt = false;
    state = WIFI_CONNECTING;
  } else {
    Serial.println(F("[wifi] no stored credentials -> AP provisioning"));
    enterApProvisioning();
  }
}

void wifiDriverLoop() {
  switch (state) {
    case WIFI_BOOTING:
      // wifiDriverBegin() already moved on from this state.
      break;

    case WIFI_CONNECTING: {
      if (!waitingForAttempt) {
        if (attemptCount >= WIFI_MAX_ATTEMPTS) {
          Serial.printf("[wifi] all %u attempts failed -> AP provisioning\n",
                        (unsigned)WIFI_MAX_ATTEMPTS);
          enterApProvisioning();
          break;
        }
        startConnectAttempt();
      }

      wl_status_t st = WiFi.status();
      if (st == WL_CONNECTED) {
        enterConnected();
      } else if (millis() - lastAttemptMs >= WIFI_ATTEMPT_GAP_MS) {
        // Out of time. The next pass decides whether to retry or give up.
        Serial.printf("[wifi] attempt %u/%u failed (wl_status=%d)\n",
                      (unsigned)attemptCount, (unsigned)WIFI_MAX_ATTEMPTS, (int)st);
        waitingForAttempt = false;
      }
      break;
    }

    case WIFI_CONNECTED:
      if (WiFi.status() != WL_CONNECTED) {
        Serial.println(F("[wifi] connection lost -> reconnecting"));
        enterConnecting(true /* reload creds from flash */);
      }
      break;

    case WIFI_AP_PROVISIONING:
      server.handleClient();
      if (apSaveRequested) {
        apSaveRequested = false;
        if (credSave) {
          credSave(apSaveSsid, apSavePass);
        }
        leaveApProvisioning();
        enterConnecting(true /* reload the creds we just saved */);
      }
      break;

    case WIFI_SCANNING:
      // Only ever set and cleared inside handleRoot().
      break;
  }
}

WifiState wifiDriverState() {
  return state;
}

bool wifiIsConnected() {
  return state == WIFI_CONNECTED && WiFi.status() == WL_CONNECTED;
}

const char* wifiConnectedSsid() {
  return ssid;
}

// ─── State transitions ─────────────────────────────────────────────────────────

static void startConnectAttempt() {
  IPAddress ip(STATIC_IP_OCTETS);
  IPAddress gw(STATIC_GW_OCTETS);
  IPAddress mask(STATIC_MASK_OCTETS);
  IPAddress dns(STATIC_DNS_OCTETS);
  WiFi.config(ip, gw, mask, dns);
  WiFi.begin(ssid, password);

  attemptCount++;
  lastAttemptMs = millis();
  waitingForAttempt = true;
  Serial.printf("[wifi] connect attempt %u/%u to '%s' ...\n",
                (unsigned)attemptCount, (unsigned)WIFI_MAX_ATTEMPTS, ssid);
}

// Loads stored credentials into the working buffers. True if there were any.
static bool loadCredsIntoWorkingBuffers() {
  if (!credLoad) return false;

  char loadedSsid[33] = {0};
  char loadedPass[65] = {0};
  if (!credLoad(loadedSsid, sizeof(loadedSsid), loadedPass, sizeof(loadedPass))) {
    return false;
  }
  strncpy(ssid, loadedSsid, sizeof(ssid) - 1);
  ssid[sizeof(ssid) - 1] = '\0';
  strncpy(password, loadedPass, sizeof(password) - 1);
  password[sizeof(password) - 1] = '\0';
  return true;
}

static void enterConnecting(bool reloadCreds) {
  if (reloadCreds) {
    loadCredsIntoWorkingBuffers();
  }
  attemptCount = 0;
  waitingForAttempt = false;
  state = WIFI_CONNECTING;
}

static void enterConnected() {
  // The password is safely in flash by now, so clear it from memory. The SSID
  // stays for status messages.
  memset(password, 0, sizeof(password));
  state = WIFI_CONNECTED;
  Serial.printf("[wifi] CONNECTED to '%s'  ip=%s  gw=%s  rssi=%d dBm\n",
                ssid, WiFi.localIP().toString().c_str(),
                WiFi.gatewayIP().toString().c_str(), (int)WiFi.RSSI());
}

static void enterApProvisioning() {
  WiFi.disconnect(true /* wifioff */, false);
  WiFi.mode(WIFI_AP_STA); // station side stays on so the page can scan for networks
  WiFi.softAP(apSsid);
  Serial.printf("[wifi] AP provisioning: join WiFi '%s' (open), then browse to http://%s/\n",
                apSsid, WiFi.softAPIP().toString().c_str());

  // Routes must only be added once: the web server appends to a list and never
  // removes duplicates, and we can come back here after a lost connection.
  static bool routesRegistered = false;
  if (!routesRegistered) {
    server.on("/", HTTP_GET, handleRoot);
    server.on("/save", HTTP_POST, handleSave);
    routesRegistered = true;
  }
  server.begin();
  apServerRunning = true;
  apSaveRequested = false;

  state = WIFI_AP_PROVISIONING;
}

static void leaveApProvisioning() {
  if (apServerRunning) {
    server.close();
    apServerRunning = false;
  }
  WiFi.softAPdisconnect(true);
  WiFi.mode(WIFI_STA);
}

// ─── AP provisioning HTTP handlers ─────────────────────────────────────────────

static void htmlEscapeInto(char* out, size_t outLen, const char* in) {
  size_t o = 0;
  for (size_t i = 0; in[i] != '\0' && o + 6 < outLen; i++) {
    char c = in[i];
    switch (c) {
      case '&':  memcpy(out + o, "&amp;", 5);  o += 5; break;
      case '<':  memcpy(out + o, "&lt;", 4);   o += 4; break;
      case '>':  memcpy(out + o, "&gt;", 4);   o += 4; break;
      case '"':  memcpy(out + o, "&quot;", 6); o += 6; break;
      default:   out[o++] = c; break;
    }
  }
  out[o] = '\0';
}

static void handleRoot() {
  state = WIFI_SCANNING;
  Serial.println(F("[wifi] portal: scanning networks..."));
  int n = WiFi.scanNetworks(); // takes a few seconds, but nothing else is happening
  Serial.printf("[wifi] portal: %d networks found\n", n);
  state = WIFI_AP_PROVISIONING;

  String page;
  page.reserve(2048);
  page += F("<!DOCTYPE html><html><head><meta charset='utf-8'>"
             "<title>AC-IR WiFi Setup</title></head><body>"
             "<h2>AC-IR WiFi Setup</h2>"
             "<form method='POST' action='/save'>"
             "<p>Network:</p><select name='ssid'>");

  if (n <= 0) {
    page += F("<option value=''>(no networks found)</option>");
  } else {
    // Worst case is a 32-character name where every character escapes to 6
    // bytes, so 192 plus the terminator.
    char escaped[200];
    for (int i = 0; i < n; i++) {
      htmlEscapeInto(escaped, sizeof(escaped), WiFi.SSID(i).c_str());
      page += F("<option value='");
      page += escaped;
      page += F("'>");
      page += escaped;
      page += F(" (");
      page += String(WiFi.RSSI(i));
      page += F(" dBm)</option>");
    }
  }
  WiFi.scanDelete();

  page += F("</select>"
            "<p>Password:</p><input type='password' name='password' maxlength='64'>"
            "<p><input type='submit' value='Connect'></p>"
            "</form></body></html>");

  server.send(200, "text/html", page);
}

static void handleSave() {
  String s = server.hasArg("ssid") ? server.arg("ssid") : "";
  String p = server.hasArg("password") ? server.arg("password") : "";

  strncpy(apSaveSsid, s.c_str(), sizeof(apSaveSsid) - 1);
  apSaveSsid[sizeof(apSaveSsid) - 1] = '\0';
  strncpy(apSavePass, p.c_str(), sizeof(apSavePass) - 1);
  apSavePass[sizeof(apSavePass) - 1] = '\0';

  server.send(200, "text/html",
              F("<!DOCTYPE html><html><body><p>Saved, connecting...</p></body></html>"));

  Serial.printf("[wifi] portal: credentials received for '%s'\n", apSaveSsid);

  // Save and shut the access point down on the next loop pass, not here, so we
  // are not closing the web server from inside one of its own handlers.
  apSaveRequested = true;
}
