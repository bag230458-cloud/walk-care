#pragma once

// ESP32-C3 Super Mini + MPU-6050(GY-521) + FSR402 2개, 한 짝 기준.
// 좌우 슬리퍼는 같은 코드를 쓰고 secrets.h의 SIDE/DEVICE_ID/DEVICE_KEY만 다르게 둔다.

// ---------------------------------------------------------------- pins / bus
#define PIN_I2C_SDA 6                 // MPU-6050 SDA
#define PIN_I2C_SCL 7                 // MPU-6050 SCL
#define PIN_FSR_HEEL 3                // 뒤꿈치 FSR: 3V3 -> FSR -> GPIO3 -> 10k -> GND
#define PIN_FSR_BALL 4                // 발볼 FSR: 3V3 -> FSR -> GPIO4 -> 10k -> GND
#define MPU6050_ADDR 0x68             // AD0 미연결
#define I2C_FREQ_HZ 400000
#define I2C_TIMEOUT_MS 8              // <= 10ms. 버스가 멈춰도 측정이 오래 막히지 않게 함
#define FSR_OVERSAMPLE 4
#define FSR_ADC_RESOLUTION 12
#define FSR_ADC_MAX 4095

// ---------------------------------------------------------------- version / mode
#define FW_VERSION "1.0.0"
// 1: P01 센서 확인 모드(CSV만 시리얼 출력, Wi-Fi/NTP/전송 안 함)
// 0: 정상 모드(50Hz 측정 + 1초 묶음 서버 전송). 현장 배포 기본값.
#ifndef SENSOR_TEST
#define SENSOR_TEST 0
#endif

// ---------------------------------------------------------------- sampling
#define SAMPLE_HZ 50
#define SAMPLE_PERIOD_MS (1000 / SAMPLE_HZ)   // 20ms
#define SAMPLES_PER_BATCH SAMPLE_HZ           // 1초 = 50행
#define MEASURE_TASK_PRIORITY 4
#define UPLINK_TASK_PRIORITY 1
#define PRINTER_TASK_PRIORITY 1
#define MEASURE_TASK_STACK 6144
#define UPLINK_TASK_STACK 12288
#define PRINTER_TASK_STACK 4096
#define PRINT_QUEUE_DEPTH 16

// ---------------------------------------------------------------- MPU-6050 설정
// P01 기준. 기본 ±2g는 착지 충격에서 잘리므로 ±8g를 쓴다.
#define MPU_REG_PWR_MGMT_1 0x6B
#define MPU_REG_SMPLRT_DIV 0x19
#define MPU_REG_CONFIG 0x1A
#define MPU_REG_GYRO_CONFIG 0x1B
#define MPU_REG_ACCEL_CONFIG 0x1C
#define MPU_REG_ACCEL_XOUT_H 0x3B
#define MPU_REG_WHO_AM_I 0x75
#define MPU_VAL_PWR_MGMT_1 0x01       // 잠자기 해제, 자이로 X 클럭
#define MPU_VAL_CONFIG 0x03           // DLPF 약 44Hz
#define MPU_VAL_SMPLRT_DIV 19         // 1kHz / (1+19) = 50Hz
#define MPU_VAL_GYRO_CONFIG 0x08      // ±500 deg/s, 65.5 LSB/(deg/s)
#define MPU_VAL_ACCEL_CONFIG 0x10     // ±8g, 4096 LSB/g
#define MPU_BURST_LEN 14
#define MPU_REINIT_FAILURES 20        // 연속 실패 20회부터 재초기화 시도
#define MPU_REINIT_INTERVAL_MS 1000   // 1초에 한 번만 재시도(측정 간격 보호)

// ---------------------------------------------------------------- network / uplink
// NTP는 Wi-Fi가 붙은 뒤 한 번만 기준점을 잡고, 이후 흐른 시간은 esp_timer로 잰다.
#define NTP_SERVER_1 "pool.ntp.org"
#define NTP_SERVER_2 "time.google.com"
#define NTP_SYNC_EPOCH_MIN 1700000000LL   // 2023-11 이후면 동기화된 것으로 본다
#define WIFI_RETRY_MS 5000
#define HTTP_TIMEOUT_MS 5000              // 연결·응답 각각 5초
#define AUTH_RETRY_MS 5000                // 401/403은 5초 뒤 재시도
#define UPLINK_LOOP_MS 20
#define STATUS_LOG_INTERVAL_MS 10000

// 최근 묶음 보관: 대기 30개 + 전송 중 1개(in-flight는 덮어쓰지 않음).
#define BATCH_RING_CAPACITY 30
#define JSON_BUFFER_SIZE 8192
#define MAX_EVENTS_PER_BATCH 24
#define RETRY_BACKOFF_STEPS 4             // 1, 2, 4, 8초
#define RETRY_BACKOFF_1_MS 1000
#define RETRY_BACKOFF_2_MS 2000
#define RETRY_BACKOFF_4_MS 4000
#define RETRY_BACKOFF_8_MS 8000

// ---------------------------------------------------------------- edge rules (임시 기준값)
// P03: 측정으로 정한 값이 아니라 임시값이다. SENSOR_TEST CSV를 보고 조립한 사람이 고친다.
#define HEEL_ON 800
#define HEEL_OFF 400
#define BALL_ON 800
#define BALL_OFF 400
#define CONTACT_OFF_HOLD_MS 100           // heel_strike 전 "둘 다 떨어짐" 유지 시간
#define MIN_CONTACT_MS 100                // toe_off를 낼 최소 접지 시간
#define WORN_ON 300                       // 착용(하중) 판정 임시값
#define WORN_MIN_MS 3000                  // 1분 중 3초 이상 하중이면 worn=true
#define STILL_ACCEL_SPAN_G 0.08f          // 1초 가속도 크기 최댓값-최솟값 < 0.08g
#define STILL_GYRO_ABS_DPS 10.0f          // 1초 자이로 세 축 |값| < 10 deg/s
#define NO_MOTION_S 120                   // 무동작 신호 임시 기준(2분)
#define RECENT_LOAD_WINDOW_US 10000000LL  // 최근 10초 안에 하중이 있었을 때만 no_motion

// 환산 상수(원시 정수는 그대로 전송하고, 펌웨어 내부 판정에만 쓴다)
#define ACCEL_LSB_PER_G 4096.0f
#define GYRO_LSB_PER_DPS 65.5f
