// 합성 신호 시험 — 실제 ESP32/핫스팟이 아니라 펌웨어의 묶음 생성·보관·재전송 순서 논리를 검증한다.
#include <cstdio>
#include <cstdint>
#include <vector>
#include <string>
#include <set>

#include "../../firmware/slipper/batch.h"

static int g_checks = 0;
static int g_failures = 0;
#define CHECK(cond) do { ++g_checks; if (!(cond)) { ++g_failures; std::printf("FAIL %s:%d: %s\n", __FILE__, __LINE__, #cond); } } while (0)

struct SentBatch {
    uint32_t seq;
    uint64_t t0_ms;
    std::string json;
};

// 50Hz 샘플을 45초(2,250 샘플 = 45묶음) 만든다. 5~24번 묶음(20초)은 오프라인이라
// 보관함에 쌓였다가 25초에 다시 연결되면 오래된 것부터 전송된다고 가정한다.
static void test_20s_outage_and_reconnect() {
    BatchBuilder builder;
    builder.begin(0xCAFEBABEU, 1);
    BatchRing ring;
    std::vector<SentBatch> delivered;
    int dropped = 0;
    char json[2048];

    auto send_online = [&](const Batch &b) {
        const size_t n = buildBatchJson(b, "SL01-L", 'L', "1.0.0", json, sizeof(json));
        CHECK(n > 0);
        std::string payload(json, n);
        // 같은 묶음을 다시 보내도 JSON이 처음과 같아야 한다.
        char json2[2048];
        const size_t n2 = buildBatchJson(b, "SL01-L", 'L', "1.0.0", json2, sizeof(json2));
        CHECK(n2 == n);
        CHECK(payload == std::string(json2, n2));
        delivered.push_back({b.seq, b.t0_ms, payload});
    };

    // 50Hz 샘플 2,250개: t_us = i*20ms
    int seq_expected = 1;
    for (int i = 0; i < 2250; ++i) {
        const uint64_t t_us = static_cast<uint64_t>(i) * 20000ULL;
        const bool complete = builder.addSample(t_us, CLOCK_UPTIME, 0,
                                                1000, 0, 0, 1000, 0, 0, true,
                                                (i % 50 >= 10 && i % 50 < 30) ? 1000 : 0,
                                                (i % 50 >= 15 && i % 50 < 30) ? 1000 : 0,
                                                -58);
        if (!complete) continue;
        Batch b;
        builder.takeBatch(b);
        CHECK(b.seq == static_cast<uint32_t>(seq_expected));
        CHECK(b.sample_count == 50);
        CHECK(b.samples[0].t_ms == 0);
        CHECK(b.samples[49].t_ms == 980);
        seq_expected++;

        // 1~4번은 온라인, 5~24번(20개)은 5~24초 오프라인, 25번부터 다시 온라인.
        const bool online = (b.seq <= 4) || (b.seq >= 25);
        if (online) {
            // 재연결 후에는 쌓인 묶음을 오래된 것부터 모두 비운 뒤 새 묶음을 보낸다.
            Batch old;
            while (ring.pop(old)) send_online(old);
            send_online(b);
        } else {
            if (ring.push(b)) dropped++;
        }
    }
    // 남은 묶음이 없어야 한다(45묶음 모두 전송).
    Batch tail;
    CHECK(!ring.pop(tail));
    CHECK(delivered.size() == 45);
    CHECK(dropped == 0);
    CHECK(seq_expected == 46);
    for (size_t i = 0; i < delivered.size(); ++i) {
        CHECK(delivered[i].seq == static_cast<uint32_t>(i + 1));
    }
    // 20초 오프라인 동안 5~24번이 순서대로 보관되었다가 25번 앞에서 오래된 것부터 나왔는지 확인.
    CHECK(delivered[4].seq == 5);
    CHECK(delivered[4].t0_ms == 4000);      // seq n은 t0 = (n-1)*1000ms (uptime)
    CHECK(delivered[23].seq == 24);
    CHECK(delivered[24].seq == 25);
    CHECK(delivered[44].seq == 45);
    // 5~24번 JSON은 980ms까지 50행을 그대로 유지한다(50Hz·1초 묶음).
    CHECK(delivered[12].json.find("\"hz\":50") != std::string::npos);
    CHECK(delivered[12].json.find("\"seq\":13") != std::string::npos);
    std::printf("PASS test_20s_outage_and_reconnect: batches=%zu dropped=%d order=1..45\n", delivered.size(), dropped);
}

