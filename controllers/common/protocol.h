// FogSim TCP API constants shared by docs/tests (protocol framing is implemented
// in portal/gateway.py and user/api/{c_api,sim_api,py_api}).
#pragma once

#include <cstddef>
#include <cstdint>

namespace fogsim {
namespace proto {

constexpr uint16_t kProtoVersion = 1;
constexpr size_t kFrameHeaderSize = 8;   // type u8, rsv[3], payload_len u32
constexpr size_t kFbHeaderSize = 24;     // seq..bytes (packed; capture_ns at 12)
constexpr size_t kImuPayloadSize = 32;
constexpr uint32_t kMaxPayloadBytes = 4u * 1024u * 1024u;
constexpr size_t kMaxTokenLen = 64;

constexpr uint8_t kTypeHello = 0x00;
constexpr uint8_t kTypeHelloOk = 0x00;
constexpr uint8_t kTypeSetServo = 0x01;
constexpr uint8_t kTypeSetMotorSpeed = 0x02;
constexpr uint8_t kTypeGetFb = 0x10;
constexpr uint8_t kTypeGetImu = 0x11;
constexpr uint8_t kTypeGetTelemetry = 0x14;
constexpr uint8_t kTypeFb = 0x81;
constexpr uint8_t kTypeImu = 0x82;
constexpr uint8_t kTypeTelemetry = 0x83;
constexpr uint8_t kTypeError = 0x8F;

constexpr uint8_t kFmtRgb888 = 0;
constexpr uint8_t kFmtJpeg = 1;

struct ErrorCode {
  static constexpr int kBase = -1000;
  static constexpr int kBadSession = -1001;
  static constexpr int kBadVersion = -1002;
  static constexpr int kNotReady = -1003;
  static constexpr int kBusy = -1004;
  static constexpr int kNoFrame = -1005;
  static constexpr int kBadLen = -1006;
  static constexpr int kBadState = -1007;
  static constexpr int kUnknownType = -1008;
};

}  // namespace proto
}  // namespace fogsim
