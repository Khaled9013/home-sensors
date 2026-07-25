/*
 * discovery_driver.h — how the board finds and talks to the server over UDP.
 *
 * Answers the server's discovery probe, then keeps sending keep-alives and
 * sensor readings to whichever server found it.
 *
 * Watches the WiFi state itself and opens/closes its socket to match, so it
 * does not depend on wifi_driver. Sensor readings arrive through the callback
 * below rather than an include, so this file works on a board with a different
 * sensor or none at all.
 */
#pragma once
#include "config.h"

// Supplies the current reading when a report is about to be sent. Return false
// to skip the report. A failed reading should still be returned with its error
// status, so the server can tell a broken sensor from an offline board.
typedef bool (*ClimateProvider)(ClimateSample& out);

// `deviceType` is announced to the server. `climateProvider` may be nullptr on
// a board with no sensor, and then no readings are ever sent.
void discoveryBegin(uint16_t espId, uint8_t deviceType, ClimateProvider climateProvider);

// Called repeatedly by the discovery task.
void discoveryLoop();

// The server's IP, or 0 if no probe has been received yet.
uint32_t discoveryServerIp();
