#pragma once
// ESP32-C3 Super Mini 센서 계층: MPU-6050 raw I2C + FSR402 ADC 평균.
// 외부 라이브러리 없이 ESP32 코어의 Wire/Arduino API만 사용한다.

#include <Arduino.h>
#include <Wire.h>
#include <string.h>
#include <stdio.h>

#include "config.h"

struct SensorSample {
    uint64_t time_us;
    int16_t ax, ay, az;
    int16_t gx, gy, gz;
    uint16_t fsr_heel;
    uint16_t fsr_ball;
    bool imu_valid;
};

struct MpuInitInfo {
    bool wire_ok = false;
    bool who_ok = false;
    uint8_t who_am_i = 0;
    bool regs_ok = false;
    uint8_t pwr_mgmt_1 = 0;
    uint8_t config = 0;
    uint8_t smplrt_div = 255;
    uint8_t gyro_config = 0;
    uint8_t accel_config = 0;
};

class SensorBus {
public:
    void begin() {
        analogReadResolution(FSR_ADC_RESOLUTION);
        analogSetAttenuation(ADC_11db);
        Wire.begin(PIN_I2C_SDA, PIN_I2C_SCL, I2C_FREQ_HZ);
        Wire.setTimeOut(I2C_TIMEOUT_MS);
        i2c_count_ = scanI2c(i2c_found_, sizeof(i2c_found_) / sizeof(i2c_found_[0]));
        last_reinit_ms_ = millis();
        healthy_ = false;
        failure_count_ = 0;
        // 부팅 직후 한 번 초기화한다. 실패해도 측정 작업은 FSR을 계속 읽는다.
        initMpu();
    }

    // I2C에서 응답한 주소 목록(부팅 로그용)
    size_t i2cFound(uint8_t *out, size_t cap) const {
        const size_t n = i2c_count_ < cap ? i2c_count_ : cap;
        for (size_t i = 0; i < n; ++i) out[i] = i2c_found_[i];
        return n;
    }

    const MpuInitInfo &info() const { return info_; }
    bool mpuHealthy() const { return healthy_; }

    // FSR 4회 평균(0~4095). 실패를 값으로 속이지 않기 위해 원시 ADC를 그대로 평균만 한다.
    static uint16_t readFsr(uint8_t pin) {
        uint32_t sum = 0;
        for (uint8_t i = 0; i < FSR_OVERSAMPLE; ++i) sum += static_cast<uint32_t>(analogRead(pin));
        return static_cast<uint16_t>((sum + (FSR_OVERSAMPLE / 2U)) / FSR_OVERSAMPLE);
    }

    // 성공하면 true. 실패하면 false이며 호출자는 그 행의 IMU 6값을 null로 보내야 한다.
    bool readImu(uint32_t now_ms, int16_t &ax, int16_t &ay, int16_t &az,
                 int16_t &gx, int16_t &gy, int16_t &gz) {
        if (!healthy_) {
            if (static_cast<uint32_t>(now_ms - last_reinit_ms_) >= static_cast<uint32_t>(MPU_REINIT_INTERVAL_MS)) {
                last_reinit_ms_ = now_ms;
                // 버스가 응답하지 않으면 긴 재시도 루프를 돌지 않고 1초 뒤로 미룬다.
                if (probeMpu()) initMpu();
            }
            return false;
        }

        uint8_t raw[MPU_BURST_LEN];
        if (!readRegs(MPU_REG_ACCEL_XOUT_H, raw, MPU_BURST_LEN)) {
            if (failure_count_ < 255) failure_count_++;
            if (failure_count_ >= MPU_REINIT_FAILURES) {
                healthy_ = false;
                last_reinit_ms_ = now_ms;
            }
            return false;
        }
        failure_count_ = 0;
        ax = static_cast<int16_t>((static_cast<uint16_t>(raw[0]) << 8) | raw[1]);
        ay = static_cast<int16_t>((static_cast<uint16_t>(raw[2]) << 8) | raw[3]);
        az = static_cast<int16_t>((static_cast<uint16_t>(raw[4]) << 8) | raw[5]);
        // raw[6..7] 온도는 버린다.
        gx = static_cast<int16_t>((static_cast<uint16_t>(raw[8]) << 8) | raw[9]);
        gy = static_cast<int16_t>((static_cast<uint16_t>(raw[10]) << 8) | raw[11]);
        gz = static_cast<int16_t>((static_cast<uint16_t>(raw[12]) << 8) | raw[13]);
        return true;
    }

private:
    size_t scanI2c(uint8_t *out, size_t cap) {
        size_t n = 0;
        for (uint8_t addr = 0x08; addr <= 0x77; ++addr) {
            Wire.beginTransmission(addr);
            if (Wire.endTransmission() == 0) {
                if (n < cap) out[n] = addr;
                n++;
            }
        }
        return n;
    }

