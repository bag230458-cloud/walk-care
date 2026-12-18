#pragma once
// P02: Wi-Fi, NTP 기준점, 1초 묶음 HTTP 전송, 재전송·재연결.
// 측정 작업과 공유하는 것은 짧은 임계구역의 시계/보관함/통계뿐이다.

#include <Arduino.h>
#include <WiFi.h>
#include <WiFiClientSecure.h>
#include <HTTPClient.h>
#include <time.h>
#include <sys/time.h>
#include <string.h>
#include <stdio.h>
#include <freertos/FreeRTOS.h>
#include <freertos/task.h>
#include <freertos/semphr.h>
#include <esp_timer.h>
#include <esp_system.h>

#include "config.h"
#include "batch.h"

// ---------------------------------------------------------------- shared clock
static portMUX_TYPE g_clock_mux = portMUX_INITIALIZER_UNLOCKED;
static bool g_ntp_valid = false;
static uint64_t g_ntp_base_ms = 0;
static int64_t g_ntp_base_us = 0;

static void clockSnapshot(bool &valid, uint64_t &base_ms, int64_t &base_us) {
    portENTER_CRITICAL(&g_clock_mux);
    valid = g_ntp_valid;
    base_ms = g_ntp_base_ms;
    base_us = g_ntp_base_us;
    portEXIT_CRITICAL(&g_clock_mux);
}

// ---------------------------------------------------------------- shared statistics
static volatile int g_rssi_cached = 0;
static volatile uint32_t g_ring_overflow_drops = 0;
static volatile uint32_t g_json_overflow_drops = 0;
static volatile uint32_t g_max_sample_gap_ms = 0;
static volatile uint32_t g_mpu_fail_total = 0;

// ---------------------------------------------------------------- shared batch store
// 대기 30개 + 전송 중 1개. in-flight는 uplink 작업 안에 복사되므로 store가 덮어쓰지 않는다.
static BatchRing g_store;
static SemaphoreHandle_t g_store_mutex = nullptr;

static void storeInit() {
    g_store.clear();
    if (g_store_mutex == nullptr) g_store_mutex = xSemaphoreCreateMutex();
}

static void storePush(const Batch &b, bool &dropped_oldest) {
    dropped_oldest = false;
    if (g_store_mutex == nullptr) return;
    if (xSemaphoreTake(g_store_mutex, portMAX_DELAY) == pdTRUE) {
        dropped_oldest = g_store.push(b);
        xSemaphoreGive(g_store_mutex);
    }
}

static bool storePop(Batch &out) {
    bool ok = false;
    if (g_store_mutex == nullptr) return false;
    if (xSemaphoreTake(g_store_mutex, portMAX_DELAY) == pdTRUE) {
        ok = g_store.pop(out);
        xSemaphoreGive(g_store_mutex);
    }
    return ok;
}

static uint16_t storePendingCount() {
    uint16_t n = 0;
    if (g_store_mutex == nullptr) return 0;
    if (xSemaphoreTake(g_store_mutex, portMAX_DELAY) == pdTRUE) {
        n = g_store.count();
        xSemaphoreGive(g_store_mutex);
    }
    return n;
}

// ---------------------------------------------------------------- HTTP helpers
struct UplinkCounters {
    uint32_t stored = 0;
    uint32_t duplicate = 0;
    uint32_t consent_withdrawn = 0;
    uint32_t bad_request = 0;
    uint32_t auth_errors = 0;
    uint32_t retry_events = 0;
    uint32_t last_http = 0;
    uint32_t last_terminal_seq = 0;
};

static uint32_t retryBackoffMs(uint8_t step) {
    switch (step) {
        case 0: return RETRY_BACKOFF_1_MS;
        case 1: return RETRY_BACKOFF_2_MS;
        case 2: return RETRY_BACKOFF_4_MS;
        default: return RETRY_BACKOFF_8_MS;
    }
}

