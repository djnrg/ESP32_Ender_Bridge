#pragma once

#include <Arduino.h>

/**
 * @brief Warstwa komunikacji USB Host z drukarka (CH340G / CDC na natywnym USB OTG).
 */
class UsbPrinterHost {
public:
    bool begin();
    void poll();

    bool isConnected() const;
    bool sendLine(const String& line);
    bool sendRaw(const char* data, size_t len);
    bool readLine(String& outLine);
    void discardPartialRxLine();
    uint32_t rxDroppedBytes() const;
    uint32_t rxTransferErrors() const;
    void printDiagnostics() const;
};
