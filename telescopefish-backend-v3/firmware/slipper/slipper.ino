// 슬리퍼 한 짝 펌웨어 (ESP32-C3 Super Mini)
// 50Hz 센서 측정 + P03 엣지 이벤트/1분 통계 + P02 1초 묶음 Wi-Fi 전송.
// 좌우 차이는 secrets.h의 SIDE / DEVICE_ID / DEVICE_KEY 뿐이다.

#include "config.h"

#if __has_include("secrets.h")
#include "secrets.h"
#else
#error "firmware/slipper/secrets.h 가 없습니다. secrets.example.h를 복사해 Wi-Fi·서버 주소·기기 ID·기기 키를 채우세요."
#endif

static_assert(SIDE == 'L' || SIDE == 'R', "secrets.h의 SIDE는 'L' 또는 'R'이어야 합니다.");
static_assert(sizeof(DEVICE_ID) > 1, "secrets.h의 DEVICE_ID를 채우세요(예: SL01-L).");
static_assert(sizeof(DEVICE_KEY) > 1, "secrets.h의 DEVICE_KEY를 채우세요.");
static_assert(sizeof(WIFI_SSID) > 1, "secrets.h의 WIFI_SSID를 채우세요.");
static_assert(sizeof(SERVER_URL) > 12, "secrets.h의 SERVER_URL을 전체 엔드포인트로 채우세요.");

#include "sensors.h"
#include "batch.h"
#if !SENSOR_TEST
#include "uplink.h"
static BatchBuilder g_builder;
#endif

static SensorBus g_sensors;

#if SENSOR_TEST
struct TestMsg {
    uint8_t kind;  // 0 = sample, 1 = status
    SensorSample sample;
    uint32_t rows;
    uint32_t expected;
    uint32_t dt_min_us;
    uint32_t dt_max_us;
    uint32_t mpu_fail;
    uint32_t dropped_out;
    uint16_t heel_min;
    uint16_t heel_max;
    uint16_t ball_min;
    uint16_t ball_max;
};
static QueueHandle_t g_print_queue = nullptr;
static volatile uint32_t g_test_dropped_lines = 0;
#endif

static void printSensorBootInfo() {
    Serial.printf("# fw=%s mode=%s sample_hz=%d batch_rows=%d i2c_sda=%d i2c_scl=%d\n",
                  FW_VERSION, SENSOR_TEST ? "SENSOR_TEST" : "UPLINK",
                  SAMPLE_HZ, SAMPLES_PER_BATCH, PIN_I2C_SDA, PIN_I2C_SCL);

    uint8_t addrs[8] = {0};
    const size_t n = g_sensors.i2cFound(addrs, 8);
    Serial.print("# i2c found:");
    if (n == 0) {
        Serial.print(" none");
    } else {
        for (size_t i = 0; i < n && i < 8; ++i) Serial.printf(" 0x%02X", addrs[i]);
    }
    Serial.println();

    const MpuInitInfo &info = g_sensors.info();
    Serial.printf("# mpu addr=0x%02X who_am_i=0x%02X(%s) regs_verified=%s healthy=%s\n",
                  MPU6050_ADDR, info.who_am_i, info.who_ok ? "ok" : "warn",
                  info.regs_ok ? "yes" : "no", g_sensors.mpuHealthy() ? "yes" : "no");
    Serial.printf("# mpu regs readback: PWR_MGMT_1=0x%02X CONFIG=0x%02X SMPLRT_DIV=%u GYRO_CONFIG=0x%02X ACCEL_CONFIG=0x%02X\n",
                  info.pwr_mgmt_1, info.config, info.smplrt_div, info.gyro_config, info.accel_config);
    Serial.printf("# mpu expected: PWR_MGMT_1=0x%02X CONFIG=0x%02X SMPLRT_DIV=%d GYRO_CONFIG=0x%02X ACCEL_CONFIG=0x%02X\n",
                  MPU_VAL_PWR_MGMT_1, MPU_VAL_CONFIG, MPU_VAL_SMPLRT_DIV, MPU_VAL_GYRO_CONFIG, MPU_VAL_ACCEL_CONFIG);
    if (!info.who_ok) {
        Serial.println("# WARN WHO_AM_I != 0x68: compatible chip may still work; continuing");
    }
    if (!info.regs_ok) {
        Serial.println("# WARN MPU init/verify failed: IMU rows will be null; retry once per second");
    }
}