    bool probeMpu() {
        Wire.beginTransmission(MPU6050_ADDR);
        return Wire.endTransmission() == 0;
    }

    bool writeReg(uint8_t reg, uint8_t value) {
        Wire.beginTransmission(MPU6050_ADDR);
        Wire.write(reg);
        Wire.write(value);
        return Wire.endTransmission() == 0;
    }

    bool readRegs(uint8_t reg, uint8_t *buf, size_t len) {
        Wire.beginTransmission(MPU6050_ADDR);
        Wire.write(reg);
        if (Wire.endTransmission(false) != 0) return false;
        const size_t got = Wire.requestFrom(static_cast<uint8_t>(MPU6050_ADDR), len);
        if (got != len) {
            while (Wire.available()) (void)Wire.read();
            return false;
        }
        for (size_t i = 0; i < len; ++i) {
            const int v = Wire.read();
            if (v < 0) return false;
            buf[i] = static_cast<uint8_t>(v);
        }
        return true;
    }

    bool initMpu() {
        info_ = MpuInitInfo{};
        info_.wire_ok = probeMpu();
        if (!info_.wire_ok) {
            healthy_ = false;
            failure_count_ = MPU_REINIT_FAILURES;
            return false;
        }

        uint8_t who = 0;
        if (readRegs(MPU_REG_WHO_AM_I, &who, 1)) {
            info_.who_am_i = who;
            info_.who_ok = (who == 0x68);
        } else {
            info_.who_am_i = 0;
            info_.who_ok = false;
        }
        // WHO_AM_I가 0x68이 아니어도 호환 칩일 수 있으므로 경고만 하고 계속한다.

        bool writes_ok = true;
        writes_ok &= writeReg(MPU_REG_PWR_MGMT_1, MPU_VAL_PWR_MGMT_1);
        writes_ok &= writeReg(MPU_REG_CONFIG, MPU_VAL_CONFIG);
        writes_ok &= writeReg(MPU_REG_SMPLRT_DIV, MPU_VAL_SMPLRT_DIV);
        writes_ok &= writeReg(MPU_REG_GYRO_CONFIG, MPU_VAL_GYRO_CONFIG);
        writes_ok &= writeReg(MPU_REG_ACCEL_CONFIG, MPU_VAL_ACCEL_CONFIG);

        uint8_t rb[5] = {0, 0, 0, 0, 0};
        bool reads_ok = true;
        reads_ok &= readRegs(MPU_REG_PWR_MGMT_1, &rb[0], 1);
        reads_ok &= readRegs(MPU_REG_CONFIG, &rb[1], 1);
        reads_ok &= readRegs(MPU_REG_SMPLRT_DIV, &rb[2], 1);
        reads_ok &= readRegs(MPU_REG_GYRO_CONFIG, &rb[3], 1);
        reads_ok &= readRegs(MPU_REG_ACCEL_CONFIG, &rb[4], 1);

        info_.pwr_mgmt_1 = rb[0];
        info_.config = rb[1];
        info_.smplrt_div = rb[2];
        info_.gyro_config = rb[3];
        info_.accel_config = rb[4];
        info_.regs_ok = writes_ok && reads_ok &&
                        rb[0] == MPU_VAL_PWR_MGMT_1 &&
                        rb[1] == MPU_VAL_CONFIG &&
                        rb[2] == MPU_VAL_SMPLRT_DIV &&
                        rb[3] == MPU_VAL_GYRO_CONFIG &&
                        rb[4] == MPU_VAL_ACCEL_CONFIG;

        healthy_ = info_.regs_ok;
        failure_count_ = healthy_ ? 0 : MPU_REINIT_FAILURES;
        return healthy_;
    }

    uint8_t i2c_found_[8] = {0};
    size_t i2c_count_ = 0;
    MpuInitInfo info_ = {};
    bool healthy_ = false;
    uint8_t failure_count_ = 0;
    uint32_t last_reinit_ms_ = 0;
};
