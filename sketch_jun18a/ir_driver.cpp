/*
 * ir_driver.cpp — IR transmitter built on the RMT peripheral.
 *
 * Durations alternate on/off starting with on. An "off" shorter than 20 us is
 * noise from the original capture, not a real gap: it is dropped and the mark
 * after it is merged into the mark before it, so the two become one burst.
 * Marks are never dropped.
 *
 * The cleaned list is packed two durations per RMT symbol and sent with
 * rmtWrite(). The carrier is applied on every send because each command can
 * carry its own frequency.
 */

#include <Arduino.h>
#include <esp32-hal-rmt.h>
#include "freertos/FreeRTOS.h"
#include "freertos/semphr.h"
#include "ir_driver.h"

static bool               s_initialized = false;
static uint8_t            s_gpio        = 0;
static uint8_t            s_dutyPercent = IR_DEFAULT_DUTY;
static SemaphoreHandle_t  s_busyMutex   = NULL;

static const uint32_t RMT_TICK_HZ = 1000000UL;   // 1 tick = 1 us

// How much channel memory to reserve. RMT streams the signal through this
// buffer, so it does not need to hold the whole thing.
//
// The ESP32-C6 has only two TX channels and does not even declare blocks 3 and
// 4, so the count has to be picked at compile time. Two blocks still buffer far
// more than the 5 ms the DHT11 read spends with interrupts off, so a reading
// cannot interrupt a transmission.
#if SOC_RMT_TX_CANDIDATES_PER_GROUP > 2
static const rmt_reserve_memsize_t RMT_BLOCKS = RMT_MEM_NUM_BLOCKS_4;
#else
static const rmt_reserve_memsize_t RMT_BLOCKS = RMT_MEM_NUM_BLOCKS_2;
#endif

// Worst case is no noise at all, so the cleaned list is the same size as the
// input. File-scope because only one send runs at a time.
static uint16_t   s_cleaned[IR_MAX_DURATIONS];
static rmt_data_t s_symbols[(IR_MAX_DURATIONS + 1) / 2];

// An RMT duration field is 15 bits. Real signals never come close; this only
// stops a bad value from wrapping around silently.
static const uint16_t RMT_MAX_DURATION_TICKS = 32767;

bool irDriverBegin(uint8_t gpio, uint32_t defaultFreqHz, uint8_t dutyPercent) {
  if (s_initialized) {
    return true;
  }

  if (s_busyMutex == NULL) {
    s_busyMutex = xSemaphoreCreateMutex();
    if (s_busyMutex == NULL) {
      return false;
    }
  }

  if (!rmtInit(gpio, RMT_TX_MODE, RMT_BLOCKS, RMT_TICK_HZ)) {
    return false;
  }

  rmtSetEOT(gpio, LOW);   // leave the LED off between transmissions

  s_gpio        = gpio;
  s_dutyPercent = dutyPercent;
  (void)defaultFreqHz;    // the frequency comes with each command instead
  s_initialized = true;
  return true;
}

// Builds the noise-free duration list in s_cleaned[] and returns its length.
// Even positions are marks, odd positions are spaces.
static uint16_t buildCleanedDurations(const uint16_t* durations, uint16_t count) {
  uint16_t cleanedCount = 0;

  s_cleaned[cleanedCount++] = durations[0];   // always a mark

  uint16_t i = 1;
  while (i < count) {
    bool isSpacePosition = (i % 2) == 1;

    if (isSpacePosition) {
      if (durations[i] < 20) {
        // Noise. Fold the mark that follows into the mark already stored.
        if ((uint32_t)i + 1 < count) {
          uint32_t merged = (uint32_t)s_cleaned[cleanedCount - 1] + durations[i + 1];
          s_cleaned[cleanedCount - 1] = (uint16_t)min(merged, (uint32_t)RMT_MAX_DURATION_TICKS);
          i += 2;
        } else {
          i += 1;   // nothing left to merge
        }
        continue;
      }
      s_cleaned[cleanedCount++] = durations[i];
      i += 1;
    } else {
      s_cleaned[cleanedCount++] = durations[i];
      i += 1;
    }
  }

  return cleanedCount;
}

IrSendResult irDriverSend(uint32_t freqHz, const uint16_t* durations, uint16_t count) {
  if (count == 0) {
    return IR_ERR_EMPTY;
  }
  if (count > IR_MAX_DURATIONS) {
    return IR_ERR_TOO_LONG;
  }
  if (freqHz < IR_FREQ_MIN_HZ || freqHz > IR_FREQ_MAX_HZ) {
    return IR_ERR_BAD_FREQ;
  }
  if (!s_initialized || durations == NULL) {
    return IR_ERR_TX_FAILED;
  }

  if (xSemaphoreTake(s_busyMutex, 0) != pdTRUE) {
    return IR_ERR_BUSY;
  }

  IrSendResult result = IR_OK;

  uint16_t cleanedCount = buildCleanedDurations(durations, count);

  // Two durations per symbol: level0 is the mark, level1 the space.
  uint16_t numSymbols = (cleanedCount + 1) / 2;
  uint64_t totalUs    = 0;

  for (uint16_t s = 0; s < numSymbols; s++) {
    uint16_t idx0 = (uint16_t)(s * 2);
    uint16_t idx1 = (uint16_t)(idx0 + 1);

    uint32_t d0 = s_cleaned[idx0];
    if (d0 > RMT_MAX_DURATION_TICKS) d0 = RMT_MAX_DURATION_TICKS;
    totalUs += d0;

    uint32_t d1 = 0;
    if (idx1 < cleanedCount) {
      d1 = s_cleaned[idx1];
      if (d1 > RMT_MAX_DURATION_TICKS) d1 = RMT_MAX_DURATION_TICKS;
      totalUs += d1;
    }

    s_symbols[s].duration0 = d0;
    s_symbols[s].level0    = 1;   // carrier on
    s_symbols[s].duration1 = d1;
    s_symbols[s].level1    = 0;   // carrier off, or the end marker if d1 is 0
  }

  // Third argument is "carrier active low", so it must be LOW for the carrier
  // to sit on the marks. Passing HIGH puts it on the gaps instead and leaves
  // the LED running between transmissions.
  float dutyFraction = (float)s_dutyPercent / 100.0f;
  if (!rmtSetCarrier(s_gpio, true, LOW, freqHz, dutyFraction)) {
    xSemaphoreGive(s_busyMutex);
    return IR_ERR_TX_FAILED;
  }

  // Wait for the whole signal plus a margin, at least one second.
  uint32_t timeoutMs = (uint32_t)(totalUs / 1000ULL) + 100;
  if (timeoutMs < 1000) timeoutMs = 1000;

  if (!rmtWrite(s_gpio, s_symbols, numSymbols, timeoutMs)) {
    result = IR_ERR_TX_FAILED;
  }

  xSemaphoreGive(s_busyMutex);
  return result;
}
