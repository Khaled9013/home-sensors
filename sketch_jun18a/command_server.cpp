/*
 * command_server.cpp — TCP command channel on port 9500.
 *
 * Request:  [opcode][payload]
 * Reply:    [opcode | 0x80][status]     always two bytes
 *
 * IR_SEND (0x01) payload, little-endian:
 *   4 bytes  carrier frequency in Hz
 *   2 bytes  number of durations, at most IR_MAX_DURATIONS
 *   2 bytes each  the durations in microseconds, on/off starting with on
 *
 * Any other opcode gets STATUS_UNKNOWN_OP.
 *
 * Framing errors are decided here; the rest of the status codes come back from
 * the send handler.
 */

#include "command_server.h"
#include <WiFi.h>
#include <string.h>

namespace {

// Stops a slow or stalled client from blocking the command task.
constexpr uint32_t CLIENT_READ_TIMEOUT_MS = 2000;

uint16_t      s_port    = 0;
IrSendHandler s_handler = nullptr;
WiFiServer    s_server;
bool          s_started = false;

// Sized for the largest possible payload. Kept out of the task stack; only one
// client is served at a time so there is no overlap.
uint8_t  s_bodyBuf[IR_MAX_DURATIONS * 2];
uint16_t s_durations[IR_MAX_DURATIONS];

// Reads exactly `len` bytes, or gives up on disconnect or timeout. Returns how
// many bytes it actually got.
size_t readN(WiFiClient& client, uint8_t* buf, size_t len, uint32_t timeoutMs) {
  size_t got = 0;
  uint32_t deadline = millis() + timeoutMs;
  while (got < len) {
    int avail = client.available();
    if (avail > 0) {
      int n = client.read(buf + got, len - got);
      if (n > 0) {
        got += (size_t)n;
        continue;
      }
    }
    if (!client.connected()) {
      break;
    }
    if ((int32_t)(millis() - deadline) >= 0) {
      break;
    }
    delay(1);
  }
  return got;
}

void sendReply(WiFiClient& client, uint8_t opcode, uint8_t status) {
  uint8_t reply[2] = { (uint8_t)(opcode | OP_REPLY_FLAG), status };
  client.write(reply, sizeof(reply));
}

void handleIrSend(WiFiClient& client) {
  uint8_t header[6];   // frequency and count
  if (readN(client, header, sizeof(header), CLIENT_READ_TIMEOUT_MS) != sizeof(header)) {
    sendReply(client, OP_IR_SEND, IR_ERR_MALFORMED);
    return;
  }

  uint32_t freqHz;
  uint16_t count;
  memcpy(&freqHz, header + 0, sizeof(freqHz));
  memcpy(&count,  header + 4, sizeof(count));

  if (count > IR_MAX_DURATIONS) {
    // Reply now rather than read an oversized body into a fixed buffer. The
    // caller closes the connection right after, which throws the rest away.
    sendReply(client, OP_IR_SEND, IR_ERR_TOO_LONG);
    return;
  }
  if (count == 0) {
    sendReply(client, OP_IR_SEND, IR_ERR_EMPTY);
    return;
  }

  size_t bodyBytes = (size_t)count * 2;
  if (readN(client, s_bodyBuf, bodyBytes, CLIENT_READ_TIMEOUT_MS) != bodyBytes) {
    sendReply(client, OP_IR_SEND, IR_ERR_MALFORMED);
    return;
  }

  for (uint16_t i = 0; i < count; i++) {
    memcpy(&s_durations[i], s_bodyBuf + (size_t)i * 2, sizeof(uint16_t));
  }

  IrSendResult result = IR_ERR_TX_FAILED;   // no handler counts as a failure
  if (s_handler != nullptr) {
    result = s_handler(freqHz, s_durations, count);
  }
  Serial.printf("[cmd] IR_SEND freq=%lu Hz n=%u -> status=0x%02X\n",
                (unsigned long)freqHz, (unsigned)count, (unsigned)result);
  sendReply(client, OP_IR_SEND, (uint8_t)result);
}

void handleClient(WiFiClient& client) {
  uint8_t opcode;
  if (readN(client, &opcode, 1, CLIENT_READ_TIMEOUT_MS) != 1) {
    return;   // nothing arrived, so there is no opcode to answer
  }

  switch (opcode) {
    case OP_IR_SEND:
      handleIrSend(client);
      break;

    // Reserved for a future settings feature; nothing implemented yet.
    case OP_GET_IR_CONFIG:
    case OP_SET_IR_CONFIG:
    case OP_GET_GPIO_CONFIG:
    case OP_SET_GPIO_CONFIG:
      sendReply(client, opcode, STATUS_UNKNOWN_OP);
      break;

    default:
      sendReply(client, opcode, STATUS_UNKNOWN_OP);
      break;
  }
}

}  // namespace

void commandServerBegin(uint16_t port, IrSendHandler handler) {
  s_port    = port;
  s_handler = handler;
  s_started = false;   // the listener starts once WiFi is up
}

void commandServerLoop() {
  if (!WiFi.isConnected()) {
    if (s_started) {
      s_server.stop();
      s_started = false;
    }
    return;
  }

  if (!s_started) {
    s_server.begin(s_port);
    s_server.setNoDelay(true);
    s_started = true;
    Serial.printf("[cmd] TCP listening on port %u\n", (unsigned)s_port);
  }

  WiFiClient client = s_server.accept();
  if (!client) {
    return;
  }

  handleClient(client);
  client.stop();
}
