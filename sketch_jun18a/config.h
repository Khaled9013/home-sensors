/*
 * config.h — all shared constants for the firmware.
 *
 * Pins, ports, magic numbers, enums and the stored config structs live here so
 * every driver can include this one file without depending on another driver.
 *
 * The network values are a fixed contract with the server. Changing a port,
 * magic number or enum value here means changing server/app/config.py too.
 * All multi-byte values on the wire are little-endian.
 *
 * Board: Seeed XIAO ESP32-C6 (FQBN esp32:esp32:XIAO_ESP32C6). Pinout is in
 * sketch_jun18a/README.md.
 */
#pragma once

#include <Arduino.h>

// ─── Identity ─────────────────────────────────────────────────────────────────

// One ID per physical board, set here before flashing: 0x0001, 0x0002, ...
#ifndef ESP_ID
#define ESP_ID 0x0001
#endif

#ifndef FW_VERSION
#define FW_VERSION 0x0003
#endif

// What this board is. Sent in the discovery reply and every climate report so
// the server knows what it is talking to. Keep in sync with DEVICE_TYPES in
// server/app/config.py.
enum DeviceType : uint8_t {
  DEV_TYPE_UNKNOWN         = 0x00,  // old firmware that never announced a type
  DEV_TYPE_IR_CLIMATE_NODE = 0x53,  // IR remote + temperature/humidity sensor
};

#ifndef DEVICE_TYPE
#define DEVICE_TYPE DEV_TYPE_IR_CLIMATE_NODE
#endif
static const char DEVICE_TYPE_NAME[] = "IR Climate Node";

// ─── Pins ─────────────────────────────────────────────────────────────────────

// IR LED on XIAO pin D3 (GPIO21), through a 470R resistor into a 2N2222.
// Active high: pin high = LED on. D3/D9 are the board's own constants.
#if defined(D3)
static const uint8_t  IR_LED_GPIO        = D3;      // GPIO21
#else
static const uint8_t  IR_LED_GPIO        = 21;
#endif
static const uint32_t IR_DEFAULT_FREQ_HZ = 38000;   // carrier; each command can override it
// Carrier duty in percent. 50 gives the strongest signal the receiver can see;
// moving away from 50 in either direction weakens it.
static const uint8_t  IR_DEFAULT_DUTY    = 50;

// DHT11 data line on XIAO pin D9 (GPIO20). The board already has a 10k pull-up,
// so the pin is driven open-drain and the internal pull-up stays off.
#if defined(D9)
static const uint8_t  DHT_DATA_GPIO      = D9;      // GPIO20
#else
static const uint8_t  DHT_DATA_GPIO      = 20;
#endif

// ─── Network ──────────────────────────────────────────────────────────────────

static const uint16_t DISCOVERY_UDP_PORT = 9800;    // discovery, keep-alive, climate
static const uint16_t COMMAND_TCP_PORT   = 9500;    // IR commands

// Packet identifiers. Bytes in brackets are what appears on the wire.
static const uint16_t MAGIC_PROBE     = 0xB325;     // server -> broadcast        (25 B3)
static const uint16_t MAGIC_REPLY     = 0xC253;     // ESP -> server, "here I am" (53 C2)
static const uint16_t MAGIC_KEEPALIVE = 0x03A5;     // ESP -> server, "alive"     (A5 03)
static const uint16_t MAGIC_CLIMATE   = 0xD35A;     // ESP -> server, reading     (5A D3)

static const uint32_t KEEPALIVE_INTERVAL_MS = 3UL * 60UL * 1000UL;  // every 3 min
static const uint32_t CLIMATE_INTERVAL_MS   = 60UL * 1000UL;        // every 60 s

// WiFi: try stored credentials 10 times, 30 s apart, then open a setup AP
// named "AC-IR-XX" (XX = low byte of ESP_ID in hex).
static const uint8_t  WIFI_MAX_ATTEMPTS   = 10;
static const uint32_t WIFI_ATTEMPT_GAP_MS = 30UL * 1000UL;
static const char     AP_SSID_PREFIX[]    = "AC-IR-";

// Fixed address for now; DHCP is a later job. Your network must be 192.168.1.x.
#define STATIC_IP_OCTETS   192, 168, 1, 200
#define STATIC_GW_OCTETS   192, 168, 1, 1
#define STATIC_MASK_OCTETS 255, 255, 255, 0
#define STATIC_DNS_OCTETS  192, 168, 1, 1

