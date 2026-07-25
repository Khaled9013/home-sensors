/*
 * storage_driver.cpp — saves settings in flash using Preferences.
 *
 * Everything lives in one namespace. Each field gets its own key rather than
 * writing the struct as raw bytes, so changing a struct later cannot corrupt
 * what is already stored. Keys must be 15 characters or fewer.
 *
 * Preferences is opened and closed around each operation so no handle is ever
 * left open.
 */

#include <Preferences.h>
#include "storage_driver.h"

static const char* NVS_NAMESPACE = "acir";

// Keys.
static const char* KEY_SSID     = "ssid";
static const char* KEY_PASS     = "pass";
static const char* KEY_IR_FREQ  = "ir_freq";
static const char* KEY_IR_DUTY  = "ir_duty";
static const char* KEY_IR_PIN   = "ir_pin";
static const char* KEY_GPIO_PIN = "gpio_pin";
static const char* KEY_GPIO_FN  = "gpio_fn";
static const char* KEY_GPIO_DIR = "gpio_dir";
static const char* KEY_GPIO_FT  = "gpio_ft";

bool storageBegin() {
  // Open and close once to confirm flash storage is usable.
  Preferences prefs;
  bool ok = prefs.begin(NVS_NAMESPACE, false);
  if (ok) {
    prefs.end();
  }
  return ok;
}

bool storageLoadCredentials(char* ssidOut, size_t ssidLen, char* passOut, size_t passLen) {
  if (ssidOut != NULL && ssidLen > 0) ssidOut[0] = '\0';
  if (passOut != NULL && passLen > 0) passOut[0] = '\0';

  Preferences prefs;
  if (!prefs.begin(NVS_NAMESPACE, true /* read-only */)) {
    return false;
  }

  size_t ssidWritten = 0;
  if (ssidOut != NULL && ssidLen > 0) {
    ssidWritten = prefs.getString(KEY_SSID, ssidOut, ssidLen);
    ssidOut[ssidLen - 1] = '\0';
  }
  if (passOut != NULL && passLen > 0) {
    prefs.getString(KEY_PASS, passOut, passLen);
    passOut[passLen - 1] = '\0';
  }

  prefs.end();

  return ssidOut != NULL && ssidWritten > 0 && ssidOut[0] != '\0';
}

void storageSaveCredentials(const char* ssid, const char* password) {
  Preferences prefs;
  if (!prefs.begin(NVS_NAMESPACE, false)) {
    return;
  }
  prefs.putString(KEY_SSID, ssid != NULL ? ssid : "");
  prefs.putString(KEY_PASS, password != NULL ? password : "");
  prefs.end();
}

void storageClearCredentials() {
  Preferences prefs;
  if (!prefs.begin(NVS_NAMESPACE, false)) {
    return;
  }
  prefs.remove(KEY_SSID);
  prefs.remove(KEY_PASS);
  prefs.end();
}

void storageLoadIrConfig(IrConfig& out) {
  Preferences prefs;
  if (!prefs.begin(NVS_NAMESPACE, true /* read-only */)) {
    // Storage unavailable, so use the defaults from config.h.
    out.frequency_hz = IR_DEFAULT_FREQ_HZ;
    out.duty_percent = IR_DEFAULT_DUTY;
    out.gpio_pin     = IR_LED_GPIO;
    return;
  }
  out.frequency_hz = prefs.getUInt(KEY_IR_FREQ, IR_DEFAULT_FREQ_HZ);
  out.duty_percent = prefs.getUChar(KEY_IR_DUTY, IR_DEFAULT_DUTY);
  out.gpio_pin     = prefs.getUChar(KEY_IR_PIN, IR_LED_GPIO);
  prefs.end();
}

void storageSaveIrConfig(const IrConfig& in) {
  Preferences prefs;
  if (!prefs.begin(NVS_NAMESPACE, false)) {
    return;
  }
  prefs.putUInt(KEY_IR_FREQ, in.frequency_hz);
  prefs.putUChar(KEY_IR_DUTY, in.duty_percent);
  prefs.putUChar(KEY_IR_PIN, in.gpio_pin);
  prefs.end();
}

void storageLoadGpioConfig(GpioConfig& out) {
  Preferences prefs;
  if (!prefs.begin(NVS_NAMESPACE, true /* read-only */)) {
    // Storage unavailable, so use the defaults from config.h.
    out.pin           = IR_LED_GPIO;
    out.function       = GPIO_FN_IR_TX;
    out.direction      = GPIO_DIR_OUTPUT;
    out.function_type  = GPIO_FT_NONE;
    return;
  }
  out.pin            = prefs.getUChar(KEY_GPIO_PIN, IR_LED_GPIO);
  out.function        = prefs.getUChar(KEY_GPIO_FN, (uint8_t)GPIO_FN_IR_TX);
  out.direction       = prefs.getUChar(KEY_GPIO_DIR, (uint8_t)GPIO_DIR_OUTPUT);
  out.function_type   = prefs.getUChar(KEY_GPIO_FT, (uint8_t)GPIO_FT_NONE);
  prefs.end();
}

void storageSaveGpioConfig(const GpioConfig& in) {
  Preferences prefs;
  if (!prefs.begin(NVS_NAMESPACE, false)) {
    return;
  }
  prefs.putUChar(KEY_GPIO_PIN, in.pin);
  prefs.putUChar(KEY_GPIO_FN, in.function);
  prefs.putUChar(KEY_GPIO_DIR, in.direction);
  prefs.putUChar(KEY_GPIO_FT, in.function_type);
  prefs.end();
}
