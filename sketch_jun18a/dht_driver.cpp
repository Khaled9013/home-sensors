/*
 * dht_driver.cpp — DHT11 reader.
 *
 * How the sensor talks:
 *   1. We pull the line low for at least 18 ms, then let go.
 *   2. It answers with 80 us low, then 80 us high.
 *   3. It sends 40 bits. Each bit is 50 us low, then a high pulse whose length
 *      is the value: short (~27 us) = 0, long (~70 us) = 1.
 *   4. The 5 bytes are humidity, humidity decimal, temperature, temperature
 *      decimal, checksum. The checksum is the sum of the first four.
 *
 * The 18 ms start pulse uses vTaskDelay so other tasks keep running. Only the
 * 5 ms of bit reading runs with interrupts off, because a WiFi interrupt in the
 * middle of timing a 27-vs-70 us pulse would misread the bit.
 */

#include <Arduino.h>
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "dht_driver.h"

static bool     s_initialized   = false;
static uint8_t  s_gpio          = 0;
static uint32_t s_lastAttemptMs = 0;
static uint32_t s_lastOkMs      = 0;
static bool     s_haveOk        = false;

static ClimateSample s_latest = { 0, 0, CLIMATE_NO_DATA };

// Protects the bit reading (interrupts off) and copies of s_latest.
static portMUX_TYPE s_mux = portMUX_INITIALIZER_UNLOCKED;

static const uint32_t START_PULSE_MS   = 20;   // sensor needs at least 18
static const uint32_t EDGE_TIMEOUT_US  = 200;  // longest wait for any one edge
static const uint32_t BIT_ONE_MIN_US   = 45;   // longer high pulse than this = 1
static const uint16_t HUMIDITY_MAX_X10 = 1000; // 100.0 %, anything above is nonsense

// Waits for the pin to reach `level`, up to `timeoutUs`. Stores how long the
// wait took, which is how a bit's high pulse gets measured.
static inline bool waitForLevel(uint8_t pin, int level, uint32_t timeoutUs, uint32_t* elapsedUs) {
  uint32_t start = micros();
  for (;;) {
    if (digitalRead(pin) == level) {
      if (elapsedUs != NULL) *elapsedUs = micros() - start;
      return true;
    }
    if ((uint32_t)(micros() - start) >= timeoutUs) {
      return false;
    }
  }
}

bool dhtDriverBegin(uint8_t gpio) {
  s_gpio = gpio;

  // Open-drain keeps the input working, so one pin setting both drives the
  // start pulse low and reads the reply. Writing high releases the line.
  pinMode(s_gpio, OUTPUT_OPEN_DRAIN);
  digitalWrite(s_gpio, HIGH);

  // Backdate the clock so the first poll is allowed through immediately. The
  // warm-up wait is the sensor task's job; this only spaces out reads.
  s_lastAttemptMs = millis() - DHT_SAMPLE_INTERVAL_MS;
  s_haveOk        = false;
  s_latest.temperature_c_x10 = 0;
  s_latest.humidity_pct_x10  = 0;
  s_latest.status            = CLIMATE_NO_DATA;
  s_initialized   = true;
  return true;
}

