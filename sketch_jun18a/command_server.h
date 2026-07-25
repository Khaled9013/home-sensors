/*
 * command_server.h — TCP server that receives IR commands from the webapp.
 */
#pragma once
#include "config.h"

// Does the actual transmitting. Passed in by the main sketch so this module
// never has to include the IR driver.
typedef IrSendResult (*IrSendHandler)(uint32_t freqHz, const uint16_t* durations, uint16_t count);

// Stores the port and handler. Does not touch the network yet, since WiFi may
// not be up during setup(). Call once from setup().
void commandServerBegin(uint16_t port, IrSendHandler handler);

// Called repeatedly by the command task. Starts and stops the listener to
// follow the WiFi state, and serves at most one connection per call.
void commandServerLoop();
