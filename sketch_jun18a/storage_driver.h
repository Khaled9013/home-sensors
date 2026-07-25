#pragma once
#include "config.h"
#include <stddef.h>

// Settings kept in flash. Call storageBegin() once from setup() before
// anything else here.
bool storageBegin();

// WiFi credentials. The load call fills both buffers and returns true only if
// a non-empty network name was stored.
bool storageLoadCredentials(char* ssidOut, size_t ssidLen, char* passOut, size_t passLen);
void storageSaveCredentials(const char* ssid, const char* password);
void storageClearCredentials();

// IR and GPIO settings. Loading falls back to the defaults in config.h.
void storageLoadIrConfig(IrConfig& out);
void storageSaveIrConfig(const IrConfig& in);
void storageLoadGpioConfig(GpioConfig& out);
void storageSaveGpioConfig(const GpioConfig& in);
