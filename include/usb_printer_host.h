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
    bool readLine(String& outLine);
    void printDiagnostics() const;
};
