#pragma once
// P02/P03: 1초 묶음 구조체, 고정 크기 보관함, JSON 직렬화, 서버 응답 분류.
// Arduino 헤더를 쓰지 않는 순수 C++ (PC 시험 가능).

#include <stdint.h>
#include <stddef.h>
#include <string.h>
#include <ctype.h>

#include "config.h"
#include "gait.h"

enum ClockMode : uint8_t {
    CLOCK_UPTIME = 0,
    CLOCK_NTP = 1,
};

struct PackedSample {
    uint16_t t_ms;       // 묶음 첫 행 기준 ms (다음 행으로 갈수록 줄지 않음)
    int16_t ax, ay, az;  // MPU-6050 원시 정수 (imu_valid=0이면 JSON에서 null)
    int16_t gx, gy, gz;
    uint16_t fsr_heel;
    uint16_t fsr_ball;
    uint8_t imu_valid;
};

struct BatchEvent {
    uint8_t type;        // GaitEventType
    uint16_t t_ms;       // 묶음 t0_ms 기준 ms
};

struct BatchMinute {
    uint64_t start_ms;
    uint32_t steps;
    uint8_t still_s;
    uint8_t worn;
};

struct Batch {
    uint32_t boot = 0;
    uint32_t seq = 0;
    uint8_t sample_count = 0;
    ClockMode clock = CLOCK_UPTIME;
    uint64_t t0_ms = 0;
    int8_t rssi = 0;
    PackedSample samples[SAMPLES_PER_BATCH];
    uint8_t event_count = 0;
    BatchEvent events[MAX_EVENTS_PER_BATCH];
    uint8_t has_minute = 0;
    BatchMinute minute = {};
    uint8_t has_alert = 0;
    uint32_t alert_still_s = 0;
};

// ---------------------------------------------------------------- batch builder
// 측정 작업이 샘플 50개를 넘기면 1개 묶음을 완성한다.
// GaitEngine 상태는 묶음이 바뀌어도 BatchBuilder 안에서 이어진다.
class BatchBuilder {
public:
    BatchBuilder() = default;

    void begin(uint32_t boot, uint32_t first_seq = 1) {
        boot_ = boot;
        seq_ = first_seq;
        batch_active_ = false;
        have_last_clock_ = false;
        batch_ = Batch{};
        gait_ = GaitEngine();
    }

    // 각 샘플마다 호출. 묶음의 첫 샘플이면 t0_ms_if_first를 사용한다.
    // 50번째 샘플을 넣으면 true를 돌려주고, takeBatch()로 완성된 묶음을 꺼낸다.
    bool addSample(uint64_t sample_us,
                   ClockMode clock,
                   uint64_t t0_ms_if_first,
                   int16_t ax, int16_t ay, int16_t az,
                   int16_t gx, int16_t gy, int16_t gz,
                   bool imu_valid,
                   uint16_t fsr_heel,
                   uint16_t fsr_ball,
                   int8_t rssi) {
        if (!batch_active_) {
            batch_active_ = true;
            batch_ = Batch{};
            first_us_ = sample_us;
            batch_.boot = boot_;
            batch_.seq = seq_;
            batch_.clock = clock;
            // uptime은 첫 샘플의 부팅 후 경과 ms를 그대로 쓴다. ntp만 기준점에서 계산한 값을 받는다.
            batch_.t0_ms = (clock == CLOCK_UPTIME) ? (sample_us / 1000ULL) : t0_ms_if_first;
            batch_.rssi = rssi;
            if (!have_last_clock_ || clock != last_clock_) {
                gait_.onClockModeChanged();
                have_last_clock_ = true;
                last_clock_ = clock;
            }
        }

        uint64_t sample_abs_ms;
        if (batch_.clock == CLOCK_NTP) {
            sample_abs_ms = batch_.t0_ms + (sample_us - first_us_) / 1000ULL;
        } else {
            sample_abs_ms = sample_us / 1000ULL;
        }
        uint64_t rel_ms = sample_abs_ms >= batch_.t0_ms ? (sample_abs_ms - batch_.t0_ms) : 0ULL;
        if (rel_ms > 65535ULL) rel_ms = 65535ULL;

        const uint64_t minute_index = sample_abs_ms / 60000ULL;
        const uint32_t ms_in_minute = static_cast<uint32_t>(sample_abs_ms % 60000ULL);

        GaitOutput go = gait_.onSample(sample_us, minute_index, ms_in_minute,
                                       ax, ay, az, gx, gy, gz, imu_valid, fsr_heel, fsr_ball);

        if (go.event_count > 0 && batch_.event_count < MAX_EVENTS_PER_BATCH) {
            batch_.events[batch_.event_count].type = static_cast<uint8_t>(go.event);
            batch_.events[batch_.event_count].t_ms = static_cast<uint16_t>(rel_ms);
            batch_.event_count++;
        }
        if (go.has_minute) {
            batch_.has_minute = 1;
            batch_.minute.start_ms = go.minute_start_ms;
            batch_.minute.steps = go.minute_steps;
            batch_.minute.still_s = go.minute_still_s;
            batch_.minute.worn = go.minute_worn ? 1 : 0;
        }
        if (go.has_alert) {
            batch_.has_alert = 1;
            batch_.alert_still_s = go.alert_still_s;
        }

        PackedSample &dst = batch_.samples[batch_.sample_count];
        dst.t_ms = static_cast<uint16_t>(rel_ms);
        dst.ax = imu_valid ? ax : 0;
        dst.ay = imu_valid ? ay : 0;
        dst.az = imu_valid ? az : 0;
        dst.gx = imu_valid ? gx : 0;
        dst.gy = imu_valid ? gy : 0;
        dst.gz = imu_valid ? gz : 0;
        dst.fsr_heel = fsr_heel;
        dst.fsr_ball = fsr_ball;
        dst.imu_valid = imu_valid ? 1 : 0;
        batch_.sample_count++;

        if (batch_.sample_count >= SAMPLES_PER_BATCH) {
            seq_++;
            return true;
        }
        return false;
    }

