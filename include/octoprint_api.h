#pragma once

#include <Arduino.h>
#include "marlin_bridge.h"

/**
 * @brief Serwer HTTP emulujacy minimalne OctoPrint REST API dla OrcaSlicer.
 */
class OctoPrintApiServer {
public:
    bool begin(MarlinBridge* bridge, uint16_t port = 80);
};