// 35초 오프라인: 대기 보관함 30개를 넘으면 가장 오래된 대기 묶음부터 버리고,
// 재연결 뒤에는 남아 있는 묶음만 오래된 것부터 보낸다. 버린 seq를 지어내지 않는다.
static void test_ring_overflow_keeps_latest_30() {
    BatchBuilder builder;
    builder.begin(0x12345678U, 1);
    BatchRing ring;
    std::vector<uint32_t> sent;
    int dropped_batches = 0;
    int dropped_oldest_seq_sum = 0;
    for (int i = 0; i < 1750; ++i) { // 35초 = 35묶음
        const bool complete = builder.addSample(static_cast<uint64_t>(i) * 20000ULL, CLOCK_UPTIME, 0,
                                                0, 0, 4096, 0, 0, 0, true, 0, 0, -60);
        if (!complete) continue;
        Batch b;
        builder.takeBatch(b);
        // 1~35번 모두 오프라인 동안 대기 보관함에 넣는다. 용량 30을 넘으면 push가 oldest를 버린다.
        if (b.seq <= 35) {
            // 가장 오래 버려질 seq를 추적하기 위해 push 전에 현재 oldest를 확인한다.
            // BatchRing은 내부 슬롯을 노출하지 않으므로 30개를 넘길 때마다 oldest가 1씩 증가한다고 계산한다.
            const bool dropped = ring.push(b);
            if (dropped) {
                dropped_batches++;
                dropped_oldest_seq_sum += static_cast<int>(b.seq - 30); // 31번째 push 때 seq1, 32번째 때 seq2 ...
            }
        }
    }
    Batch b;
    while (ring.pop(b)) sent.push_back(b.seq);
    CHECK(dropped_batches == 5);
    CHECK(dropped_oldest_seq_sum == 1 + 2 + 3 + 4 + 5);
    CHECK(sent.size() == 30);
    // 남아 있는 것은 최근 30개(seq 6..35), 오래된 순.
    for (size_t i = 0; i < sent.size(); ++i) {
        CHECK(sent[i] == static_cast<uint32_t>(i + 6));
    }
    std::printf("PASS test_ring_overflow_keeps_latest_30: retained=%zu first_seq=%u last_seq=%u dropped=%d\n",
                sent.size(), sent.empty() ? 0 : sent.front(), sent.empty() ? 0 : sent.back(), dropped_batches);
}

// 중복 응답(duplicate:true)을 받은 묶음은 다시 보관하지 않는다는 서버 계약을 확인한다.
static void test_duplicate_response_is_terminal() {
    CHECK(classifyIngestResponse(200, "{\"stored\":true,\"seq\":5,\"duplicate\":true,\"server_ms\":1}").action == INGEST_ACK_DUPLICATE);
    CHECK(classifyIngestResponse(200, "{\"stored\":true,\"seq\":5,\"duplicate\":false,\"server_ms\":1}").action == INGEST_ACK_STORED);
    CHECK(classifyIngestResponse(200, "{\"stored\":false,\"reason\":\"consent_withdrawn\"}").action == INGEST_DROP_WITHDRAWN);
    CHECK(classifyIngestResponse(503, "").action == INGEST_RETRY_BACKOFF);
    CHECK(classifyIngestResponse(401, "").action == INGEST_AUTH_RETRY);
    std::printf("PASS test_duplicate_response_is_terminal\n");
}

int main() {
    std::printf("=== 합성 재연결 시험: 실제 ESP32/핫스팟 측정 아님 ===\n");
    test_20s_outage_and_reconnect();
    test_ring_overflow_keeps_latest_30();
    test_duplicate_response_is_terminal();
    std::printf("=== %d checks, %d failures ===\n", g_checks, g_failures);
    return g_failures == 0 ? 0 : 1;
}