    void takeBatch(Batch &out) {
        out = batch_;
        batch_active_ = false;
    }

    bool batchActive() const { return batch_active_; }
    uint32_t nextSeq() const { return seq_; }

private:
    GaitEngine gait_;
    Batch batch_ = {};
    uint32_t boot_ = 0;
    uint32_t seq_ = 1;
    bool batch_active_ = false;
    uint64_t first_us_ = 0;
    bool have_last_clock_ = false;
    ClockMode last_clock_ = CLOCK_UPTIME;
};

// ---------------------------------------------------------------- fixed ring store
// 대기 묶음 30개. 전송 중인 묶음은 uplink 작업이 별도 슬롯에 복사해 두므로
// 여기서 가장 오래된 것을 버려도 in-flight를 덮어쓰지 않는다.
class BatchRing {
public:
    static const uint16_t CAPACITY = BATCH_RING_CAPACITY;

    void clear() { head_ = 0; count_ = 0; }
    uint16_t count() const { return count_; }

    // 가득 차 있으면 가장 오래된 대기 묶음을 버리고 true를 돌려준다.
    bool push(const Batch &b) {
        bool dropped = false;
        if (count_ >= CAPACITY) {
            head_ = static_cast<uint16_t>((head_ + 1U) % CAPACITY);
            count_--;
            dropped = true;
        }
        const uint16_t tail = static_cast<uint16_t>((head_ + count_) % CAPACITY);
        slots_[tail] = b;
        count_++;
        return dropped;
    }

    bool pop(Batch &out) {
        if (count_ == 0) return false;
        out = slots_[head_];
        head_ = static_cast<uint16_t>((head_ + 1U) % CAPACITY);
        count_--;
        return true;
    }

private:
    Batch slots_[CAPACITY];
    uint16_t head_ = 0;
    uint16_t count_ = 0;
};

// ---------------------------------------------------------------- JSON writer
class JsonWriter {
public:
    JsonWriter(char *buf, size_t cap) : buf_(buf), cap_(cap), pos_(0), ok_(cap > 0) {
        if (ok_) buf_[0] = '\0';
    }

    bool ok() const { return ok_; }
    size_t size() const { return pos_; }

    void raw(const char *s) {
        if (!ok_) return;
        const size_t n = strlen(s);
        if (n >= cap_ - pos_) { ok_ = false; return; }
        memcpy(buf_ + pos_, s, n);
        pos_ += n;
        buf_[pos_] = '\0';
    }

    void ch(char c) {
        if (!ok_) return;
        if (1 >= cap_ - pos_) { ok_ = false; return; }
        buf_[pos_++] = c;
        buf_[pos_] = '\0';
    }