static int httpPostJson(bool use_https,
                        WiFiClient &plain_client,
                        WiFiClientSecure &secure_client,
                        const char *json,
                        size_t len,
                        char *body_out,
                        size_t body_cap) {
    if (body_out && body_cap) body_out[0] = '\0';
    HTTPClient http;
    http.setReuse(true);
    http.setConnectTimeout(HTTP_TIMEOUT_MS);
    http.setTimeout(HTTP_TIMEOUT_MS);
    const bool begun = use_https ? http.begin(secure_client, SERVER_URL)
                                 : http.begin(plain_client, SERVER_URL);
    if (!begun) return -1001;
    http.addHeader("Content-Type", "application/json");
    http.addHeader("X-Device-Key", DEVICE_KEY);
    const int status = http.POST(reinterpret_cast<uint8_t *>(const_cast<char *>(json)), len);
    if (status > 0 && body_out && body_cap) {
        const String payload = http.getString();
        const size_t n = payload.length() < (body_cap - 1) ? payload.length() : (body_cap - 1);
        memcpy(body_out, payload.c_str(), n);
        body_out[n] = '\0';
    }
    http.end();
    return status;
}

static void logUplinkStatus(bool wifi_up, int rssi, bool ntp_valid, bool has_inflight,
                            const Batch &inflight, const UplinkCounters &c) {
    const uint32_t ring_drops = g_ring_overflow_drops;
    const uint32_t json_drops = g_json_overflow_drops;
    const uint32_t drops = ring_drops + json_drops + c.bad_request;
    const uint32_t queued = static_cast<uint32_t>(storePendingCount()) + (has_inflight ? 1U : 0U);
    const uint32_t ok_count = c.stored + c.duplicate;
    const bool clock_up = ntp_valid || g_ntp_valid;
    Serial.printf("# NET wifi=%s rssi=%d clock=%s last_seq=%lu queued=%lu inflight=%u ok=%lu dup=%lu retry=%lu drop=%lu(ring=%lu,json=%lu,400=%lu) http=%lu heap=%lu min_heap=%lu max_dt_ms=%lu mpu_fail=%lu\n",
                  wifi_up ? "up" : "down",
                  rssi,
                  clock_up ? "ntp" : "uptime",
                  static_cast<unsigned long>(c.last_terminal_seq),
                  static_cast<unsigned long>(queued),
                  has_inflight ? 1U : 0U,
                  static_cast<unsigned long>(ok_count),
                  static_cast<unsigned long>(c.duplicate),
                  static_cast<unsigned long>(c.retry_events + c.auth_errors),
                  static_cast<unsigned long>(drops),
                  static_cast<unsigned long>(ring_drops),
                  static_cast<unsigned long>(json_drops),
                  static_cast<unsigned long>(c.bad_request),
                  static_cast<unsigned long>(c.last_http),
                  static_cast<unsigned long>(ESP.getFreeHeap()),
                  static_cast<unsigned long>(ESP.getMinFreeHeap()),
                  static_cast<unsigned long>(g_max_sample_gap_ms),
                  static_cast<unsigned long>(g_mpu_fail_total));
    if (has_inflight) {
        // in-flight seq를 로그에 함께 남겨 401/5xx 때 어느 묶음이 막혀 있는지 알 수 있게 한다.
        Serial.printf("# NET inflight_seq=%lu\n", static_cast<unsigned long>(inflight.seq));
    }
}

