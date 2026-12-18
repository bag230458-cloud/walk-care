// 합성 신호 시험 — 실제 센서 측정값이 아니다. P03 5절의 8개 조건 + 경계 조건.
#include <cstdio>
#include <cstdint>
#include <vector>
#include <utility>

#include "../slipper/gait.h"
#include "../slipper/batch.h"

static int g_failures = 0;
static int g_checks = 0;

#define CHECK(cond) do { \
    ++g_checks; \
    if (!(cond)) { \
        ++g_failures; \
        std::printf("FAIL %s:%d: %s\n", __FILE__, __LINE__, #cond); \
    } \
} while (0)

struct EventRec {
    uint64_t t_ms;
    GaitEventType type;
};

struct Collector {
    GaitEngine engine;
    std::vector<EventRec> events;
    std::vector<std::pair<uint64_t, GaitOutput>> minute_outputs;
    std::vector<std::pair<uint64_t, uint32_t>> alerts;

    void feed(uint64_t t_ms, uint16_t heel, uint16_t ball,
              int16_t ax = 1000, int16_t ay = 0, int16_t az = 0,
              int16_t gx = 1000, int16_t gy = 0, int16_t gz = 0,
              bool imu_valid = true) {
        const uint64_t minute_index = t_ms / 60000ULL;
        const uint32_t ms_in_minute = static_cast<uint32_t>(t_ms % 60000ULL);
        const GaitOutput out = engine.onSample(t_ms * 1000ULL, minute_index, ms_in_minute,
                                               ax, ay, az, gx, gy, gz, imu_valid, heel, ball);
        if (out.event_count) events.push_back({t_ms, out.event});
        if (out.has_minute) minute_outputs.push_back({t_ms, out});
        if (out.has_alert) alerts.push_back({t_ms, out.alert_still_s});
    }

};

// 1) 1초에 한 걸음씩 60초: 걸음 60, 이벤트 세 종류 각 60, 순서 일치.
static void test_60_steps_one_per_second() {
    Collector c;
    for (uint64_t t = 0; t <= 60000; t += 20) {
        const uint64_t ph = t % 1000ULL;
        const uint16_t heel = (ph >= 100 && ph < 500) ? 1000 : 0;
        const uint16_t ball = (ph >= 160 && ph < 500) ? 1000 : 0;
        c.feed(t, heel, ball);
    }
    CHECK(c.events.size() == 180);
    size_t heel = 0, ball = 0, toe = 0;
    for (size_t i = 0; i + 2 < c.events.size(); i += 3) {
        CHECK(c.events[i].type == GAIT_EVENT_HEEL_STRIKE);
        CHECK(c.events[i + 1].type == GAIT_EVENT_BALL_LOAD);
        CHECK(c.events[i + 2].type == GAIT_EVENT_TOE_OFF);
    }
    for (const auto &e : c.events) {
        if (e.type == GAIT_EVENT_HEEL_STRIKE) heel++;
        else if (e.type == GAIT_EVENT_BALL_LOAD) ball++;
        else if (e.type == GAIT_EVENT_TOE_OFF) toe++;
    }
    CHECK(heel == 60 && ball == 60 && toe == 60);
    CHECK(c.minute_outputs.size() == 1);
    if (!c.minute_outputs.empty()) {
        const GaitOutput &m = c.minute_outputs[0].second;
        CHECK(m.minute_start_ms == 0);
        CHECK(m.minute_steps == 60);
        CHECK(m.minute_worn == true);
        CHECK(m.minute_still_s == 0);
    }
    std::printf("PASS test_1_60_steps: events=%zu minutes=%zu\n", c.events.size(), c.minute_outputs.size());
}

