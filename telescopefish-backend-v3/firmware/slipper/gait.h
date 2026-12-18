#pragma once
// P03 edge rules — Arduino 헤더를 쓰지 않는 순수 C++ (PC 시험 가능).
// 입력 시각은 모두 "그 시점의 시계"(NTP epoch 또는 부팅 후 uptime)에서 파생한
// 연속된 값이며, 여기서는 sample_time_us(esp_timer 마이크로초)로 접지 시간만 잰다.

#include <stdint.h>
#include <stddef.h>
#include <math.h>

#include "config.h"

enum GaitEventType : uint8_t {
    GAIT_EVENT_HEEL_STRIKE = 0,
    GAIT_EVENT_BALL_LOAD = 1,
    GAIT_EVENT_TOE_OFF = 2,
};

struct GaitOutput {
    uint8_t event_count = 0;          // 한 샘플에서 최대 1개
    GaitEventType event = GAIT_EVENT_HEEL_STRIKE;

    bool has_minute = false;          // 이 샘플에서 1분이 끝났을 때만 true
    uint64_t minute_start_ms = 0;
    uint32_t minute_steps = 0;
    uint8_t minute_still_s = 0;
    bool minute_worn = false;

    bool has_alert = false;           // 이 샘플에서 no_motion 기준을 처음 넘었을 때
    uint32_t alert_still_s = 0;
};

class GaitEngine {
public:
    GaitEngine() = default;

    // 같은 묶음 안에서 clock을 바꾸지 않는다(P02). 묶음 경계에서 uptime -> ntp 등으로
    // 바뀌면 진행 중이던 분/초 집계는 버리고 새 시계 기준으로 다시 시작한다.
    // 접지 상태(heel/ball/contact)는 그대로 이어 간다.
    void onClockModeChanged() {
        clock_initialized_ = false;
        second_active_ = false;
        continuous_still_s_ = 0;
        no_motion_latched_ = false;
    }

    GaitOutput onSample(uint64_t sample_time_us,
                        uint64_t minute_index,
                        uint32_t ms_in_minute,
                        int16_t ax, int16_t ay, int16_t az,
                        int16_t gx, int16_t gy, int16_t gz,
                        bool imu_valid,
                        uint16_t fsr_heel,
                        uint16_t fsr_ball) {
        GaitOutput out;

        const bool first_sample = !sample_initialized_;
        if (first_sample) {
            sample_initialized_ = true;
            off_since_us_ = static_cast<int64_t>(sample_time_us);
        }

        const uint64_t second_key = minute_index * 60ULL + static_cast<uint64_t>(ms_in_minute / 1000U);

        if (!clock_initialized_) {
            clock_initialized_ = true;
            startMinute(minute_index);
            startSecond(second_key);
        } else if (minute_index != current_minute_) {
            // 이전 분의 마지막 초를 먼저 닫고, 이전 분 요약을 이 샘플이 속한 묶음에 싣는다.
            finalizeSecond(sample_time_us, out);
            out.has_minute = true;
            out.minute_start_ms = minute_start_ms_;
            out.minute_steps = minute_steps_;
            out.minute_still_s = static_cast<uint8_t>(minute_still_s_ > 60U ? 60U : minute_still_s_);
            out.minute_worn = (worn_samples_ >= worn_samples_threshold());
            startMinute(minute_index);
            startSecond(second_key);
        } else if (second_key != current_second_) {
            finalizeSecond(sample_time_us, out);
            startSecond(second_key);
        }

        // ---- 접지/이벤트 상태: 묶음 경계와 무관하게 이어진다.
        const int64_t now_us = static_cast<int64_t>(sample_time_us);

        bool new_heel = heel_down_;
        if (!heel_down_ && fsr_heel >= HEEL_ON) new_heel = true;
        else if (heel_down_ && fsr_heel <= HEEL_OFF) new_heel = false;

        bool new_ball = ball_down_;
        if (!ball_down_ && fsr_ball >= BALL_ON) new_ball = true;
        else if (ball_down_ && fsr_ball <= BALL_OFF) new_ball = false;

        const bool was_in_contact = in_contact_;
        const bool now_in_contact = new_heel || new_ball;

        // toe_off: 접지 중이었고, 접지 시작 후 100ms 이상 지난 뒤 둘 다 떨어짐.
        if (was_in_contact && !now_in_contact) {
            if (contact_start_us_ >= 0 &&
                (now_us - contact_start_us_) >= static_cast<int64_t>(MIN_CONTACT_MS) * 1000LL) {
                out.event_count = 1;
                out.event = GAIT_EVENT_TOE_OFF;
            }
            in_contact_ = false;
            heel_strike_active_ = false;
            ball_load_sent_ = false;
        }

        // 새 접촉: 걸음 수는 뒤꿈치/발볼 중 먼저 닿은 쪽에서 1회만 센다.
        // 부팅 첫 샘플부터 이미 발이 닿아 있으면 "새로 닿은" 것이 아니므로 세지 않는다.
        if (!was_in_contact && now_in_contact) {
            in_contact_ = true;
            contact_start_us_ = now_us;
            if (!first_sample) minute_steps_++;
            heel_strike_active_ = false;
            ball_load_sent_ = false;
        }

        // heel_strike: 둘 다 떨어진 상태가 100ms 이상 이어진 뒤, 발볼이 닿기 전에 뒤꿈치가 닿음.
        if (!heel_down_ && new_heel && !new_ball) {
            if (off_since_us_ >= 0 &&
                (now_us - off_since_us_) >= static_cast<int64_t>(CONTACT_OFF_HOLD_MS) * 1000LL) {
                out.event_count = 1;
                out.event = GAIT_EVENT_HEEL_STRIKE;
                heel_strike_active_ = true;
                ball_load_sent_ = false;
            }
        }

        // ball_load: heel_strike 뒤에 발볼이 처음 닿음. 한 걸음에 한 번.
        if (!ball_down_ && new_ball && heel_strike_active_ && !ball_load_sent_) {
            out.event_count = 1;
            out.event = GAIT_EVENT_BALL_LOAD;
            ball_load_sent_ = true;
        }

        heel_down_ = new_heel;
        ball_down_ = new_ball;

        if (!now_in_contact) {
            if (off_since_us_ < 0) off_since_us_ = now_us;
            if (!in_contact_) contact_start_us_ = -1;
        } else {
            off_since_us_ = -1;
        }

        // ---- 1분 통계: 착용(하중) 샘플 수
        if (fsr_heel >= WORN_ON || fsr_ball >= WORN_ON) {
            worn_samples_++;
            last_load_us_ = now_us;
        }

        // ---- 1초 무동작 판정 버킷
        if (second_active_) {
            second_any_ = true;
            if (!imu_valid) {
                second_imu_invalid_ = true;
            } else {
                const float fx = static_cast<float>(ax);
                const float fy = static_cast<float>(ay);
                const float fz = static_cast<float>(az);
                const float mag = sqrtf(fx * fx + fy * fy + fz * fz);
                if (!second_has_mag_) {
                    second_has_mag_ = true;
                    second_acc_min_ = mag;
                    second_acc_max_ = mag;
                } else {
                    if (mag < second_acc_min_) second_acc_min_ = mag;
                    if (mag > second_acc_max_) second_acc_max_ = mag;
                }
                float gmax = absf(static_cast<float>(gx));
                float gyv = absf(static_cast<float>(gy));
                float gzv = absf(static_cast<float>(gz));
                if (gyv > gmax) gmax = gyv;
                if (gzv > gmax) gmax = gzv;
                if (gmax > second_gyro_max_abs_) second_gyro_max_abs_ = gmax;
            }
        }

        return out;
    }

private:
    static float absf(float v) { return v < 0.0f ? -v : v; }