#if SENSOR_TEST
static void printerTask(void *param) {
    (void)param;
    Serial.println("t_ms,ax,ay,az,gx,gy,gz,fsr_heel,fsr_ball");
    TestMsg msg;
    for (;;) {
        if (xQueueReceive(g_print_queue, &msg, portMAX_DELAY) == pdTRUE) {
            if (msg.kind == 0) {
                char line[160];
                const uint64_t t_ms = msg.sample.time_us / 1000ULL;
                if (msg.sample.imu_valid) {
                    snprintf(line, sizeof(line), "%llu,%d,%d,%d,%d,%d,%d,%u,%u",
                             static_cast<unsigned long long>(t_ms),
                             msg.sample.ax, msg.sample.ay, msg.sample.az,
                             msg.sample.gx, msg.sample.gy, msg.sample.gz,
                             static_cast<unsigned>(msg.sample.fsr_heel),
                             static_cast<unsigned>(msg.sample.fsr_ball));
                } else {
                    // MPU 실패 행은 IMU 6칸을 빈칸으로 둔다. 0으로 채우지 않는다.
                    snprintf(line, sizeof(line), "%llu,,,,,,,%u,%u",
                             static_cast<unsigned long long>(t_ms),
                             static_cast<unsigned>(msg.sample.fsr_heel),
                             static_cast<unsigned>(msg.sample.fsr_ball));
                }
                Serial.println(line);
            } else if (msg.kind == 1) {
                Serial.printf("# STAT rows=%lu expected=%lu dt_min_us=%lu dt_max_us=%lu mpu_fail=%lu dropped_out=%lu heel_min=%u heel_max=%u ball_min=%u ball_max=%u\n",
                              static_cast<unsigned long>(msg.rows),
                              static_cast<unsigned long>(msg.expected),
                              static_cast<unsigned long>(msg.dt_min_us),
                              static_cast<unsigned long>(msg.dt_max_us),
                              static_cast<unsigned long>(msg.mpu_fail),
                              static_cast<unsigned long>(msg.dropped_out),
                              static_cast<unsigned>(msg.heel_min),
                              static_cast<unsigned>(msg.heel_max),
                              static_cast<unsigned>(msg.ball_min),
                              static_cast<unsigned>(msg.ball_max));
            }
        }
    }
}
#endif