// 2) 걸음이 묶음 경계(정확히 1000ms)에 걸침: 빠짐·겹침 없음.
static void test_step_across_batch_boundary() {
    BatchBuilder bb;
    bb.begin(0xBEEF, 1);
    std::vector<Batch> batches;
    for (uint64_t t = 0; t <= 61000; t += 20) {
        const uint16_t heel = (t >= 940 && t < 1300) ? 1000 : 0;
        const uint16_t ball = (t >= 1000 && t < 1300) ? 1000 : 0;
        const bool done = bb.addSample(t * 1000ULL, CLOCK_UPTIME, 0,
                                       1000, 0, 0, 1000, 0, 0, true, heel, ball, -60);
        if (done) {
            Batch b;
            bb.takeBatch(b);
            batches.push_back(b);
        }
    }
    CHECK(batches.size() >= 2);
    if (batches.size() >= 2) {
        // batch 1: samples t=0..980. heel_strike at 940.
        CHECK(batches[0].seq == 1);
        CHECK(batches[0].sample_count == 50);
        CHECK(batches[0].event_count == 1);
        if (batches[0].event_count == 1) {
            CHECK(batches[0].events[0].type == GAIT_EVENT_HEEL_STRIKE);
            CHECK(batches[0].events[0].t_ms == 940);
        }
        // batch 2: samples t=1000..1980. ball_load at t=0, toe_off at t=300.
        CHECK(batches[1].seq == 2);
        CHECK(batches[1].sample_count == 50);
        CHECK(batches[1].event_count == 2);
        if (batches[1].event_count == 2) {
            CHECK(batches[1].events[0].type == GAIT_EVENT_BALL_LOAD);
            CHECK(batches[1].events[0].t_ms == 0);
            CHECK(batches[1].events[1].type == GAIT_EVENT_TOE_OFF);
            CHECK(batches[1].events[1].t_ms == 300);
        }
    }
    int minute_batches = 0;
    for (const auto &b : batches) {
        if (b.has_minute) {
            minute_batches++;
            CHECK(b.minute.start_ms == 0);
            CHECK(b.minute.steps == 1);
        }
    }
    CHECK(minute_batches == 1);
    std::printf("PASS test_step_across_batch_boundary: batches=%zu minute_batches=%d\n", batches.size(), minute_batches);
}

// 3) 기준값 위아래 흔들림: 걸음이 늘어나지 않음.
static void test_threshold_noise() {
    Collector c;
    for (uint64_t t = 0; t <= 60000; t += 20) {
        uint16_t heel = 0, ball = 0;
        if (t >= 200) {
            heel = (((t - 200) / 20) % 2 == 0) ? 850 : 450;
            ball = (((t - 220) / 20) % 2 == 0) ? 850 : 450;
        }
        c.feed(t, heel, ball);
    }
    CHECK(c.minute_outputs.size() == 1);
    if (!c.minute_outputs.empty()) CHECK(c.minute_outputs[0].second.minute_steps == 1);
    int hs = 0, bl = 0, toe = 0;
    for (const auto &e : c.events) {
        if (e.type == GAIT_EVENT_HEEL_STRIKE) hs++;
        else if (e.type == GAIT_EVENT_BALL_LOAD) bl++;
        else if (e.type == GAIT_EVENT_TOE_OFF) toe++;
    }
    CHECK(hs == 1);
    CHECK(bl == 1);
    CHECK(toe == 0);
    std::printf("PASS test_threshold_noise: steps=1 heel_strike=%d ball_load=%d toe_off=%d\n", hs, bl, toe);
}

// 4) 발볼부터 닿는 걸음: 걸음 수는 늘고 heel_strike는 없음.
static void test_ball_first_step() {
    Collector c;
    for (uint64_t t = 0; t <= 60000; t += 20) {
        const uint16_t ball = (t >= 100 && t < 500) ? 1000 : 0;
        c.feed(t, 0, ball);
    }
    int hs = 0, bl = 0, toe = 0;
    for (const auto &e : c.events) {
        if (e.type == GAIT_EVENT_HEEL_STRIKE) hs++;
        else if (e.type == GAIT_EVENT_BALL_LOAD) bl++;
        else if (e.type == GAIT_EVENT_TOE_OFF) toe++;
    }
    CHECK(hs == 0);
    CHECK(bl == 0);
    CHECK(toe == 1);
    CHECK(c.minute_outputs.size() == 1);
    if (!c.minute_outputs.empty()) CHECK(c.minute_outputs[0].second.minute_steps == 1);
    std::printf("PASS test_ball_first_step: steps=1 heel_strike=%d ball_load=%d toe_off=%d\n", hs, bl, toe);
}

// 5) 서서 하중만 좌우로 옮김: 걸음 0.
static void test_standing_weight_shift() {
    Collector c;
    for (uint64_t t = 0; t <= 60000; t += 20) {
        uint16_t heel = 900, ball = 900;
        if (t >= 1000) {
            const bool left = ((t / 500) % 2) == 0;
            heel = left ? 1100 : 650;
            ball = left ? 650 : 1100;
        }
        c.feed(t, heel, ball);
    }
    CHECK(c.events.empty());
    CHECK(c.minute_outputs.size() == 1);
    if (!c.minute_outputs.empty()) {
        CHECK(c.minute_outputs[0].second.minute_steps == 0);
        CHECK(c.minute_outputs[0].second.minute_worn == true);
    }
    std::printf("PASS test_standing_weight_shift: events=%zu steps=0\n", c.events.size());
}