static void uplinkTask(void *param) {
    (void)param;

    const bool use_https = (strncmp(SERVER_URL, "https://", 8) == 0);
    WiFiClient plain_client;
    WiFiClientSecure secure_client;
    if (use_https) {
        if (strlen(ROOT_CA) > 0) {
            secure_client.setCACert(ROOT_CA);
        } else {
            secure_client.setInsecure();
            Serial.println("# WARN https:// with empty ROOT_CA: certificate verification disabled");
        }
    }

    WiFi.mode(WIFI_STA);
    WiFi.setAutoReconnect(true);
    WiFi.persistent(false);
    WiFi.setSleep(false);
    uint32_t last_wifi_attempt_ms = 0;
    bool wifi_started = false;
    bool ntp_started = false;
    bool ntp_local_valid = false;
    bool wifi_was_up = false;

    storeInit();

    Batch inflight = {};
    bool has_inflight = false;
    uint8_t retry_step = 0;
    uint32_t next_attempt_ms = 0;
    uint32_t last_status_ms = 0;
    UplinkCounters c = {};

    static char json_buf[JSON_BUFFER_SIZE];
    char body[512];

    for (;;) {
        const uint32_t now = millis();

        // ---- Wi-Fi: 측정 작업과 별개로 여기서만 연결을 관리한다.
        if (WiFi.status() != WL_CONNECTED) {
            if (!wifi_started || static_cast<uint32_t>(now - last_wifi_attempt_ms) >= static_cast<uint32_t>(WIFI_RETRY_MS)) {
                last_wifi_attempt_ms = now;
                wifi_started = true;
                Serial.println("# wifi: connecting...");
                WiFi.disconnect();
                WiFi.begin(WIFI_SSID, WIFI_PASS);
            }
            wifi_was_up = false;
        } else {
            g_rssi_cached = WiFi.RSSI();
            if (!wifi_was_up) {
                wifi_was_up = true;
                Serial.printf("# wifi: connected rssi=%d\n", static_cast<int>(WiFi.RSSI()));
            }
            if (!ntp_started) {
                ntp_started = true;
                configTime(0, 0, NTP_SERVER_1, NTP_SERVER_2);
            }
        }

        // ---- NTP 기준점은 부팅 후 처음 한 번만 잡는다. 이후 흐른 시간은 esp_timer로 잰다.
        if (wifi_was_up && ntp_started && !ntp_local_valid) {
            struct timeval tv;
            if (gettimeofday(&tv, nullptr) == 0 && tv.tv_sec >= NTP_SYNC_EPOCH_MIN) {
                const int64_t up = esp_timer_get_time();
                const uint64_t base_ms = static_cast<uint64_t>(tv.tv_sec) * 1000ULL +
                                         static_cast<uint64_t>(tv.tv_usec / 1000);
                portENTER_CRITICAL(&g_clock_mux);
                g_ntp_valid = true;
                g_ntp_base_ms = base_ms;
                g_ntp_base_us = up;
                portEXIT_CRITICAL(&g_clock_mux);
                ntp_local_valid = true;
                Serial.println("# clock: ntp synced; next batch uses ntp");
            }
        }

        // ---- 전송: in-flight가 없으면 보관함에서 가장 오래된 것을 꺼낸다.
        if (WiFi.status() == WL_CONNECTED) {
            if (!has_inflight) {
                if (storePop(inflight)) {
                    has_inflight = true;
                    next_attempt_ms = millis();
                }
            }

            if (has_inflight && static_cast<int32_t>(millis() - next_attempt_ms) >= 0) {
                const size_t len = buildBatchJson(inflight, DEVICE_ID, SIDE, FW_VERSION,
                                                  json_buf, sizeof(json_buf));
                if (len == 0) {
                    // 잘린 JSON을 보내지 않는다. 이 묶음은 버리고 센다.
                    g_json_overflow_drops = g_json_overflow_drops + 1;
                    c.last_http = 0;
                    c.last_terminal_seq = inflight.seq;
                    Serial.printf("# drop seq=%lu: json buffer overflow\n",
                                  static_cast<unsigned long>(inflight.seq));
                    has_inflight = false;
                    retry_step = 0;
                    next_attempt_ms = millis();
                } else {
                    const int status = httpPostJson(use_https, plain_client, secure_client,
                                                    json_buf, len, body, sizeof(body));
                    const uint32_t now2 = millis();
                    if (status > 0) c.last_http = static_cast<uint32_t>(status);
                    else c.last_http = 0;
                    const IngestVerdict verdict = classifyIngestResponse(status, body);

                    switch (verdict.action) {
                        case INGEST_ACK_STORED:
                        case INGEST_ACK_DUPLICATE: {
                            if (verdict.action == INGEST_ACK_DUPLICATE) c.duplicate++;
                            else c.stored++;
                            c.last_terminal_seq = inflight.seq;
                            int64_t server_ms = 0;
                            if (jsonFindInt64(body, "\"server_ms\"", &server_ms)) {
                                // server_ms는 시계 차이 로그용으로만 쓴다(시각 보정에 되먹이지 않음).
                                Serial.printf("# ack seq=%lu %s server_ms=%lld\n",
                                              static_cast<unsigned long>(inflight.seq),
                                              verdict.action == INGEST_ACK_DUPLICATE ? "duplicate" : "stored",
                                              static_cast<long long>(server_ms));
                            }
                            has_inflight = false;
                            retry_step = 0;
                            next_attempt_ms = now2;
                            break;
                        }
                        case INGEST_DROP_WITHDRAWN:
                            c.consent_withdrawn++;
                            c.last_terminal_seq = inflight.seq;
                            Serial.printf("# drop seq=%lu: stored=false (consent withdrawn); do not resend\n",
                                          static_cast<unsigned long>(inflight.seq));
                            has_inflight = false;
                            retry_step = 0;
                            next_attempt_ms = now2;
                            break;
                        case INGEST_DROP_BAD_REQUEST: {
                            char code[40] = "?";
                            jsonFindString(body, "\"code\"", code, sizeof(code));
                            c.bad_request++;
                            c.last_terminal_seq = inflight.seq;
                            Serial.printf("# drop seq=%lu: HTTP 400 code=%s\n",
                                          static_cast<unsigned long>(inflight.seq), code);
                            has_inflight = false;
                            retry_step = 0;
                            next_attempt_ms = now2;
                            break;
                        }
                        case INGEST_AUTH_RETRY:
                            c.auth_errors++;
                            Serial.printf("# retry seq=%lu: HTTP %d; check DEVICE_KEY (wait 5s)\n",
                                          static_cast<unsigned long>(inflight.seq), status);
                            next_attempt_ms = now2 + AUTH_RETRY_MS;
                            break;
                        case INGEST_RETRY_UNKNOWN:
                            c.retry_events++;
                            // 200인데 본문을 해석할 수 없으면 성공으로 단정하지 않고 backoff 재시도한다.
                            {
                                const uint32_t delay = retryBackoffMs(retry_step);
                                if (retry_step + 1 < RETRY_BACKOFF_STEPS) retry_step++;
                                next_attempt_ms = now2 + delay;
                                Serial.printf("# retry seq=%lu: HTTP 200 unrecognized body (wait %lums)\n",
                                              static_cast<unsigned long>(inflight.seq),
                                              static_cast<unsigned long>(delay));
                            }
                            break;
                        case INGEST_RETRY_BACKOFF:
                        default: {
                            c.retry_events++;
                            const uint32_t delay = retryBackoffMs(retry_step);
                            if (retry_step + 1 < RETRY_BACKOFF_STEPS) retry_step++;
                            next_attempt_ms = now2 + delay;
                            Serial.printf("# retry seq=%lu: HTTP %d (wait %lums)\n",
                                          static_cast<unsigned long>(inflight.seq), status,
                                          static_cast<unsigned long>(delay));
                            break;
                        }
                    }
                }
            }
        }

        if (static_cast<uint32_t>(millis() - last_status_ms) >= static_cast<uint32_t>(STATUS_LOG_INTERVAL_MS)) {
            last_status_ms = millis();
            logUplinkStatus(WiFi.status() == WL_CONNECTED, WiFi.status() == WL_CONNECTED ? WiFi.RSSI() : 0,
                            ntp_local_valid, has_inflight, inflight, c);
        }

        vTaskDelay(pdMS_TO_TICKS(UPLINK_LOOP_MS));
    }
}

static void startUplinkTask() {
    storeInit();
    xTaskCreate(uplinkTask, "uplink", UPLINK_TASK_STACK, nullptr, UPLINK_TASK_PRIORITY, nullptr);
}