// ─── TCP commands ─────────────────────────────────────────────────────────────
// Request is [opcode][payload], reply is always [opcode | 0x80][status].
// Only 0x01 is implemented; 0x02-0x05 are reserved so the protocol can grow.
enum CommandOpcode : uint8_t {
  OP_IR_SEND         = 0x01,
  OP_GET_IR_CONFIG   = 0x02,  // reserved
  OP_SET_IR_CONFIG   = 0x03,  // reserved
  OP_GET_GPIO_CONFIG = 0x04,  // reserved
  OP_SET_GPIO_CONFIG = 0x05,  // reserved
};
static const uint8_t OP_REPLY_FLAG     = 0x80;
static const uint8_t STATUS_UNKNOWN_OP = 0xFF;

static const uint16_t IR_MAX_DURATIONS = 512;    // most durations one command may carry
static const uint32_t IR_FREQ_MIN_HZ   = 20000;
static const uint32_t IR_FREQ_MAX_HZ   = 60000;

// Result of an IR_SEND. Must match IrSendResult in the server's protocol.py.
// IR_OK means the signal left the LED, not that the AC obeyed it.
enum IrSendResult : uint8_t {
  IR_OK            = 0x00,  // transmitted
  IR_ERR_MALFORMED = 0x01,  // packet was truncated
  IR_ERR_TOO_LONG  = 0x02,  // more than IR_MAX_DURATIONS durations
  IR_ERR_EMPTY     = 0x03,  // no durations
  IR_ERR_BAD_FREQ  = 0x04,  // carrier outside 20-60 kHz
  IR_ERR_BUSY      = 0x05,  // already transmitting
  IR_ERR_TX_FAILED = 0x06,  // hardware error
};

// ─── Climate sensor ───────────────────────────────────────────────────────────

// Sent with every reading. A failed read is still reported, so the server can
// tell a broken sensor apart from a device that has gone offline.
// Must match ClimateStatus in the server's protocol.py.
enum ClimateStatus : uint8_t {
  CLIMATE_OK           = 0x00,  // readings are good
  CLIMATE_NO_DATA      = 0x01,  // nothing read yet
  CLIMATE_ERR_TIMEOUT  = 0x02,  // sensor did not answer
  CLIMATE_ERR_CHECKSUM = 0x03,  // data arrived corrupted
  CLIMATE_ERR_NO_INIT  = 0x04,  // driver was never started
};

// Values are x10 so a future 0.1-degree sensor fits without changing the packet.
// The DHT11 itself only reports whole degrees and whole percent.
struct ClimateSample {
  int16_t  temperature_c_x10;  // 235 = 23.5 C
  uint16_t humidity_pct_x10;   // 461 = 46.1 %
  uint8_t  status;             // ClimateStatus
};

static const uint32_t DHT_SAMPLE_INTERVAL_MS = 2000;   // minimum gap between reads
static const uint8_t  DHT_READ_RETRIES       = 2;      // retries after a failed read
static const uint32_t DHT_WARMUP_MS          = 1200;   // settling time after power-up
static const uint32_t DHT_POLL_PERIOD_MS     = 10000;  // how often the sensor task reads

// ─── GPIO config (reserved, not implemented) ──────────────────────────────────
// Kept so the server contract can grow into configurable pins later.
enum GpioFunction : uint8_t {
  GPIO_FN_NONE = 0,
  GPIO_FN_ADC,
  GPIO_FN_PWM,
  GPIO_FN_UART,
  GPIO_FN_DIGITAL_IN,
  GPIO_FN_DIGITAL_OUT,
  GPIO_FN_IR_TX,
  GPIO_FN_IR_RX,
};

enum GpioDirection : uint8_t {
  GPIO_DIR_INPUT  = 0,
  GPIO_DIR_OUTPUT = 1,
};

enum GpioFunctionType : uint8_t {
  GPIO_FT_NONE = 0,
  GPIO_FT_DIVISION,
  GPIO_FT_MULTIPLICATION,
  GPIO_FT_ADDITION,
  GPIO_FT_INTEGRATION,
  GPIO_FT_SUM,
};

// ─── Stored settings ──────────────────────────────────────────────────────────
// Working copies in RAM. storage_driver saves each field separately in NVS,
// so the field order here does not matter.

struct DeviceInfo {
  uint16_t version;
  uint16_t id;
  uint8_t  device_type;
  char     ssid[33];
  char     password[65];   // kept in flash only, cleared from RAM once connected
  uint64_t uptime_ms;
  uint32_t server_ip;      // learned from the last discovery probe
};

struct IrConfig {
  uint32_t frequency_hz;
  uint8_t  duty_percent;
  uint8_t  gpio_pin;
};

struct GpioConfig {
  uint8_t  pin;
  uint8_t  function;
  uint8_t  direction;
  uint8_t  function_type;
};
