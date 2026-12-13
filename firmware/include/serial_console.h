#pragma once

#include <Arduino.h>
#include <string>
#include <vector>

namespace hw2_app {

// Thread-safe hardware diagnostic printers implemented by Sensor subsystem (main.cpp)
void printI2cBusScan(Stream& out);
void printSensorHardwareDiag(Stream& out);

// Non-blocking UART0 CLI (115200 8N1) for bench hardware verification (H1-H8)
// and NVS credential provisioning (never hardcoded in firmware).
class SerialConsole {
public:
    static SerialConsole& instance();

    void begin();
    void poll();  // Non-blocking; call periodically from low-priority loop

private:
    SerialConsole() = default;

    void dispatchCommand(const std::string& line);
    static std::vector<std::string> tokenizeQuoted(const std::string& line);

    void cmdHelp();
    void cmdProv(const std::vector<std::string>& args);
    void cmdDiag(const std::vector<std::string>& args);
    void cmdStatus();
    void cmdStats();
    void cmdTime(const std::vector<std::string>& args);
    void cmdOutbox();

    std::string rx_line_;
};

}  // namespace hw2_app
