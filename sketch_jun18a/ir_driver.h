/*
 * ir_driver.h — sends IR signals using the ESP32's RMT hardware.
 *
 * A signal is a list of durations in microseconds: how long the LED is on,
 * then off, then on, and so on, always starting with on.
 */
#pragma once
#include "config.h"

// Sets up the RMT channel. Call once from setup(). Calling it again after a
// successful start does nothing and returns true.
bool irDriverBegin(uint8_t gpio, uint32_t defaultFreqHz, uint8_t dutyPercent);

// Transmits `durations[0..count)` at the given carrier frequency and blocks
// until it is done. Returns IR_OK, or an error code with nothing sent. Only
// one transmission can run at a time (IR_ERR_BUSY).
IrSendResult irDriverSend(uint32_t freqHz, const uint16_t* durations, uint16_t count);