    static uint32_t worn_samples_threshold() {
        const uint32_t result = static_cast<uint32_t>(WORN_MIN_MS) / static_cast<uint32_t>(SAMPLE_PERIOD_MS);
        return result == 0 ? 1U : result;
    }

    void startMinute(uint64_t minute_index) {
        current_minute_ = minute_index;
        minute_start_ms_ = minute_index * 60000ULL;
        minute_steps_ = 0;
        minute_still_s_ = 0;
        worn_samples_ = 0;
    }

    void startSecond(uint64_t second_key) {
        current_second_ = second_key;
        second_active_ = true;
        second_any_ = false;
        second_imu_invalid_ = false;
        second_has_mag_ = false;
        second_acc_min_ = 0.0f;
        second_acc_max_ = 0.0f;
        second_gyro_max_abs_ = 0.0f;
    }

    void finalizeSecond(uint64_t sample_time_us, GaitOutput &out) {
        if (!second_active_) return;
        bool still = false;
        if (second_any_ && !second_imu_invalid_ && second_has_mag_) {
            const float accel_span = second_acc_max_ - second_acc_min_;
            still = (accel_span < STILL_ACCEL_SPAN_G * ACCEL_LSB_PER_G) &&
                    (second_gyro_max_abs_ < STILL_GYRO_ABS_DPS * GYRO_LSB_PER_DPS);
        }
        if (still) {
            if (minute_still_s_ < 60U) minute_still_s_++;
            continuous_still_s_++;
            if (!no_motion_latched_ &&
                continuous_still_s_ >= static_cast<uint32_t>(NO_MOTION_S) &&
                last_load_us_ >= 0 &&
                static_cast<int64_t>(sample_time_us) - last_load_us_ <= RECENT_LOAD_WINDOW_US) {
                no_motion_latched_ = true;
                out.has_alert = true;
                out.alert_still_s = continuous_still_s_;
            }
        } else {
            continuous_still_s_ = 0;
            no_motion_latched_ = false;
        }
        second_active_ = false;
    }

    // 시계(분/초) 집계
    bool clock_initialized_ = false;
    uint64_t current_minute_ = 0;
    uint64_t minute_start_ms_ = 0;
    uint32_t minute_steps_ = 0;
    uint32_t minute_still_s_ = 0;
    uint32_t worn_samples_ = 0;

    uint64_t current_second_ = 0;
    bool second_active_ = false;
    bool second_any_ = false;
    bool second_imu_invalid_ = false;
    bool second_has_mag_ = false;
    float second_acc_min_ = 0.0f;
    float second_acc_max_ = 0.0f;
    float second_gyro_max_abs_ = 0.0f;

    uint32_t continuous_still_s_ = 0;
    bool no_motion_latched_ = false;
    int64_t last_load_us_ = -1;

    // 접지/이벤트 상태
    bool sample_initialized_ = false;
    bool heel_down_ = false;
    bool ball_down_ = false;
    bool in_contact_ = false;
    bool heel_strike_active_ = false;
    bool ball_load_sent_ = false;
    int64_t off_since_us_ = -1;
    int64_t contact_start_us_ = -1;
};
