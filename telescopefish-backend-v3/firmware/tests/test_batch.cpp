// 합성 묶음으로 JSON·보관함·응답 분류를 시험한다 — 실제 서버/보드 응답이 아니다.
#include <cstdio>
#include <cstdint>
#include <cstring>
#include <string>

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

static Batch makeBatch(uint32_t seq) {
    Batch b = {};
    b.boot = 2847153921U;
    b.seq = seq;
    b.sample_count = 1;
    b.clock = CLOCK_NTP;
    b.t0_ms = 1797609600000ULL;
    b.rssi = -61;
    b.samples[0] = {0, 1, 2, 3, 4, 5, 6, 7, 8, 1};
    return b;
}

static void test_spec_example_json() {
    Batch b = {};
    b.boot = 2847153921U;
    b.seq = 1834;
    b.sample_count = 2;
    b.clock = CLOCK_NTP;
    b.t0_ms = 1797609600000ULL;
    b.rssi = -61;
    b.samples[0] = {0, 78, -21, 4052, 6, -20, 4, 1830, 240, 1};
    b.samples[1] = {20, 0, 0, 0, 0, 0, 0, 1902, 260, 0};
    b.event_count = 3;
    b.events[0] = {GAIT_EVENT_HEEL_STRIKE, 120};
    b.events[1] = {GAIT_EVENT_BALL_LOAD, 260};
    b.events[2] = {GAIT_EVENT_TOE_OFF, 640};
    b.has_minute = 1;
    b.minute = {1797609540000ULL, 34, 12, 1};
    b.has_alert = 0;

    char out[JSON_BUFFER_SIZE];
    const size_t n = buildBatchJson(b, "SL01-L", 'L', "1.0.0", out, sizeof(out));
    const std::string expected =
        "{\"device_id\":\"SL01-L\",\"side\":\"L\",\"fw\":\"1.0.0\",\"boot\":2847153921,\"hz\":50,"
        "\"seq\":1834,\"t0_ms\":1797609600000,\"clock\":\"ntp\",\"rssi\":-61,"
        "\"samples\":[[0,78,-21,4052,6,-20,4,1830,240],[20,null,null,null,null,null,null,1902,260]],"
        "\"events\":[{\"type\":\"heel_strike\",\"t\":120},{\"type\":\"ball_load\",\"t\":260},{\"type\":\"toe_off\",\"t\":640}],"
        "\"minute\":{\"start_ms\":1797609540000,\"steps\":34,\"still_s\":12,\"worn\":true},\"alert\":null}";
    CHECK(n > 0);
    CHECK(std::string(out) == expected);
    std::printf("PASS test_spec_example_json: bytes=%zu\n", n);
}

static void test_uptime_alert_and_64bit() {
    Batch b = {};
    b.boot = 4294967295U;
    b.seq = 3;
    b.sample_count = 1;
    b.clock = CLOCK_UPTIME;
    b.t0_ms = 9007199254740993ULL;  // 2^53+1: printf 부동소수점/정밀도 없이 그대로 나와야 함
    b.rssi = 0;
    b.samples[0] = {0, 0, 0, 4096, 0, 0, 0, 500, 500, 1};
    b.has_alert = 1;
    b.alert_still_s = 120;

    char out[JSON_BUFFER_SIZE];
    const size_t n = buildBatchJson(b, "SL01-R", 'R', FW_VERSION, out, sizeof(out));
    CHECK(n > 0);
    CHECK(std::strstr(out, "\"t0_ms\":9007199254740993") != nullptr);
    CHECK(std::strstr(out, "\"boot\":4294967295") != nullptr);
    CHECK(std::strstr(out, "\"clock\":\"uptime\"") != nullptr);
    CHECK(std::strstr(out, "\"minute\":null") != nullptr);
    CHECK(std::strstr(out, "\"alert\":{\"type\":\"no_motion\",\"still_s\":120}") != nullptr);
    std::printf("PASS test_uptime_alert_and_64bit: bytes=%zu\n", n);
}

static void test_overflow_never_truncates() {
    Batch b = makeBatch(1);
    for (uint8_t i = 0; i < SAMPLES_PER_BATCH; ++i) {
        b.samples[i] = {static_cast<uint16_t>(i * 20), -32768, 32767, -1, 1, -2, 2, 4095, 4095, 1};
    }
    b.sample_count = SAMPLES_PER_BATCH;
    char tiny[80];
    tiny[0] = 'X';
    CHECK(buildBatchJson(b, "SL01-L", 'L', FW_VERSION, tiny, sizeof(tiny)) == 0);
    // 실패 시에도 호출자는 이 버퍼를 전송하지 않는다. 함수가 0을 돌려준 것만 확인한다.

    char okbuf[JSON_BUFFER_SIZE];
    const size_t n = buildBatchJson(b, "SL01-L", 'L', FW_VERSION, okbuf, sizeof(okbuf));
    CHECK(n > 0 && n < sizeof(okbuf));
    CHECK(okbuf[n] == '\0');
    std::printf("PASS test_overflow_never_truncates: 50-row bytes=%zu\n", n);
}