    void str(const char *s) {
        if (!ok_) return;
        ch('"');
        for (const unsigned char *p = reinterpret_cast<const unsigned char *>(s); *p && ok_; ++p) {
            const unsigned char c = *p;
            switch (c) {
                case '"': raw("\\\""); break;
                case '\\': raw("\\\\"); break;
                case '\b': raw("\\b"); break;
                case '\f': raw("\\f"); break;
                case '\n': raw("\\n"); break;
                case '\r': raw("\\r"); break;
                case '\t': raw("\\t"); break;
                default:
                    if (c < 0x20) {
                        static const char hex[] = "0123456789abcdef";
                        char esc[7] = {'\\', 'u', '0', '0', hex[(c >> 4) & 0xF], hex[c & 0xF], '\0'};
                        raw(esc);
                    } else {
                        ch(static_cast<char>(c));
                    }
                    break;
            }
        }
        ch('"');
    }

    void u64(uint64_t v) {
        char tmp[21];
        size_t n = 0;
        do {
            tmp[n++] = static_cast<char>('0' + (v % 10ULL));
            v /= 10ULL;
        } while (v != 0);
        char out[21];
        for (size_t i = 0; i < n; ++i) out[i] = tmp[n - 1 - i];
        out[n] = '\0';
        raw(out);
    }

    void i64(int64_t v) {
        if (v < 0) {
            ch('-');
            // INT64_MIN 안전 처리
            const uint64_t mag = static_cast<uint64_t>(-(v + 1)) + 1ULL;
            u64(mag);
        } else {
            u64(static_cast<uint64_t>(v));
        }
    }

    void boolean(bool v) { raw(v ? "true" : "false"); }

private:
    char *buf_;
    size_t cap_;
    size_t pos_;
    bool ok_;
};

static inline const char *clockModeName(ClockMode c) {
    return c == CLOCK_NTP ? "ntp" : "uptime";
}

static inline const char *batchEventName(uint8_t type) {
    switch (type) {
        case GAIT_EVENT_HEEL_STRIKE: return "heel_strike";
        case GAIT_EVENT_BALL_LOAD: return "ball_load";
        case GAIT_EVENT_TOE_OFF: return "toe_off";
        default: return "toe_off";
    }
}

// 성공 시 JSON 길이(>0), 버퍼가 모자라면 0(잘린 JSON을 보내지 않기 위해).
static inline size_t buildBatchJson(const Batch &b,
                                    const char *device_id,
                                    char side,
                                    const char *fw_version,
                                    char *out,
                                    size_t out_cap) {
    JsonWriter w(out, out_cap);
    if (!w.ok()) return 0;
    const char side_str[2] = {side, '\0'};

    w.ch('{');
    w.raw("\"device_id\":"); w.str(device_id);
    w.raw(",\"side\":"); w.str(side_str);
    w.raw(",\"fw\":"); w.str(fw_version);
    w.raw(",\"boot\":"); w.u64(b.boot);
    w.raw(",\"hz\":"); w.u64(SAMPLE_HZ);
    w.raw(",\"seq\":"); w.u64(b.seq);
    w.raw(",\"t0_ms\":"); w.u64(b.t0_ms);
    w.raw(",\"clock\":"); w.str(clockModeName(b.clock));
    w.raw(",\"rssi\":"); w.i64(b.rssi);

    w.raw(",\"samples\":[");
    for (uint8_t i = 0; i < b.sample_count && i < SAMPLES_PER_BATCH; ++i) {
        const PackedSample &s = b.samples[i];
        if (i) w.ch(',');
        w.ch('[');
        w.u64(s.t_ms);
        if (s.imu_valid) {
            w.ch(','); w.i64(s.ax);
            w.ch(','); w.i64(s.ay);
            w.ch(','); w.i64(s.az);
            w.ch(','); w.i64(s.gx);
            w.ch(','); w.i64(s.gy);
            w.ch(','); w.i64(s.gz);
        } else {
            w.raw(",null,null,null,null,null,null");
        }
        w.ch(','); w.u64(s.fsr_heel);
        w.ch(','); w.u64(s.fsr_ball);
        w.ch(']');
    }

    w.raw("],\"events\":[");
    for (uint8_t i = 0; i < b.event_count && i < MAX_EVENTS_PER_BATCH; ++i) {
        if (i) w.ch(',');
        w.raw("{\"type\":");
        w.str(batchEventName(b.events[i].type));
        w.raw(",\"t\":");
        w.u64(b.events[i].t_ms);
        w.ch('}');
    }

    w.raw("],\"minute\":");
    if (b.has_minute) {
        w.raw("{\"start_ms\":"); w.u64(b.minute.start_ms);
        w.raw(",\"steps\":"); w.u64(b.minute.steps);
        w.raw(",\"still_s\":"); w.u64(b.minute.still_s);
        w.raw(",\"worn\":"); w.boolean(b.minute.worn != 0);
        w.ch('}');
    } else {
        w.raw("null");
    }

    w.raw(",\"alert\":");
    if (b.has_alert) {
        w.raw("{\"type\":\"no_motion\",\"still_s\":"); w.u64(b.alert_still_s);
        w.ch('}');
    } else {
        w.raw("null");
    }

    w.ch('}');
    if (!w.ok()) return 0;
    return w.size();
}

