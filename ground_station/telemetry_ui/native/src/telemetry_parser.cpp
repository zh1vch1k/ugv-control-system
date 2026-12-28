#include "ugv_core_abi.h"

#include <algorithm>
#include <charconv>
#include <cmath>
#include <cstring>
#include <string_view>

namespace {

constexpr double kPi = 3.14159265358979323846;
constexpr double kRadToDeg = 180.0 / kPi;
constexpr double kDegToRad = kPi / 180.0;
constexpr double kEarthRadiusM = 6371000.0;

inline bool isSpace(char c) noexcept {
  return c == ' ' || c == '\t' || c == '\r' || c == '\n';
}

inline std::string_view trimView(std::string_view sv) noexcept {
  while (!sv.empty() && isSpace(sv.front())) sv.remove_prefix(1);
  while (!sv.empty() && isSpace(sv.back())) sv.remove_suffix(1);
  return sv;
}

inline void copyStr(char* dst, size_t cap, std::string_view sv) noexcept {
  if (cap == 0) return;
  const size_t n = std::min(cap - 1, sv.size());
  if (n > 0) std::memcpy(dst, sv.data(), n);
  dst[n] = '\0';
}

inline bool parseInt32(std::string_view sv, int32_t& out) noexcept {
  sv = trimView(sv);
  if (sv.empty()) return false;
  if (sv.front() == '+') sv.remove_prefix(1);
  int32_t val = 0;
  const auto res = std::from_chars(sv.data(), sv.data() + sv.size(), val);
  if (res.ec != std::errc{} || res.ptr != sv.data() + sv.size()) return false;
  out = val;
  return true;
}

/* Locale-independent, zero-allocation fast decimal parser ([-+]?digits(.digits)?) */
inline bool parseDoubleFast(std::string_view sv, double& out) noexcept {
  sv = trimView(sv);
  if (sv.empty()) return false;
  size_t i = 0;
  bool neg = false;
  if (sv[i] == '-') {
    neg = true;
    ++i;
  } else if (sv[i] == '+') {
    ++i;
  }
  if (i >= sv.size()) return false;

  double acc = 0.0;
  bool anyDigit = false;
  while (i < sv.size() && sv[i] >= '0' && sv[i] <= '9') {
    acc = acc * 10.0 + static_cast<double>(sv[i] - '0');
    anyDigit = true;
    ++i;
  }
  if (i < sv.size() && sv[i] == '.') {
    ++i;
    double scale = 0.1;
    while (i < sv.size() && sv[i] >= '0' && sv[i] <= '9') {
      acc += static_cast<double>(sv[i] - '0') * scale;
      scale *= 0.1;
      anyDigit = true;
      ++i;
    }
  }
  if (!anyDigit || i != sv.size()) return false;
  out = neg ? -acc : acc;
  return true;
}

inline int hexVal(char c) noexcept {
  if (c >= '0' && c <= '9') return c - '0';
  if (c >= 'A' && c <= 'F') return c - 'A' + 10;
  if (c >= 'a' && c <= 'f') return c - 'a' + 10;
  return -1;
}

inline double roundN(double v, double factor) noexcept {
  return std::round(v * factor) / factor;
}

/* Parse next whitespace-separated token from cursor */
inline std::string_view nextToken(std::string_view& cur) noexcept {
  while (!cur.empty() && isSpace(cur.front())) cur.remove_prefix(1);
  if (cur.empty()) return {};
  size_t pos = 0;
  while (pos < cur.size() && !isSpace(cur[pos])) ++pos;
  std::string_view tok = cur.substr(0, pos);
  cur.remove_prefix(pos);
  return tok;
}

/* Parse "KEY:VALUE" or "KEY: VALUE" pair */
inline bool matchKeyVal(std::string_view& cur, std::string_view key, std::string_view& valOut) noexcept {
  std::string_view saved = cur;
  std::string_view tok = nextToken(cur);
  if (tok.size() < key.size() || tok.substr(0, key.size()) != key) {
    cur = saved;
    return false;
  }
  if (tok.size() > key.size()) {
    valOut = tok.substr(key.size());
    return true;
  }
  valOut = nextToken(cur);
  if (valOut.empty()) {
    cur = saved;
    return false;
  }
  return true;
}

inline bool nmeaToDecimal(std::string_view coord, std::string_view hemi, double& out) noexcept {
  const size_t dot = coord.find('.');
  if (dot == std::string_view::npos || dot <= 2) return false;
  const size_t degLen = dot - 2;
  int32_t deg = 0;
  double mins = 0.0;
  if (!parseInt32(coord.substr(0, degLen), deg)) return false;
  if (!parseDoubleFast(coord.substr(degLen), mins)) return false;
  double dec = static_cast<double>(deg) + mins / 60.0;
  if (!hemi.empty() && (hemi[0] == 'S' || hemi[0] == 'W')) dec = -dec;
  out = roundN(dec, 1000000.0);
  return true;
}

inline size_t splitCsv(std::string_view body, std::string_view* parts, size_t maxParts) noexcept {
  size_t count = 0;
  size_t start = 0;
  while (count < maxParts) {
    const size_t comma = body.find(',', start);
    if (comma == std::string_view::npos) {
      parts[count++] = body.substr(start);
      break;
    }
    parts[count++] = body.substr(start, comma - start);
    start = comma + 1;
  }
  return count;
}

void parseNmeaBody(std::string_view line, UgvParsedLine* out) noexcept {
  const size_t star = line.find('*');
  std::string_view body = (star == std::string_view::npos) ? line : line.substr(0, star);
  std::string_view parts[16];
  const size_t n = splitCsv(body, parts, 16);
  if (n < 2) return;

  std::string_view head = parts[0];
  std::string_view kind = (head.size() >= 6) ? head.substr(3) : (head.size() > 1 ? head.substr(1) : std::string_view{});

  if (kind == "RMC" && n >= 9) {
    out->gps_kind = UGV_GPS_RMC;
    if (parts[1].size() >= 6) {
      out->gps_utc[0] = parts[1][0];
      out->gps_utc[1] = parts[1][1];
      out->gps_utc[2] = ':';
      out->gps_utc[3] = parts[1][2];
      out->gps_utc[4] = parts[1][3];
      out->gps_utc[5] = ':';
      out->gps_utc[6] = parts[1][4];
      out->gps_utc[7] = parts[1][5];
      out->gps_utc[8] = '\0';
    }
    out->gps_fix = parts[2].empty() ? 'V' : parts[2][0];
    if (out->gps_fix == 'A') {
      double lat = 0.0, lon = 0.0;
      if (nmeaToDecimal(parts[3], parts[4], lat) && nmeaToDecimal(parts[5], parts[6], lon)) {
        out->has_latlon = 1;
        out->lat = lat;
        out->lon = lon;
      }
      double knots = 0.0;
      if (parts[7].empty() || parseDoubleFast(parts[7], knots)) {
        out->has_speed = 1;
        out->speed_kmh = roundN(knots * 1.852, 100.0);
      }
      double cog = 0.0;
      if (parts[8].empty() || parseDoubleFast(parts[8], cog)) {
        out->has_course = 1;
        out->course_deg = roundN(cog, 10.0);
      }
    }
  } else if (kind == "GGA" && n >= 10) {
    out->gps_kind = UGV_GPS_GGA;
    int32_t fixQ = 0;
    if (!parts[6].empty() && !parseInt32(parts[6], fixQ)) return;
    out->gps_fix = (fixQ > 0) ? 'A' : 'V';
    int32_t sats = 0;
    if (parts[7].empty() || parseInt32(parts[7], sats)) {
      out->has_sats = 1;
      out->satellites = sats;
    }
    if (fixQ > 0) {
      double lat = 0.0, lon = 0.0;
      if (nmeaToDecimal(parts[2], parts[3], lat) && nmeaToDecimal(parts[4], parts[5], lon)) {
        out->has_latlon = 1;
        out->lat = lat;
        out->lon = lon;
      }
      double alt = 0.0;
      if (!parts[9].empty() && parseDoubleFast(parts[9], alt)) {
        out->has_alt = 1;
        out->altitude_m = roundN(alt, 10.0);
      }
    }
  }
}

void parsePostImuDetail(std::string_view detail, UgvParsedLine* out) noexcept {
  const size_t fPos = detail.find("Found at 0x");
  if (fPos == std::string_view::npos) return;
  const size_t addrStart = fPos + 9;
  const size_t comma = detail.find(',', addrStart);
  if (comma == std::string_view::npos) return;
  const size_t idPos = detail.find("ID=0x", comma);
  if (idPos == std::string_view::npos) return;
  const size_t pipePos = detail.find('|', idPos);
  if (pipePos == std::string_view::npos) return;

  std::string_view addr = trimView(detail.substr(addrStart, comma - addrStart));
  std::string_view id = trimView(detail.substr(idPos + 3, pipePos - (idPos + 3)));
  std::string_view rest = detail.substr(pipePos + 1);

  std::string_view vx, vy, vz;
  int32_t ax = 0, ay = 0, az = 0;
  if (matchKeyVal(rest, "X:", vx) && matchKeyVal(rest, "Y:", vy) && matchKeyVal(rest, "Z:", vz) &&
      parseInt32(vx, ax) && parseInt32(vy, ay) && parseInt32(vz, az)) {
    copyStr(out->chip_addr, sizeof(out->chip_addr), addr);
    copyStr(out->chip_id, sizeof(out->chip_id), id);
    out->has_accel = 1;
    out->ax = ax;
    out->ay = ay;
    out->az = az;
    ugv_compute_roll_pitch(ax, ay, az, &out->roll_deg, &out->pitch_deg);
  }
}

}  // namespace

