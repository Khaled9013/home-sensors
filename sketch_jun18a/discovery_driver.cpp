/*
 * discovery_driver.cpp — UDP discovery, keep-alive and climate reports.
 *
 * Packets (all numbers little-endian, see config.h):
 *   in   probe     2 bytes   [MAGIC_PROBE]
 *   out  reply     5 bytes   [MAGIC_REPLY][ESP_ID][device type]
 *   out  keepalive 8 bytes   [MAGIC_KEEPALIVE][ESP_ID][uptime seconds]
 *   out  climate  10 bytes   [MAGIC_CLIMATE][ESP_ID][device type][status]
 *                            [temperature x10][humidity x10]
 */
#include "discovery_driver.h"
#include <WiFi.h>
#include <WiFiUdp.h>
#include <esp_timer.h>
#include <string.h>

static WiFiUDP  udp;
static bool     udpActive = false;
static uint16_t g_espId = 0;
static uint8_t  g_deviceType = DEV_TYPE_UNKNOWN;
static ClimateProvider g_climateProvider = nullptr;
static uint32_t serverIp = 0;   // 0 until a probe arrives

static int64_t lastKeepaliveUs = 0;
static int64_t lastClimateUs   = 0;

static const size_t RX_BUF_LEN = 32;   // the probe is 2 bytes, this is spare room

static void sendKeepAlive();
static void sendClimateReport();
static void handleIncomingPacket(int packetSize);

void discoveryBegin(uint16_t espId, uint8_t deviceType, ClimateProvider climateProvider) {
  g_espId           = espId;
  g_deviceType      = deviceType;
  g_climateProvider = climateProvider;
  serverIp  = 0;
  udpActive = false;
  lastKeepaliveUs = esp_timer_get_time();
  lastClimateUs   = lastKeepaliveUs;
}

void discoveryLoop() {
  if (!WiFi.isConnected()) {
    if (udpActive) {
      Serial.println(F("[disc] WiFi down -> UDP stopped"));
      udp.stop();
      udpActive = false;
    }
    return;
  }

  if (!udpActive) {
    udp.begin(DISCOVERY_UDP_PORT);
    udpActive = true;
    Serial.printf("[disc] UDP listening on port %u (waiting for server probe)\n",
                  (unsigned)DISCOVERY_UDP_PORT);
  }

  int packetSize = udp.parsePacket();
  if (packetSize >= 2) {
    handleIncomingPacket(packetSize);
  }

  if (serverIp != 0) {
    int64_t nowUs = esp_timer_get_time();

    if (nowUs - lastKeepaliveUs >= (int64_t)KEEPALIVE_INTERVAL_MS * 1000LL) {
      sendKeepAlive();
      lastKeepaliveUs = nowUs;
    }

    if (nowUs - lastClimateUs >= (int64_t)CLIMATE_INTERVAL_MS * 1000LL) {
      sendClimateReport();
      lastClimateUs = nowUs;
    }
  }
}

uint32_t discoveryServerIp() {
  return serverIp;
}

static void handleIncomingPacket(int packetSize) {
  uint8_t buf[RX_BUF_LEN];
  int toRead = packetSize < (int)sizeof(buf) ? packetSize : (int)sizeof(buf);
  int len = udp.read(buf, toRead);
  if (len < 2) return;

  uint16_t magic;
  memcpy(&magic, buf, sizeof(magic));
  if (magic != MAGIC_PROBE) return;

  IPAddress remoteIp   = udp.remoteIP();
  uint16_t  remotePort = udp.remotePort();

  // Remember where the probe came from; a newer server replaces the old one.
  serverIp = (uint32_t)remoteIp;

  uint8_t reply[5];
  uint16_t replyMagic = MAGIC_REPLY;
  uint16_t espId = g_espId;
  memcpy(reply + 0, &replyMagic, sizeof(replyMagic));
  memcpy(reply + 2, &espId, sizeof(espId));
  reply[4] = g_deviceType;

  udp.beginPacket(remoteIp, remotePort);
  udp.write(reply, sizeof(reply));
  udp.endPacket();
  Serial.printf("[disc] probe from %s:%u -> reply sent (id=0x%04X type=0x%02X)\n",
                remoteIp.toString().c_str(), (unsigned)remotePort,
                (unsigned)g_espId, (unsigned)g_deviceType);

  // Send one of each right away so a fresh scan fills the dashboard at once
  // instead of after a full interval.
  int64_t nowUs = esp_timer_get_time();
  sendKeepAlive();
  lastKeepaliveUs = nowUs;
  sendClimateReport();
  lastClimateUs = nowUs;
}

static void sendKeepAlive() {
  if (serverIp == 0) return;

  int64_t  uptimeMs  = esp_timer_get_time() / 1000;
  uint32_t uptimeSec = (uint32_t)(uptimeMs / 1000);

  uint8_t buf[8];
  uint16_t magic = MAGIC_KEEPALIVE;
  uint16_t espId = g_espId;
  memcpy(buf + 0, &magic, sizeof(magic));
  memcpy(buf + 2, &espId, sizeof(espId));
  memcpy(buf + 4, &uptimeSec, sizeof(uptimeSec));

  IPAddress ip(serverIp);
  udp.beginPacket(ip, DISCOVERY_UDP_PORT);
  udp.write(buf, sizeof(buf));
  udp.endPacket();
  Serial.printf("[disc] keep-alive -> %s (uptime=%lus)\n",
                ip.toString().c_str(), (unsigned long)uptimeSec);
}

static void sendClimateReport() {
  if (serverIp == 0 || g_climateProvider == nullptr) return;

  ClimateSample sample = { 0, 0, CLIMATE_NO_DATA };
  if (!g_climateProvider(sample)) return;

  uint8_t buf[10];
  uint16_t magic = MAGIC_CLIMATE;
  uint16_t espId = g_espId;
  memcpy(buf + 0, &magic, sizeof(magic));
  memcpy(buf + 2, &espId, sizeof(espId));
  buf[4] = g_deviceType;
  buf[5] = sample.status;
  memcpy(buf + 6, &sample.temperature_c_x10, sizeof(sample.temperature_c_x10));
  memcpy(buf + 8, &sample.humidity_pct_x10,  sizeof(sample.humidity_pct_x10));

  IPAddress ip(serverIp);
  udp.beginPacket(ip, DISCOVERY_UDP_PORT);
  udp.write(buf, sizeof(buf));
  udp.endPacket();
  Serial.printf("[disc] climate -> %s (status=%u temp=%d.%d C hum=%u.%u %%)\n",
                ip.toString().c_str(), (unsigned)sample.status,
                (int)(sample.temperature_c_x10 / 10), (int)abs(sample.temperature_c_x10 % 10),
                (unsigned)(sample.humidity_pct_x10 / 10), (unsigned)(sample.humidity_pct_x10 % 10));
}