// 6) 하중이 있는 채로 130초 정지: no_motion 한 번(120초에).
static void test_no_motion_while_loaded() {
    Collector c;
    for (uint64_t t = 0; t <= 130000; t += 20) {
        c.feed(t, 500, 500, 0, 0, 4096, 0, 0, 0, true);
    }
    CHECK(c.alerts.size() == 1);
    if (!c.alerts.empty()) {
        CHECK(c.alerts[0].first == 120000);
        CHECK(c.alerts[0].second == 120);
    }
    CHECK(c.minute_outputs.size() >= 2);
    if (c.minute_outputs.size() >= 1) {
        CHECK(c.minute_outputs[0].second.minute_still_s == 60);
        CHECK(c.minute_outputs[0].second.minute_worn == true);
    }
    std::printf("PASS test_no_motion_while_loaded: alerts=%zu (t=%llu still_s=%u)\n",
                c.alerts.size(),
                static_cast<unsigned long long>(c.alerts.empty() ? 0 : c.alerts[0].first),
                c.alerts.empty() ? 0U : c.alerts[0].second);
}

// 7) 슬리퍼를 벗어 둔 채 130초: no_motion 없음, worn=false.
static void test_no_motion_without_load() {
    Collector c;
    for (uint64_t t = 0; t <= 130000; t += 20) {
        c.feed(t, 0, 0, 0, 0, 4096, 0, 0, 0, true);
    }
    CHECK(c.alerts.empty());
    CHECK(c.minute_outputs.size() >= 2);
    if (!c.minute_outputs.empty()) {
        CHECK(c.minute_outputs[0].second.minute_worn == false);
        CHECK(c.minute_outputs[0].second.minute_still_s == 60);
    }
    std::printf("PASS test_no_motion_without_load: alerts=%zu worn=false\n", c.alerts.size());
}

// 8) IMU가 5초 동안 없음: 그 5초는 still_s에 들어가지 않음.
static void test_imu_missing_not_still() {
    Collector c;
    for (uint64_t t = 0; t <= 60000; t += 20) {
        const bool imu_valid = !(t >= 10000 && t < 15000);
        c.feed(t, 500, 500, 0, 0, 4096, 0, 0, 0, imu_valid);
    }
    CHECK(c.minute_outputs.size() == 1);
    if (!c.minute_outputs.empty()) {
        CHECK(c.minute_outputs[0].second.minute_still_s == 55);
        CHECK(c.minute_outputs[0].second.minute_steps == 0);
    }
    CHECK(c.alerts.empty());
    std::printf("PASS test_imu_missing_not_still: still_s=%u (expected 55)\n",
                c.minute_outputs.empty() ? 0U : c.minute_outputs[0].second.minute_still_s);
}

// 9) NTP 전환: 진행 중이던 uptime 분은 내보내지 않고, 새 시계에서 60초를 채워야 minute를 낸다.
static void test_clock_switch_discards_partial_minute() {
    Collector c;
    for (uint64_t t = 0; t <= 30000; t += 20) {
        c.feed(t, 500, 500, 0, 0, 4096, 0, 0, 0, true);
    }
    c.engine.onClockModeChanged();
    // 2026-12-19 무렵의 임의 epoch 분(테스트용 상수): 29,960,000분 * 60,000ms.
    const uint64_t epoch_minute = 29960000ULL;
    for (uint64_t s = 0; s <= 60000; s += 20) {
        const uint64_t abs_ms = epoch_minute * 60000ULL + s;
        const GaitOutput out = c.engine.onSample(
            (100000ULL + s) * 1000ULL, abs_ms / 60000ULL, static_cast<uint32_t>(abs_ms % 60000ULL),
            0, 0, 4096, 0, 0, 0, true, 500, 500);
        if (out.has_minute) c.minute_outputs.push_back({s, out});
    }
    CHECK(c.minute_outputs.size() == 1);
    if (!c.minute_outputs.empty()) {
        CHECK(c.minute_outputs[0].second.minute_start_ms == epoch_minute * 60000ULL);
        CHECK(c.minute_outputs[0].second.minute_still_s == 60);
    }
    std::printf("PASS test_clock_switch: minutes=%zu\n", c.minute_outputs.size());
}

int main() {
    std::printf("=== 합성 신호 시험: 실제 측정값 아님 ===\n");
    test_60_steps_one_per_second();
    test_step_across_batch_boundary();
    test_threshold_noise();
    test_ball_first_step();
    test_standing_weight_shift();
    test_no_motion_while_loaded();
    test_no_motion_without_load();
    test_imu_missing_not_still();
    test_clock_switch_discards_partial_minute();
    std::printf("=== %d checks, %d failures ===\n", g_checks, g_failures);
    return g_failures == 0 ? 0 : 1;
}