static void test_json_escaping() {
    Batch b = makeBatch(1);
    char out[JSON_BUFFER_SIZE];
    const size_t n = buildBatchJson(b, "A\"B\\C\n", 'L', "1.0.0", out, sizeof(out));
    CHECK(n > 0);
    CHECK(std::strstr(out, "\"device_id\":\"A\\\"B\\\\C\\n\"") != nullptr);
    std::printf("PASS test_json_escaping\n");
}

static void test_ring_capacity_and_drop() {
    BatchRing ring;
    ring.clear();
    CHECK(ring.count() == 0);
    for (uint32_t i = 1; i <= 30; ++i) {
        const bool dropped = ring.push(makeBatch(i));
        CHECK(!dropped);
    }
    CHECK(ring.count() == 30);
    const bool dropped = ring.push(makeBatch(31));
    CHECK(dropped);              // 가장 오래된 seq=1을 버림
    CHECK(ring.count() == 30);
    Batch out;
    CHECK(ring.pop(out));
    CHECK(out.seq == 2);         // 가장 오래된 대기 묶음
    for (uint32_t expect = 3; expect <= 31; ++expect) {
        CHECK(ring.pop(out));
        CHECK(out.seq == expect);
    }
    CHECK(!ring.pop(out));
    CHECK(ring.count() == 0);
    std::printf("PASS test_ring_capacity_and_drop: capacity=30, dropped_oldest_on_31st\n");
}

static void test_response_classification() {
    CHECK(classifyIngestResponse(200, "{\"stored\": true, \"seq\": 1834, \"duplicate\": false, \"server_ms\": 1797609601042}").action == INGEST_ACK_STORED);
    CHECK(classifyIngestResponse(200, "{\"stored\":true,\"duplicate\":true}").action == INGEST_ACK_DUPLICATE);
    CHECK(classifyIngestResponse(200, "{\"stored\": false, \"reason\": \"consent_withdrawn\"}").action == INGEST_DROP_WITHDRAWN);
    CHECK(classifyIngestResponse(200, "not json").action == INGEST_RETRY_UNKNOWN);
    CHECK(classifyIngestResponse(400, "{\"error\":{\"code\":\"VALIDATION\"}}").action == INGEST_DROP_BAD_REQUEST);
    CHECK(classifyIngestResponse(401, "{\"error\":{\"code\":\"UNAUTHORIZED\"}}").action == INGEST_AUTH_RETRY);
    CHECK(classifyIngestResponse(403, "{\"error\":{\"code\":\"FORBIDDEN\"}}").action == INGEST_AUTH_RETRY);
    CHECK(classifyIngestResponse(429, "").action == INGEST_RETRY_BACKOFF);
    CHECK(classifyIngestResponse(500, "").action == INGEST_RETRY_BACKOFF);
    CHECK(classifyIngestResponse(503, "").action == INGEST_RETRY_BACKOFF);
    CHECK(classifyIngestResponse(-11, "").action == INGEST_RETRY_BACKOFF);

    char errcode[40] = {0};
    CHECK(jsonFindString("{\"error\":{\"code\":\"VALIDATION\",\"message\":\"bad\"}}", "\"code\"", errcode, sizeof(errcode)));
    CHECK(std::string(errcode) == "VALIDATION");
    int64_t server_ms = 0;
    CHECK(jsonFindInt64("{\"server_ms\": 1797609601042}", "\"server_ms\"", &server_ms));
    CHECK(server_ms == 1797609601042LL);
    CHECK(jsonFindInt64("{\"server_ms\": -12}", "\"server_ms\"", &server_ms));
    CHECK(server_ms == -12LL);
    std::printf("PASS test_response_classification\n");
}

int main() {
    std::printf("=== 합성 묶음 시험: 실제 서버 응답 아님 ===\n");
    test_spec_example_json();
    test_uptime_alert_and_64bit();
    test_overflow_never_truncates();
    test_json_escaping();
    test_ring_capacity_and_drop();
    test_response_classification();
    std::printf("=== %d checks, %d failures ===\n", g_checks, g_failures);
    return g_failures == 0 ? 0 : 1;
}