static void measureTask(void *param) {
    (void)param;
    TickType_t last_wake = xTaskGetTickCount();

    bool have_last = false;
    int64_t last_us = 0;
#if !SENSOR_TEST
    bool have_batch_clock = false;
    ClockMode batch_clock = CLOCK_UPTIME;
    uint64_t batch_t0_ms = 0;
#endif

    uint32_t total_mpu_fail = 0;

#if SENSOR_TEST
    const uint32_t period_us = static_cast<uint32_t>(SAMPLE_PERIOD_MS) * 1000U;
    int64_t win_start_us = esp_timer_get_time();
    uint32_t win_rows = 0;
    uint32_t win_mpu_fail = 0;
    uint32_t win_dt_min_us = 0xFFFFFFFFU;
    uint32_t win_dt_max_us = 0;
    uint16_t win_heel_min = 0xFFFFU;
    uint16_t win_heel_max = 0;
    uint16_t win_ball_min = 0xFFFFU;
    uint16_t win_ball_max = 0;
    uint32_t win_dropped_snapshot = 0;
#endif

    for (;;) {
        // P01: FreeRTOS vTaskDelayUntil로 20ms 주기를 지킨다. delay()/millis() 반복 금지.
        vTaskDelayUntil(&last_wake, pdMS_TO_TICKS(SAMPLE_PERIOD_MS));
        const int64_t now_us = esp_timer_get_time();

        if (have_last) {
#if SENSOR_TEST
            const uint32_t gap_us = static_cast<uint32_t>(now_us - last_us);
            if (gap_us < win_dt_min_us) win_dt_min_us = gap_us;
            if (gap_us > win_dt_max_us) win_dt_max_us = gap_us;
#else
            const uint32_t gap_ms = static_cast<uint32_t>((now_us - last_us) / 1000LL);
            if (gap_ms > g_max_sample_gap_ms) g_max_sample_gap_ms = gap_ms;
#endif
        }
        have_last = true;
        last_us = now_us;

        // FSR은 MPU 성공/실패와 무관하게 매번 읽는다.
        const uint16_t heel = SensorBus::readFsr(PIN_FSR_HEEL);
        const uint16_t ball = SensorBus::readFsr(PIN_FSR_BALL);

        int16_t ax = 0, ay = 0, az = 0, gx = 0, gy = 0, gz = 0;
        const uint32_t now_ms = static_cast<uint32_t>(now_us / 1000LL);
        const bool imu_ok = g_sensors.readImu(now_ms, ax, ay, az, gx, gy, gz);
        if (!imu_ok) {
            total_mpu_fail++;
#if !SENSOR_TEST
            g_mpu_fail_total = total_mpu_fail;
#endif
        }

#if SENSOR_TEST
        win_rows++;
        if (!imu_ok) win_mpu_fail++;
        if (heel < win_heel_min) win_heel_min = heel;
        if (heel > win_heel_max) win_heel_max = heel;
        if (ball < win_ball_min) win_ball_min = ball;
        if (ball > win_ball_max) win_ball_max = ball;

        TestMsg msg = {};
        msg.kind = 0;
        msg.sample.time_us = static_cast<uint64_t>(now_us);
        msg.sample.ax = ax;
        msg.sample.ay = ay;
        msg.sample.az = az;
        msg.sample.gx = gx;
        msg.sample.gy = gy;
        msg.sample.gz = gz;
        msg.sample.fsr_heel = heel;
        msg.sample.fsr_ball = ball;
        msg.sample.imu_valid = imu_ok;
        if (xQueueSend(g_print_queue, &msg, 0) != pdTRUE) {
            g_test_dropped_lines = g_test_dropped_lines + 1;
        }

        if (win_rows >= static_cast<uint32_t>(STATUS_LOG_INTERVAL_MS / SAMPLE_PERIOD_MS)) {
            TestMsg st = {};
            st.kind = 1;
            st.rows = win_rows;
            st.expected = static_cast<uint32_t>((now_us - win_start_us) / period_us);
            st.dt_min_us = (win_dt_min_us == 0xFFFFFFFFU) ? 0 : win_dt_min_us;
            st.dt_max_us = win_dt_max_us;
            st.mpu_fail = win_mpu_fail;
            st.dropped_out = g_test_dropped_lines - win_dropped_snapshot;
            st.heel_min = (win_heel_min == 0xFFFFU) ? 0 : win_heel_min;
            st.heel_max = win_heel_max;
            st.ball_min = (win_ball_min == 0xFFFFU) ? 0 : win_ball_min;
            st.ball_max = win_ball_max;
            (void)xQueueSend(g_print_queue, &st, 0);

            win_start_us = now_us;
            win_rows = 0;
            win_mpu_fail = 0;
            win_dt_min_us = 0xFFFFFFFFU;
            win_dt_max_us = 0;
            win_heel_min = 0xFFFFU;
            win_heel_max = 0;
            win_ball_min = 0xFFFFU;
            win_ball_max = 0;
            win_dropped_snapshot = g_test_dropped_lines;
        }
#else
        // 한 묶음의 시계 모드는 첫 샘플에서 한 번 정하고, 묶음 안에서는 바꾸지 않는다.
        if (!have_batch_clock) {
            bool ntp_valid = false;
            uint64_t base_ms = 0;
            int64_t base_us = 0;
            clockSnapshot(ntp_valid, base_ms, base_us);
            if (ntp_valid && now_us >= base_us) {
                batch_clock = CLOCK_NTP;
                batch_t0_ms = base_ms + static_cast<uint64_t>((now_us - base_us) / 1000LL);
            } else {
                batch_clock = CLOCK_UPTIME;
                batch_t0_ms = static_cast<uint64_t>(now_us / 1000LL);
            }
            have_batch_clock = true;
        }

        const int8_t rssi = static_cast<int8_t>(g_rssi_cached);
        const bool complete = g_builder.addSample(static_cast<uint64_t>(now_us),
                                                  batch_clock, batch_t0_ms,
                                                  ax, ay, az, gx, gy, gz, imu_ok,
                                                  heel, ball, rssi);
        if (complete) {
            Batch b;
            g_builder.takeBatch(b);
            bool dropped = false;
            storePush(b, dropped);
            if (dropped) g_ring_overflow_drops = g_ring_overflow_drops + 1;
            have_batch_clock = false;
        }
#endif
    }
}

void setup() {
    Serial.begin(115200);
    delay(200);  // USB CDC 시리얼이 붙을 시간만 준다. 측정 루프에는 delay를 쓰지 않는다.
    Serial.println();
    Serial.println("# slipper firmware boot");

    g_sensors.begin();
    printSensorBootInfo();

#if SENSOR_TEST
    g_print_queue = xQueueCreate(PRINT_QUEUE_DEPTH, sizeof(TestMsg));
    if (g_print_queue == nullptr) {
        Serial.println("# FATAL queue create failed");
        return;
    }
    // 출력 작업을 먼저 띄운 뒤 측정 작업을 높은 우선순위로 시작한다.
    xTaskCreate(printerTask, "printer", PRINTER_TASK_STACK, nullptr, PRINTER_TASK_PRIORITY, nullptr);
#else
    uint32_t boot = esp_random();
    g_builder.begin(boot, 1);
    Serial.printf("# uplink boot=%lu device_id=%s side=%c server=%s\n",
                  static_cast<unsigned long>(boot), DEVICE_ID, SIDE,
                  strncmp(SERVER_URL, "https://", 8) == 0 ? "https" : "http");
    Serial.println("# note: Wi-Fi password and DEVICE_KEY are not printed");
    startUplinkTask();
#endif

    xTaskCreate(measureTask, "measure", MEASURE_TASK_STACK, nullptr, MEASURE_TASK_PRIORITY, nullptr);
}

void loop() {
    // 모든 작업은 FreeRTOS task에서 돈다. loop는 아무것도 하지 않는다.
    vTaskDelay(pdMS_TO_TICKS(1000));
}