extern "C" {

UGV_API const char* ugv_core_version(void) {
  return "ugv_gcs_core 1.0.0 (C++20 -O3 LTO)";
}

UGV_API void ugv_compute_roll_pitch(int32_t x, int32_t y, int32_t z, double* out_roll, double* out_pitch) {
  if (x == 0 && y == 0 && z == 0) {
    if (out_roll) *out_roll = 0.0;
    if (out_pitch) *out_pitch = 0.0;
    return;
  }
  const double dx = static_cast<double>(x);
  const double dy = static_cast<double>(y);
  const double dz = static_cast<double>(z);
  const double roll = std::atan2(dy, dz) * kRadToDeg;
  const double pitch = std::atan2(-dx, std::hypot(dy, dz)) * kRadToDeg;
  if (out_roll) *out_roll = roundN(roll, 10.0);
  if (out_pitch) *out_pitch = roundN(pitch, 10.0);
}

UGV_API void ugv_distance_bearing(double lat1, double lon1, double lat2, double lon2,
                                  double* out_dist_m, double* out_brg_deg) {
  const double phi1 = lat1 * kDegToRad;
  const double phi2 = lat2 * kDegToRad;
  const double dPhi = (lat2 - lat1) * kDegToRad;
  const double dLam = (lon2 - lon1) * kDegToRad;

  const double sPhi = std::sin(dPhi * 0.5);
  const double sLam = std::sin(dLam * 0.5);
  const double cPhi1 = std::cos(phi1);
  const double cPhi2 = std::cos(phi2);

  double a = sPhi * sPhi + cPhi1 * cPhi2 * sLam * sLam;
  a = std::clamp(a, 0.0, 1.0);
  const double dist = 2.0 * kEarthRadiusM * std::atan2(std::sqrt(a), std::sqrt(1.0 - a));

  const double y = std::sin(dLam) * cPhi2;
  const double x = cPhi1 * std::sin(phi2) - std::sin(phi1) * cPhi2 * std::cos(dLam);
  double brg = std::fmod(std::atan2(y, x) * kRadToDeg + 360.0, 360.0);
  if (brg < 0.0) brg += 360.0;

  if (out_dist_m) *out_dist_m = dist;
  if (out_brg_deg) *out_brg_deg = brg;
}

UGV_API double ugv_wrap_angle_deg(double angle) {
  double r = std::fmod(angle + 180.0, 360.0);
  if (r < 0.0) r += 360.0;
  return r - 180.0;
}

UGV_API int32_t ugv_verify_nmea_checksum(const char* line, size_t len) {
  if (!line || len == 0) return 0;
  std::string_view sv(line, len);
  const size_t star = sv.find('*');
  if (star == std::string_view::npos) return 1;
  if (star + 2 >= sv.size()) return 0;
  const int hi = hexVal(sv[star + 1]);
  const int lo = hexVal(sv[star + 2]);
  if (hi < 0 || lo < 0) return 0;
  const uint8_t expected = static_cast<uint8_t>((hi << 4) | lo);
  uint8_t calc = 0;
  for (size_t i = 1; i < star; ++i) {
    calc ^= static_cast<uint8_t>(sv[i]);
  }
  return (calc == expected) ? 1 : 0;
}

UGV_API int32_t ugv_parse_line(const char* raw, size_t raw_len, UgvParsedLine* out) {
  if (!out) return 0;
  std::memset(out, 0, sizeof(UgvParsedLine));
  out->tag = UGV_TAG_BIN;

  if (!raw || raw_len == 0) return 1;

  /* Single-pass printable ASCII extraction directly into out->cleaned */
  size_t w = 0;
  for (size_t i = 0; i < raw_len && w + 1 < sizeof(out->cleaned); ++i) {
    const unsigned char ch = static_cast<unsigned char>(raw[i]);
    if (ch >= 32 && ch <= 126) {
      out->cleaned[w++] = static_cast<char>(ch);
    }
  }
  while (w > 0 && isSpace(out->cleaned[w - 1])) --w;
  size_t start = 0;
  while (start < w && isSpace(out->cleaned[start])) ++start;
  if (start > 0 && w > start) {
    std::memmove(out->cleaned, out->cleaned + start, w - start);
  }
  const size_t len = (w > start) ? (w - start) : 0;
  out->cleaned[len] = '\0';

  if (len == 0) {
    out->tag = UGV_TAG_BIN;
    return 1;
  }

  std::string_view line(out->cleaned, len);

  if (line.size() > 8 && line.substr(0, 8) == "[ALERT] ") {
    out->tag = UGV_TAG_ALERT;
    return 1;
  }
  if (line.size() > 10 && line.substr(0, 10) == "[MISSION] ") {
    out->tag = UGV_TAG_MISSION;
    return 1;
  }
  if (line.front() == '{' && line.back() == '}') {
    out->tag = UGV_TAG_JSON;
    return 1;
  }

  /* [RADIO] RSSI:... SNR:... [LAT:...ms] [FSM:...] [LOSS:...%] [SEQ:...] */
  if (line.size() > 8 && line.substr(0, 8) == "[RADIO] ") {
    std::string_view cur = line.substr(8);
    std::string_view vRssi, vSnr;
    double rssi = 0.0, snr = 0.0;
    if (matchKeyVal(cur, "RSSI:", vRssi) && matchKeyVal(cur, "SNR:", vSnr) &&
        parseDoubleFast(vRssi, rssi) && parseDoubleFast(vSnr, snr)) {
      out->tag = UGV_TAG_RADIO;
      out->has_radio = 1;
      out->rssi_dbm = rssi;
      out->snr_db = snr;
      std::string_view val;
      if (matchKeyVal(cur, "LAT:", val)) {
        if (val.size() >= 2 && val.substr(val.size() - 2) == "ms") {
          val.remove_suffix(2);
          double lat = 0.0;
          if (parseDoubleFast(val, lat)) {
            out->has_latency = 1;
            out->latency_ms = lat;
          }
        }
      }
      if (matchKeyVal(cur, "FSM:", val)) {
        copyStr(out->fsm, sizeof(out->fsm), val);
      }
      if (matchKeyVal(cur, "LOSS:", val)) {
        if (!val.empty() && val.back() == '%') {
          val.remove_suffix(1);
          double loss = 0.0;
          if (parseDoubleFast(val, loss)) {
            out->has_loss = 1;
            out->packet_loss_pct = loss;
          }
        }
      }
      if (matchKeyVal(cur, "SEQ:", val)) {
        int32_t seq = 0;
        if (parseInt32(val, seq)) {
          out->has_seq = 1;
          out->seq_num = seq;
        }
      }
      return 1;
    }
  }

  /* [ENC] L:... R:... ODO:... [STALL:0|1] */
  if (line.size() > 6 && line.substr(0, 6) == "[ENC] ") {
    std::string_view cur = line.substr(6);
    std::string_view vL, vR, vOdo, vStall;
    double lk = 0.0, rk = 0.0, odo = 0.0;
    if (matchKeyVal(cur, "L:", vL) && matchKeyVal(cur, "R:", vR) && matchKeyVal(cur, "ODO:", vOdo) &&
        parseDoubleFast(vL, lk) && parseDoubleFast(vR, rk) && parseDoubleFast(vOdo, odo)) {
      out->tag = UGV_TAG_ENC;
      out->has_enc = 1;
      out->left_kmh = roundN(lk, 10.0);
      out->right_kmh = roundN(rk, 10.0);
      out->odometer_m = roundN(odo, 10.0);
      if (matchKeyVal(cur, "STALL:", vStall) && vStall.size() == 1 && (vStall[0] == '0' || vStall[0] == '1')) {
        out->has_stall = 1;
        out->stalled = (vStall[0] == '1') ? 1 : 0;
      }
      return 1;
    }
  }

  /* [ OK ] / [FAIL] / [WARN] Name: Detail */
  if (line.size() > 7 && line[0] == '[' && line[5] == ']' &&
      (line.substr(1, 4) == " OK " || line.substr(1, 4) == "FAIL" || line.substr(1, 4) == "WARN")) {
    std::string_view rest = trimView(line.substr(6));
    const size_t colon = rest.find(':');
    if (colon != std::string_view::npos && colon > 0) {
      out->tag = UGV_TAG_POST;
      copyStr(out->post_level, sizeof(out->post_level), trimView(line.substr(1, 4)));
      copyStr(out->post_name, sizeof(out->post_name), trimView(rest.substr(0, colon)));
      std::string_view detail = trimView(rest.substr(colon + 1));
      copyStr(out->post_detail, sizeof(out->post_detail), detail);
      parsePostImuDetail(detail, out);
      return 1;
    }
  }

  /* STATUS: >>> ... <<< */
  if (line.size() > 14 && line.substr(0, 7) == "STATUS:") {
    const size_t g = line.find(">>>");
    const size_t l = line.rfind("<<<");
    if (g != std::string_view::npos && l != std::string_view::npos && l > g + 3) {
      out->tag = UGV_TAG_POST;
      out->is_post_status = 1;
      copyStr(out->post_detail, sizeof(out->post_detail), trimView(line.substr(g + 3, l - (g + 3))));
      return 1;
    }
  }

  /* [ACCEL] X:... Y:... Z:... */
  if (line.size() > 8 && line.substr(0, 8) == "[ACCEL] ") {
    std::string_view cur = line.substr(8);
    std::string_view vx, vy, vz;
    int32_t ax = 0, ay = 0, az = 0;
    if (matchKeyVal(cur, "X:", vx) && matchKeyVal(cur, "Y:", vy) && matchKeyVal(cur, "Z:", vz) &&
        parseInt32(vx, ax) && parseInt32(vy, ay) && parseInt32(vz, az)) {
      out->tag = UGV_TAG_ACCEL;
      out->has_accel = 1;
      out->ax = ax;
      out->ay = ay;
      out->az = az;
      ugv_compute_roll_pitch(ax, ay, az, &out->roll_deg, &out->pitch_deg);
      return 1;
    }
  }

  /* [RADAR] Packet rx <N> bytes */
  if (line.size() > 18 && line.substr(0, 18) == "[RADAR] Packet rx ") {
    std::string_view cur = line.substr(18);
    std::string_view nTok = nextToken(cur);
    std::string_view bTok = nextToken(cur);
    int32_t bytes = 0;
    if (bTok == "bytes" && parseInt32(nTok, bytes)) {
      out->tag = UGV_TAG_RADAR;
      out->has_radar = 1;
      out->radar_bytes = bytes;
      return 1;
    }
  }

  /* [GPS] UART4 baud changed to <N> */
  if (line.size() > 28 && line.substr(0, 28) == "[GPS] UART4 baud changed to ") {
    int32_t baud = 0;
    if (parseInt32(line.substr(28), baud)) {
      out->tag = UGV_TAG_GPS;
      out->gps_kind = UGV_GPS_BAUD;
      out->gps_baud = baud;
      return 1;
    }
  }

  /* [CMD] ... */
  if (line.size() > 6 && line.substr(0, 6) == "[CMD] ") {
    out->tag = UGV_TAG_CMD;
    return 1;
  }

  /* NMEA sentence $...*XX */
  if (line.front() == '$' && ugv_verify_nmea_checksum(line.data(), line.size())) {
    out->tag = UGV_TAG_GPS;
    parseNmeaBody(line, out);
    return 1;
  }

  out->tag = UGV_TAG_INFO;
  return 1;
}

}  // extern "C"
