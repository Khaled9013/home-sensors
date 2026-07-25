/*
 * sketch_jun18a.ino — main sketch.
 *
 * This file only wires things together. The actual work is in the drivers:
 *
 *   config.h          shared constants and settings
 *   storage_driver    saves WiFi credentials and settings in flash
 *   wifi_driver       connects to WiFi, or serves a setup page
 *   discovery_driver  finds the server, sends keep-alives and readings
 *   command_server    receives IR commands over TCP
 *   ir_driver         transmits IR signals
 *   dht_driver        reads the temperature/humidity sensor
 *
 * Drivers never call each other. Anything one driver needs from another is
 * passed in as a callback from here, which keeps each of them reusable.
 *
 * Board: Seeed XIAO ESP32-C6. IR LED on D3 (GPIO21), DHT11 on D9 (GPIO20).
 * Build: arduino-cli compile --fqbn esp32:esp32:XIAO_ESP32C6 sketch_jun18a
 */
#include <Arduino.h>
#include "config.h"
#include "storage_driver.h"
#include "wifi_driver.h"
#include "discovery_driver.h"
#include "command_server.h"
#include "ir_driver.h"
#include "dht_driver.h"

// ─── Callbacks that connect the drivers ───────────────────────────────────────

// command_server asks for a transmission.
static IrSendResult onIrSend(uint32_t freqHz, const uint16_t* durations, uint16_t count) {
  return irDriverSend(freqHz, durations, count);
}

// wifi_driver reads and writes credentials.
static bool onCredLoad(char* ssidOut, size_t ssidLen, char* passOut, size_t passLen) {
  return storageLoadCredentials(ssidOut, ssidLen, passOut, passLen);
}
static void onCredSave(const char* ssid, const char* password) {
  storageSaveCredentials(ssid, password);
}
static void onCredClear() {
  storageClearCredentials();
}

// discovery_driver asks for the current sensor reading. Failed readings are
// reported too, so the server can tell a broken sensor from an offline board.
static bool onClimateSample(ClimateSample& out) {
  dhtDriverLatest(out);
  return true;
}

// ─── Tasks ────────────────────────────────────────────────────────────────────
// One task per driver, each looping over its own state.
//
// The ESP32-C6 has a single core, so these use xTaskCreate. Pinning a task to
// core 1 the way the older dual-core ESP32 allowed would crash on this chip.

static void wifiTask(void*) {
  wifiDriverBegin(ESP_ID, onCredLoad, onCredSave, onCredClear);
  for (;;) {
    wifiDriverLoop();
    vTaskDelay(pdMS_TO_TICKS(20));
  }
}

static void discoveryTask(void*) {
  discoveryBegin(ESP_ID, DEVICE_TYPE, onClimateSample);
  for (;;) {
    discoveryLoop();
    vTaskDelay(pdMS_TO_TICKS(50));
  }
}

static void commandTask(void*) {
  commandServerBegin(COMMAND_TCP_PORT, onIrSend);
  for (;;) {
    commandServerLoop();
    vTaskDelay(pdMS_TO_TICKS(10));
  }
}

static void sensorTask(void*) {
  vTaskDelay(pdMS_TO_TICKS(DHT_WARMUP_MS));   // let the sensor settle after power-up
  for (;;) {
    if (dhtDriverPoll()) {
      ClimateSample s;
      dhtDriverLatest(s);
      Serial.printf("[dht] %d.%d C  %u.%u %%RH\n",
                    (int)(s.temperature_c_x10 / 10), (int)abs(s.temperature_c_x10 % 10),
                    (unsigned)(s.humidity_pct_x10 / 10), (unsigned)(s.humidity_pct_x10 % 10));
    }
    vTaskDelay(pdMS_TO_TICKS(DHT_POLL_PERIOD_MS));
  }
}

// ─── Startup ──────────────────────────────────────────────────────────────────

void setup() {
  // Do this first so the IR LED is definitely off before anything else runs.
  pinMode(IR_LED_GPIO, OUTPUT);
  digitalWrite(IR_LED_GPIO, LOW);

  Serial.begin(115200);
  delay(50);
  Serial.println(F("[boot] Home Sensors / IR Climate Node firmware"));
  Serial.printf("[boot] ESP_ID=0x%04X fw=0x%04X type=0x%02X (%s)\n",
                (unsigned)ESP_ID, (unsigned)FW_VERSION,
                (unsigned)DEVICE_TYPE, DEVICE_TYPE_NAME);
  Serial.printf("[boot] IR LED on GPIO%u, DHT11 on GPIO%u\n",
                (unsigned)IR_LED_GPIO, (unsigned)DHT_DATA_GPIO);

  // Storage first, since WiFi needs the saved credentials.
  storageBegin();

  IrConfig ir;
  storageLoadIrConfig(ir);
  if (!irDriverBegin(ir.gpio_pin, ir.frequency_hz, ir.duty_percent)) {
    Serial.println(F("[boot] WARNING: ir_driver init failed"));
  }

  if (!dhtDriverBegin(DHT_DATA_GPIO)) {
    Serial.println(F("[boot] WARNING: dht_driver init failed"));
  }

  // WiFi gets the highest priority so connecting stays responsive. A sensor
  // reading is never urgent, so that task gets the lowest.
  xTaskCreate(wifiTask,      "wifi",      8192, nullptr, 3, nullptr);
  xTaskCreate(commandTask,   "command",   8192, nullptr, 2, nullptr);
  xTaskCreate(discoveryTask, "discovery", 4096, nullptr, 2, nullptr);
  xTaskCreate(sensorTask,    "sensor",    3072, nullptr, 1, nullptr);

  Serial.println(F("[boot] tasks started"));
}

void loop() {
  // Everything happens in the tasks above.
  vTaskDelay(pdMS_TO_TICKS(1000));
}
