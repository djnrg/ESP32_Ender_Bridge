#pragma once

#include <Arduino.h>
#include "marlin_bridge.h"

/**
 * @brief Serwer HTTP emulujacy minimalne OctoPrint REST API dla OrcaSlicer oraz HTTP OTA.
 */
class OctoPrintApiServer {
public:
    bool begin(MarlinBridge* bridge, uint16_t port = 80, bool littleFsReady = false);
    void update();

    bool isOtaInProgress() const;
    bool isHttpOtaInProgress() const;
    bool tryBeginExternalOta();
    void endExternalOta();
};
