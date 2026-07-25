/*
 * wifi_driver.h — connects to WiFi, or opens a setup page if it cannot.
 *
 * Credentials are read and written through the callbacks below instead of
 * calling the storage module, so this driver can be reused on its own.
 *
 * wifiDriverBegin() runs once at boot, then wifiDriverLoop() is called
 * repeatedly by the WiFi task. The loop never waits out the full retry gap; it
 * checks timestamps and returns straight away.
 */
#pragma once
#include "config.h"
#include <stddef.h>

enum WifiState : uint8_t {
  WIFI_BOOTING,
  WIFI_CONNECTING,
  WIFI_CONNECTED,
  WIFI_AP_PROVISIONING,   // running the setup page
  WIFI_SCANNING,          // looking for networks to list on that page
};

typedef bool (*WifiCredLoad)(char* ssidOut, size_t ssidLen, char* passOut, size_t passLen); // true if found
typedef void (*WifiCredSave)(const char* ssid, const char* password);
typedef void (*WifiCredClear)();

void wifiDriverBegin(uint16_t espId, WifiCredLoad load, WifiCredSave save, WifiCredClear clear);
void wifiDriverLoop();
WifiState wifiDriverState();
bool wifiIsConnected();
const char* wifiConnectedSsid();