// ---------------------------------------------------------------- response parsing
enum IngestAction : uint8_t {
    INGEST_ACK_STORED = 0,
    INGEST_ACK_DUPLICATE = 1,
    INGEST_DROP_WITHDRAWN = 2,
    INGEST_DROP_BAD_REQUEST = 3,
    INGEST_AUTH_RETRY = 4,
    INGEST_RETRY_BACKOFF = 5,
    INGEST_RETRY_UNKNOWN = 6,
};

struct IngestVerdict {
    IngestAction action = INGEST_RETRY_UNKNOWN;
};

static inline const char *skipJsonWs(const char *p) {
    while (p && *p && isspace(static_cast<unsigned char>(*p))) ++p;
    return p;
}

static inline bool jsonFindBool(const char *body, const char *quoted_key, bool *out) {
    if (!body || !quoted_key || !out) return false;
    const char *p = strstr(body, quoted_key);
    if (!p) return false;
    p += strlen(quoted_key);
    p = skipJsonWs(p);
    if (!p || *p != ':') return false;
    p = skipJsonWs(p + 1);
    if (strncmp(p, "true", 4) == 0) { *out = true; return true; }
    if (strncmp(p, "false", 5) == 0) { *out = false; return true; }
    return false;
}

static inline bool jsonFindInt64(const char *body, const char *quoted_key, int64_t *out) {
    if (!body || !quoted_key || !out) return false;
    const char *p = strstr(body, quoted_key);
    if (!p) return false;
    p += strlen(quoted_key);
    p = skipJsonWs(p);
    if (!p || *p != ':') return false;
    p = skipJsonWs(p + 1);
    bool neg = false;
    if (*p == '-') { neg = true; ++p; }
    if (!isdigit(static_cast<unsigned char>(*p))) return false;
    uint64_t v = 0;
    while (isdigit(static_cast<unsigned char>(*p))) {
        v = v * 10ULL + static_cast<uint64_t>(*p - '0');
        ++p;
    }
    *out = neg ? -static_cast<int64_t>(v) : static_cast<int64_t>(v);
    return true;
}

// body에서 "key":"value"의 value를 꺼낸다. 로그용(오류 code/reason).
static inline bool jsonFindString(const char *body, const char *quoted_key, char *out, size_t out_cap) {
    if (!body || !quoted_key || !out || out_cap == 0) return false;
    const char *p = strstr(body, quoted_key);
    if (!p) return false;
    p += strlen(quoted_key);
    p = skipJsonWs(p);
    if (!p || *p != ':') return false;
    p = skipJsonWs(p + 1);
    if (*p != '"') return false;
    ++p;
    size_t n = 0;
    while (*p && *p != '"') {
        if (*p == '\\' && p[1]) ++p;
        if (n + 1 < out_cap) out[n++] = *p;
        ++p;
    }
    out[n] = '\0';
    return *p == '"';
}

static inline IngestVerdict classifyIngestResponse(int status, const char *body) {
    IngestVerdict v = {};
    if (status == 200) {
        bool stored = false;
        if (jsonFindBool(body, "\"stored\"", &stored)) {
            if (stored) {
                bool dup = false;
                jsonFindBool(body, "\"duplicate\"", &dup);
                v.action = dup ? INGEST_ACK_DUPLICATE : INGEST_ACK_STORED;
            } else {
                v.action = INGEST_DROP_WITHDRAWN;
            }
        } else {
            v.action = INGEST_RETRY_UNKNOWN;
        }
        return v;
    }
    if (status == 400) { v.action = INGEST_DROP_BAD_REQUEST; return v; }
    if (status == 401 || status == 403) { v.action = INGEST_AUTH_RETRY; return v; }
    v.action = INGEST_RETRY_BACKOFF;
    return v;
}
