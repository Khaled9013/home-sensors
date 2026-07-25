/*
 * dht_driver.h — reads the DHT11 temperature/humidity sensor.
 *
 * Talks the DHT11's single-wire protocol directly, no external library.
 * The pin is driven open-drain because the 10k pull-up is on the board.
 *
 * Call dhtDriverBegin() once at boot, then dhtDriverPoll() from the sensor
 * task. dhtDriverLatest() can be called from any task and never blocks on a
 * read in progress, so the network side always gets an answer straight away.
 */
#pragma once
#include "config.h"

// Sets up the pin. The sensor is not touched yet; it needs about a second to
// settle after power-up.
bool dhtDriverBegin(uint8_t gpio);

// Reads the sensor, retrying up to DHT_READ_RETRIES times. Returns false
// without touching the bus if called again within DHT_SAMPLE_INTERVAL_MS,
// since reading faster than that returns stale data. Returns true if a good
// reading was stored.
//
// Takes about 25 ms, of which 5 ms runs with interrupts off.
bool dhtDriverPoll();

// Copies the most recent reading. Status is CLIMATE_OK only if a good reading
// has been taken; otherwise it says why not. Always fills `out`.
void dhtDriverLatest(ClimateSample& out);

// Milliseconds since the last good reading, or UINT32_MAX if there has not
// been one yet.
uint32_t dhtDriverAgeMs();