// One read attempt. Returns a ClimateStatus; on CLIMATE_OK it fills *out.
static uint8_t readOnce(ClimateSample* out) {
  uint8_t bytes[5] = { 0, 0, 0, 0, 0 };

  digitalWrite(s_gpio, LOW);
  vTaskDelay(pdMS_TO_TICKS(START_PULSE_MS));

  bool ok = true;
  portENTER_CRITICAL(&s_mux);

  // Release inside the critical section, otherwise this task could be paused
  // in between and miss the start of the reply.
  digitalWrite(s_gpio, HIGH);

  // Wait for the line to rise first. Looking for low straight away would match
  // our own start pulse still rising, and every edge after that would be off
  // by one.
  if (!waitForLevel(s_gpio, HIGH, EDGE_TIMEOUT_US, NULL)) ok = false;
  if (ok && !waitForLevel(s_gpio, LOW,  EDGE_TIMEOUT_US, NULL)) ok = false;  // reply low
  if (ok && !waitForLevel(s_gpio, HIGH, EDGE_TIMEOUT_US, NULL)) ok = false;  // reply high
  if (ok && !waitForLevel(s_gpio, LOW,  EDGE_TIMEOUT_US, NULL)) ok = false;  // first bit starts

  if (ok) {
    for (uint8_t i = 0; i < 40; i++) {
      uint32_t highUs = 0;
      if (!waitForLevel(s_gpio, HIGH, EDGE_TIMEOUT_US, NULL)) { ok = false; break; }
      if (!waitForLevel(s_gpio, LOW, EDGE_TIMEOUT_US, &highUs)) { ok = false; break; }

      bytes[i / 8] <<= 1;
      if (highUs > BIT_ONE_MIN_US) {
        bytes[i / 8] |= 1;
      }
    }
  }

  portEXIT_CRITICAL(&s_mux);

  if (!ok) {
    return CLIMATE_ERR_TIMEOUT;
  }

  uint8_t sum = (uint8_t)(bytes[0] + bytes[1] + bytes[2] + bytes[3]);
  if (sum != bytes[4]) {
    return CLIMATE_ERR_CHECKSUM;
  }

  uint16_t humX10 = (uint16_t)bytes[0] * 10 + (uint16_t)(bytes[1] % 10);

  // Bit 7 of the decimal byte marks a below-zero reading on sensors that
  // support it; the value is then -1 minus the whole part.
  int16_t tempX10 = (int16_t)bytes[2] * 10;
  if (bytes[3] & 0x80) {
    tempX10 = (int16_t)(-10 - tempX10);
  }
  tempX10 = (int16_t)(tempX10 + (int16_t)(bytes[3] & 0x0F));

  // An all-zero frame (nothing connected) also adds up to a valid checksum, so
  // reject readings the sensor cannot actually produce. Its range is 20-90 %.
  if (humX10 == 0 || humX10 > HUMIDITY_MAX_X10) {
    return CLIMATE_ERR_CHECKSUM;
  }

  out->temperature_c_x10 = tempX10;
  out->humidity_pct_x10  = humX10;
  out->status            = CLIMATE_OK;
  return CLIMATE_OK;
}

bool dhtDriverPoll() {
  if (!s_initialized) {
    portENTER_CRITICAL(&s_mux);
    s_latest.status = CLIMATE_ERR_NO_INIT;
    portEXIT_CRITICAL(&s_mux);
    return false;
  }

  uint32_t now = millis();
  if ((uint32_t)(now - s_lastAttemptMs) < DHT_SAMPLE_INTERVAL_MS) {
    return false;  // too soon, the sensor would repeat the last frame
  }

  ClimateSample sample = { 0, 0, CLIMATE_NO_DATA };
  uint8_t status = CLIMATE_ERR_TIMEOUT;

  for (uint8_t attempt = 0; attempt <= DHT_READ_RETRIES; attempt++) {
    if (attempt > 0) {
      // A failed read leaves the sensor mid-frame, so give it time to idle.
      vTaskDelay(pdMS_TO_TICKS(DHT_SAMPLE_INTERVAL_MS));
    }
    status = readOnce(&sample);
    if (status == CLIMATE_OK) break;
  }

  s_lastAttemptMs = millis();

  portENTER_CRITICAL(&s_mux);
  if (status == CLIMATE_OK) {
    s_latest   = sample;
    s_haveOk   = true;
    s_lastOkMs = s_lastAttemptMs;
  } else {
    // Keep the last good values but record why they stopped updating.
    s_latest.status = status;
  }
  portEXIT_CRITICAL(&s_mux);

  return status == CLIMATE_OK;
}

void dhtDriverLatest(ClimateSample& out) {
  portENTER_CRITICAL(&s_mux);
  out = s_latest;
  portEXIT_CRITICAL(&s_mux);
}

uint32_t dhtDriverAgeMs() {
  bool     haveOk;
  uint32_t lastOk;
  portENTER_CRITICAL(&s_mux);
  haveOk = s_haveOk;
  lastOk = s_lastOkMs;
  portEXIT_CRITICAL(&s_mux);

  if (!haveOk) return UINT32_MAX;
  return (uint32_t)(millis() - lastOk);
}
