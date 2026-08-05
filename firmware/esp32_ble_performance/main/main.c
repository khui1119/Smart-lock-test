#include <inttypes.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "cJSON.h"
#include "esp_err.h"
#include "esp_log.h"
#include "esp_timer.h"
#include "freertos/FreeRTOS.h"
#include "freertos/event_groups.h"
#include "freertos/task.h"
#include "host/ble_gap.h"
#include "host/ble_att.h"
#include "host/ble_gatt.h"
#include "host/ble_hs.h"
#include "host/ble_hs_adv.h"
#include "host/ble_hs_mbuf.h"
#include "host/ble_uuid.h"
#include "host/util/util.h"
#include "mbedtls/aes.h"
#include "nimble/nimble_port.h"
#include "nimble/nimble_port_freertos.h"
#include "nvs_flash.h"
#include "services/gap/ble_svc_gap.h"

#define BIT_SCAN_FOUND      BIT0
#define BIT_CONNECTED       BIT1
#define BIT_SERVICE_DONE    BIT2
#define BIT_CHR_DONE        BIT3
#define BIT_DSC_DONE        BIT4
#define BIT_WRITE_DONE      BIT5
#define BIT_NOTIFY_RX       BIT6
#define BIT_DISCONNECTED    BIT7
#define BIT_HOST_READY      BIT8
#define BIT_MTU_DONE        BIT9

#define COMPANY_ID 0x0FAA
#define RX_BUFFER_SIZE 512
#define COMMAND_LINE_SIZE 1024

static const char *TAG = "ble_perf";
static EventGroupHandle_t g_events;
static volatile bool g_stop_requested;
static volatile bool g_test_running;
static volatile bool g_connected;
static char g_session_id[40];
static char g_target[33];
static uint8_t g_auth_key[16];
static uint32_t g_scan_timeout_ms = 10000;
static uint32_t g_stage_timeout_ms = 10000;
static ble_addr_t g_peer_addr;
static uint16_t g_conn_handle = BLE_HS_CONN_HANDLE_NONE;
static int g_last_status;
static int8_t g_last_scan_rssi;
static uint16_t g_service_start;
static uint16_t g_service_end;
static uint16_t g_write_handle;
static uint16_t g_notify_handle;
static uint16_t g_cccd_handle;
static uint8_t g_write_properties;
static uint8_t g_notify_properties;
static uint8_t g_rx_buffer[RX_BUFFER_SIZE];
static size_t g_rx_length;

static const ble_uuid128_t g_service_uuid = BLE_UUID128_INIT(
    0xA6, 0xBC, 0xE5, 0x9A, 0xA4, 0xE5, 0x86, 0xB1,
    0xE8, 0xB7, 0x85, 0xE9, 0x00, 0x00, 0x01, 0x00);
static const ble_uuid128_t g_char1_uuid = BLE_UUID128_INIT(
    0xA6, 0xBC, 0xE5, 0x9A, 0xA4, 0xE5, 0x86, 0xB1,
    0xE8, 0xB7, 0x85, 0xE9, 0x01, 0x00, 0x01, 0x00);
static const ble_uuid128_t g_char2_uuid = BLE_UUID128_INIT(
    0xA6, 0xBC, 0xE5, 0x9A, 0xA4, 0xE5, 0x86, 0xB1,
    0xE8, 0xB7, 0x85, 0xE9, 0x02, 0x00, 0x01, 0x00);

typedef enum {
    TEST_TIMING,
    TEST_STABILITY,
    TEST_CYCLE,
    TEST_STRESS,
} test_type_t;

typedef struct {
    test_type_t type;
    uint32_t samples;
    uint32_t duration_seconds;
    uint32_t query_interval_ms;
    uint32_t rssi_interval_ms;
    bool auto_reconnect;
    uint32_t cycles;
    uint32_t cooldown_ms;
    uint32_t retries;
    uint32_t start_interval_ms;
    uint32_t min_interval_ms;
    uint32_t step_every;
} test_command_t;

typedef struct {
    double scan_ms;
    double connect_ms;
    double service_ms;
    double notify_ms;
    double auth_ms;
    double query_rtt_ms;
    double total_ms;
} timing_metrics_t;

static test_command_t g_command;

static void emit_json(cJSON *root)
{
    char *text = cJSON_PrintUnformatted(root);
    if (text != NULL) {
        printf("%s\n", text);
        fflush(stdout);
        cJSON_free(text);
    }
    cJSON_Delete(root);
}

static cJSON *event_root(const char *type)
{
    cJSON *root = cJSON_CreateObject();
    cJSON_AddStringToObject(root, "type", type);
    if (g_session_id[0] != '\0') {
        cJSON_AddStringToObject(root, "id", g_session_id);
    }
    return root;
}

static void emit_progress(const char *stage, const char *message)
{
    cJSON *root = event_root("progress");
    cJSON_AddStringToObject(root, "stage", stage);
    cJSON_AddStringToObject(root, "message", message);
    emit_json(root);
}

static void emit_error(const char *message, int code)
{
    cJSON *root = event_root("error");
    cJSON_AddStringToObject(root, "message", message);
    cJSON_AddNumberToObject(root, "code", code);
    emit_json(root);
}

static void emit_hello(void)
{
    cJSON *root = event_root("hello");
    cJSON_AddStringToObject(root, "firmware", "esp32-ble-performance");
    cJSON_AddStringToObject(root, "version", "0.1.0");
    cJSON_AddStringToObject(root, "transport", "right-usb-uart0");
    emit_json(root);
}

static cJSON *metrics_json(const timing_metrics_t *metrics)
{
    cJSON *json = cJSON_CreateObject();
    cJSON_AddNumberToObject(json, "scanMs", metrics->scan_ms);
    cJSON_AddNumberToObject(json, "connectMs", metrics->connect_ms);
    cJSON_AddNumberToObject(json, "scanToConnectedMs", metrics->scan_ms + metrics->connect_ms);
    cJSON_AddNumberToObject(json, "serviceMs", metrics->service_ms);
    cJSON_AddNumberToObject(json, "notifyMs", metrics->notify_ms);
    cJSON_AddNumberToObject(json, "authMs", metrics->auth_ms);
    cJSON_AddNumberToObject(json, "queryRttMs", metrics->query_rtt_ms);
    cJSON_AddNumberToObject(json, "totalMs", metrics->total_ms);
    return json;
}

static void emit_metric_sample(uint32_t sample, const timing_metrics_t *metrics)
{
    cJSON *root = event_root("sample");
    cJSON_AddNumberToObject(root, "sample", sample);
    cJSON_AddNumberToObject(root, "scanRssi", g_last_scan_rssi);
    cJSON_AddItemToObject(root, "metrics", metrics_json(metrics));
    emit_json(root);
}

static uint8_t bcc(const uint8_t *data, size_t length)
{
    uint8_t value = 0;
    for (size_t i = 0; i < length; ++i) {
        value ^= data[i];
    }
    return value;
}

static bool valid_response(const uint8_t *frame, size_t length, uint8_t expected_command)
{
    if (length < 7 || frame[0] != 0x55 || frame[1] != 0xAA || frame[2] != expected_command) {
        return false;
    }
    uint16_t data_length = (uint16_t)frame[4] | ((uint16_t)frame[5] << 8);
    return length == (size_t)(7 + data_length) && frame[3] == 0 && bcc(frame, length - 1) == frame[length - 1];
}

static size_t expected_response_length(void)
{
    if (g_rx_length < 6 || g_rx_buffer[0] != 0x55 || g_rx_buffer[1] != 0xAA) {
        return 0;
    }
    return (size_t)7 + g_rx_buffer[4] + ((size_t)g_rx_buffer[5] << 8);
}

static bool uuid_is_smartlock_char(const ble_uuid_t *uuid)
{
    return ble_uuid_cmp(uuid, &g_char1_uuid.u) == 0 || ble_uuid_cmp(uuid, &g_char2_uuid.u) == 0;
}

static bool advertisement_matches(const struct ble_gap_disc_desc *disc)
{
    struct ble_hs_adv_fields fields;
    if (ble_hs_adv_parse_fields(&fields, disc->data, disc->length_data) != 0) {
        return false;
    }
    size_t target_len = strlen(g_target);
    if (fields.mfg_data != NULL && fields.mfg_data_len >= 10) {
        uint16_t company = (uint16_t)fields.mfg_data[0] | ((uint16_t)fields.mfg_data[1] << 8);
        if (company == COMPANY_ID && target_len == 6 && memcmp(&fields.mfg_data[4], g_target, 6) == 0) {
            return true;
        }
    }
    return fields.name != NULL && fields.name_len == target_len && memcmp(fields.name, g_target, target_len) == 0;
}

static int service_disc_cb(uint16_t conn_handle, const struct ble_gatt_error *error,
                           const struct ble_gatt_svc *service, void *arg)
{
    if (error->status == 0 && service != NULL) {
        g_service_start = service->start_handle;
        g_service_end = service->end_handle;
        return 0;
    }
    g_last_status = error->status == BLE_HS_EDONE ? 0 : error->status;
    xEventGroupSetBits(g_events, BIT_SERVICE_DONE);
    return 0;
}

static int chr_disc_cb(uint16_t conn_handle, const struct ble_gatt_error *error,
                       const struct ble_gatt_chr *chr, void *arg)
{
    if (error->status == 0 && chr != NULL && uuid_is_smartlock_char(&chr->uuid.u)) {
        uint8_t properties = chr->properties;
        if (g_write_handle == 0 && (properties & (BLE_GATT_CHR_PROP_WRITE | BLE_GATT_CHR_PROP_WRITE_NO_RSP))) {
            g_write_handle = chr->val_handle;
            g_write_properties = properties;
        }
        if (g_notify_handle == 0 && (properties & (BLE_GATT_CHR_PROP_NOTIFY | BLE_GATT_CHR_PROP_INDICATE))) {
            g_notify_handle = chr->val_handle;
            g_notify_properties = properties;
        }
        return 0;
    }
    if (error->status != 0) {
        g_last_status = error->status == BLE_HS_EDONE ? 0 : error->status;
        xEventGroupSetBits(g_events, BIT_CHR_DONE);
    }
    return 0;
}

static int dsc_disc_cb(uint16_t conn_handle, const struct ble_gatt_error *error,
                       uint16_t chr_val_handle, const struct ble_gatt_dsc *dsc, void *arg)
{
    if (error->status == 0 && dsc != NULL && ble_uuid_u16(&dsc->uuid.u) == BLE_GATT_DSC_CLT_CFG_UUID16) {
        g_cccd_handle = dsc->handle;
        return 0;
    }
    if (error->status != 0) {
        g_last_status = error->status == BLE_HS_EDONE ? 0 : error->status;
        xEventGroupSetBits(g_events, BIT_DSC_DONE);
    }
    return 0;
}

static int write_cb(uint16_t conn_handle, const struct ble_gatt_error *error,
                    struct ble_gatt_attr *attr, void *arg)
{
    g_last_status = error->status;
    xEventGroupSetBits(g_events, BIT_WRITE_DONE);
    return 0;
}

static int mtu_cb(uint16_t conn_handle, const struct ble_gatt_error *error, uint16_t mtu, void *arg)
{
    g_last_status = error->status;
    xEventGroupSetBits(g_events, BIT_MTU_DONE);
    return 0;
}

static int gap_event_cb(struct ble_gap_event *event, void *arg)
{
    switch (event->type) {
    case BLE_GAP_EVENT_DISC:
        if (!g_stop_requested && advertisement_matches(&event->disc)) {
            g_peer_addr = event->disc.addr;
            g_last_scan_rssi = event->disc.rssi;
            ble_gap_disc_cancel();
            xEventGroupSetBits(g_events, BIT_SCAN_FOUND);
        }
        return 0;
    case BLE_GAP_EVENT_CONNECT:
        g_last_status = event->connect.status;
        if (event->connect.status == 0) {
            g_conn_handle = event->connect.conn_handle;
            g_connected = true;
        }
        xEventGroupSetBits(g_events, BIT_CONNECTED);
        return 0;
    case BLE_GAP_EVENT_DISCONNECT:
        g_connected = false;
        g_conn_handle = BLE_HS_CONN_HANDLE_NONE;
        xEventGroupSetBits(g_events, BIT_DISCONNECTED);
        return 0;
    case BLE_GAP_EVENT_NOTIFY_RX: {
        uint16_t packet_len = OS_MBUF_PKTLEN(event->notify_rx.om);
        size_t available = RX_BUFFER_SIZE - g_rx_length;
        size_t copy_len = packet_len < available ? packet_len : available;
        if (copy_len > 0) {
            os_mbuf_copydata(event->notify_rx.om, 0, copy_len, g_rx_buffer + g_rx_length);
            g_rx_length += copy_len;
            size_t expected = expected_response_length();
            if (expected > 0 && g_rx_length >= expected) {
                xEventGroupSetBits(g_events, BIT_NOTIFY_RX);
            }
        }
        return 0;
    }
    case BLE_GAP_EVENT_MTU:
        xEventGroupSetBits(g_events, BIT_MTU_DONE);
        return 0;
    default:
        return 0;
    }
}

static bool wait_for_bit(EventBits_t wanted, uint32_t timeout_ms)
{
    EventBits_t bits = xEventGroupWaitBits(g_events, wanted | BIT_DISCONNECTED, pdFALSE, pdFALSE,
                                           pdMS_TO_TICKS(timeout_ms));
    if (bits & BIT_DISCONNECTED) {
        xEventGroupClearBits(g_events, BIT_DISCONNECTED);
        return false;
    }
    if (!(bits & wanted) || g_stop_requested) {
        return false;
    }
    xEventGroupClearBits(g_events, wanted);
    return true;
}

static int write_frame(const uint8_t *frame, size_t length)
{
    xEventGroupClearBits(g_events, BIT_WRITE_DONE | BIT_NOTIFY_RX);
    g_rx_length = 0;
    g_last_status = 0;
    int rc;
    uint16_t mtu = ble_att_mtu(g_conn_handle);
    if (length > (size_t)(mtu > 3 ? mtu - 3 : 20)) {
        struct os_mbuf *om = ble_hs_mbuf_from_flat(frame, (uint16_t)length);
        if (om == NULL) {
            return BLE_HS_ENOMEM;
        }
        rc = ble_gattc_write_long(g_conn_handle, g_write_handle, 0, om, write_cb, NULL);
    } else if (g_write_properties & BLE_GATT_CHR_PROP_WRITE) {
        rc = ble_gattc_write_flat(g_conn_handle, g_write_handle, frame, length, write_cb, NULL);
    } else {
        rc = ble_gattc_write_no_rsp_flat(g_conn_handle, g_write_handle, frame, length);
        if (rc == 0) {
            xEventGroupSetBits(g_events, BIT_WRITE_DONE);
        }
    }
    if (rc != 0 || !wait_for_bit(BIT_WRITE_DONE, g_stage_timeout_ms) || g_last_status != 0) {
        return rc != 0 ? rc : (g_last_status != 0 ? g_last_status : BLE_HS_ETIMEOUT);
    }
    if (!wait_for_bit(BIT_NOTIFY_RX, g_stage_timeout_ms)) {
        return BLE_HS_ETIMEOUT;
    }
    return 0;
}

static int subscribe_notify(void)
{
    uint8_t cccd[2] = {0};
    cccd[0] = (g_notify_properties & BLE_GATT_CHR_PROP_NOTIFY) ? 1 : 2;
    xEventGroupClearBits(g_events, BIT_WRITE_DONE);
    g_last_status = 0;
    int rc = ble_gattc_write_flat(g_conn_handle, g_cccd_handle, cccd, sizeof(cccd), write_cb, NULL);
    if (rc != 0 || !wait_for_bit(BIT_WRITE_DONE, g_stage_timeout_ms)) {
        return rc != 0 ? rc : BLE_HS_ETIMEOUT;
    }
    return g_last_status;
}

static int authenticate(void)
{
    uint8_t random_request[] = {0x55, 0xAA, 0x07, 0x00, 0x00, 0xF8};
    int rc = write_frame(random_request, sizeof(random_request));
    if (rc != 0 || !valid_response(g_rx_buffer, g_rx_length, 0x07) || g_rx_buffer[4] != 16 || g_rx_buffer[5] != 0) {
        return rc != 0 ? rc : BLE_HS_EBADDATA;
    }
    uint8_t encrypted[16];
    mbedtls_aes_context aes;
    mbedtls_aes_init(&aes);
    rc = mbedtls_aes_setkey_enc(&aes, g_auth_key, 128);
    if (rc == 0) {
        rc = mbedtls_aes_crypt_ecb(&aes, MBEDTLS_AES_ENCRYPT, g_rx_buffer + 6, encrypted);
    }
    mbedtls_aes_free(&aes);
    if (rc != 0) {
        return rc;
    }
    uint8_t auth_request[23] = {0x55, 0xAA, 0x08, 0x11, 0x00, 0x00};
    memcpy(auth_request + 6, encrypted, 16);
    auth_request[22] = bcc(auth_request, 22);
    rc = write_frame(auth_request, sizeof(auth_request));
    if (rc != 0 || !valid_response(g_rx_buffer, g_rx_length, 0x08)) {
        return rc != 0 ? rc : BLE_HS_EBADDATA;
    }
    return 0;
}

static int query_door_status(double *rtt_ms)
{
    uint8_t inner[] = {0x01, 0x02, 0x00, 0x0D, 0x00, 0x00};
    inner[5] = bcc(inner, 5);
    uint8_t outer[15] = {0x55, 0xAA, 0x0F, 0x09, 0x00, 0x00, 0x00, 0x30};
    memcpy(outer + 8, inner, sizeof(inner));
    outer[14] = bcc(outer, 14);
    int64_t started = esp_timer_get_time();
    int rc = write_frame(outer, sizeof(outer));
    *rtt_ms = (esp_timer_get_time() - started) / 1000.0;
    if (rc != 0 || !valid_response(g_rx_buffer, g_rx_length, 0x0F)) {
        return rc != 0 ? rc : BLE_HS_EBADDATA;
    }
    return 0;
}

static void disconnect_peer(void)
{
    if (g_conn_handle == BLE_HS_CONN_HANDLE_NONE) {
        return;
    }
    xEventGroupClearBits(g_events, BIT_DISCONNECTED);
    ble_gap_terminate(g_conn_handle, BLE_ERR_REM_USER_CONN_TERM);
    xEventGroupWaitBits(g_events, BIT_DISCONNECTED, pdTRUE, pdFALSE, pdMS_TO_TICKS(g_stage_timeout_ms));
    g_connected = false;
    g_conn_handle = BLE_HS_CONN_HANDLE_NONE;
}

static int connect_and_prepare(timing_metrics_t *metrics)
{
    memset(metrics, 0, sizeof(*metrics));
    g_service_start = g_service_end = 0;
    g_write_handle = g_notify_handle = g_cccd_handle = 0;
    g_write_properties = g_notify_properties = 0;
    xEventGroupClearBits(g_events, BIT_SCAN_FOUND | BIT_CONNECTED | BIT_SERVICE_DONE | BIT_CHR_DONE |
                                  BIT_DSC_DONE | BIT_DISCONNECTED | BIT_MTU_DONE);
    uint8_t own_addr_type;
    int rc = ble_hs_id_infer_auto(0, &own_addr_type);
    if (rc != 0) {
        return rc;
    }

    emit_progress("scan", "开始扫描目标锁");
    int64_t total_started = esp_timer_get_time();
    int64_t stage_started = total_started;
    struct ble_gap_disc_params params = {0};
    params.passive = 0;
    params.filter_duplicates = 0;
    rc = ble_gap_disc(own_addr_type, g_scan_timeout_ms, &params, gap_event_cb, NULL);
    if (rc != 0 || !wait_for_bit(BIT_SCAN_FOUND, g_scan_timeout_ms + 500)) {
        return rc != 0 ? rc : BLE_HS_ETIMEOUT;
    }
    metrics->scan_ms = (esp_timer_get_time() - stage_started) / 1000.0;

    emit_progress("connect", "已发现目标，发起连接");
    stage_started = esp_timer_get_time();
    rc = ble_gap_connect(own_addr_type, &g_peer_addr, g_stage_timeout_ms, NULL, gap_event_cb, NULL);
    if (rc != 0 || !wait_for_bit(BIT_CONNECTED, g_stage_timeout_ms + 500) || g_last_status != 0) {
        return rc != 0 ? rc : (g_last_status != 0 ? g_last_status : BLE_HS_ETIMEOUT);
    }
    metrics->connect_ms = (esp_timer_get_time() - stage_started) / 1000.0;
    ble_gattc_exchange_mtu(g_conn_handle, mtu_cb, NULL);
    xEventGroupWaitBits(g_events, BIT_MTU_DONE, pdTRUE, pdFALSE, pdMS_TO_TICKS(1500));

    emit_progress("service", "发现SmartLock服务与特征");
    stage_started = esp_timer_get_time();
    g_last_status = 0;
    rc = ble_gattc_disc_svc_by_uuid(g_conn_handle, &g_service_uuid.u, service_disc_cb, NULL);
    if (rc != 0 || !wait_for_bit(BIT_SERVICE_DONE, g_stage_timeout_ms) || g_last_status != 0 || g_service_start == 0) {
        return rc != 0 ? rc : BLE_HS_ENOENT;
    }
    rc = ble_gattc_disc_all_chrs(g_conn_handle, g_service_start, g_service_end, chr_disc_cb, NULL);
    if (rc != 0 || !wait_for_bit(BIT_CHR_DONE, g_stage_timeout_ms) || g_last_status != 0 || g_write_handle == 0 || g_notify_handle == 0) {
        return rc != 0 ? rc : BLE_HS_ENOENT;
    }
    rc = ble_gattc_disc_all_dscs(g_conn_handle, g_notify_handle, g_service_end, dsc_disc_cb, NULL);
    if (rc != 0 || !wait_for_bit(BIT_DSC_DONE, g_stage_timeout_ms) || g_last_status != 0 || g_cccd_handle == 0) {
        return rc != 0 ? rc : BLE_HS_ENOENT;
    }
    metrics->service_ms = (esp_timer_get_time() - stage_started) / 1000.0;

    emit_progress("notify", "订阅Notify/Indicate");
    stage_started = esp_timer_get_time();
    rc = subscribe_notify();
    if (rc != 0) {
        return rc;
    }
    metrics->notify_ms = (esp_timer_get_time() - stage_started) / 1000.0;

    emit_progress("auth", "执行随机数认证");
    stage_started = esp_timer_get_time();
    rc = authenticate();
    if (rc != 0) {
        return rc;
    }
    metrics->auth_ms = (esp_timer_get_time() - stage_started) / 1000.0;

    emit_progress("query", "执行只读门状态查询");
    rc = query_door_status(&metrics->query_rtt_ms);
    if (rc != 0) {
        return rc;
    }
    metrics->total_ms = (esp_timer_get_time() - total_started) / 1000.0;
    return 0;
}

static void add_metrics(timing_metrics_t *sum, const timing_metrics_t *value)
{
    sum->scan_ms += value->scan_ms;
    sum->connect_ms += value->connect_ms;
    sum->service_ms += value->service_ms;
    sum->notify_ms += value->notify_ms;
    sum->auth_ms += value->auth_ms;
    sum->query_rtt_ms += value->query_rtt_ms;
    sum->total_ms += value->total_ms;
}

static void divide_metrics(timing_metrics_t *value, uint32_t divisor)
{
    if (divisor == 0) return;
    value->scan_ms /= divisor;
    value->connect_ms /= divisor;
    value->service_ms /= divisor;
    value->notify_ms /= divisor;
    value->auth_ms /= divisor;
    value->query_rtt_ms /= divisor;
    value->total_ms /= divisor;
}

static void emit_result(cJSON *summary, const char *status)
{
    cJSON *root = event_root("result");
    cJSON_AddStringToObject(root, "status", status);
    cJSON_AddItemToObject(root, "summary", summary);
    emit_json(root);
}

static void run_timing(void)
{
    timing_metrics_t sum = {0};
    uint32_t succeeded = 0;
    uint32_t failed = 0;
    for (uint32_t i = 1; i <= g_command.samples && !g_stop_requested; ++i) {
        timing_metrics_t metrics;
        int rc = connect_and_prepare(&metrics);
        if (rc == 0) {
            ++succeeded;
            add_metrics(&sum, &metrics);
            emit_metric_sample(i, &metrics);
        } else {
            ++failed;
            emit_error("连接计时样本失败", rc);
        }
        disconnect_peer();
        if (i < g_command.samples && !g_stop_requested) vTaskDelay(pdMS_TO_TICKS(500));
    }
    divide_metrics(&sum, succeeded);
    cJSON *summary = cJSON_CreateObject();
    cJSON_AddNumberToObject(summary, "requested", g_command.samples);
    cJSON_AddNumberToObject(summary, "succeeded", succeeded);
    cJSON_AddNumberToObject(summary, "failed", failed);
    cJSON_AddItemToObject(summary, "metrics", metrics_json(&sum));
    emit_result(summary, g_stop_requested ? "stopped" : (succeeded > 0 ? "completed" : "failed"));
}

static bool reconnect_if_needed(uint32_t *reconnects)
{
    if (g_connected) return true;
    if (!g_command.auto_reconnect || g_stop_requested) return false;
    timing_metrics_t metrics;
    int rc = connect_and_prepare(&metrics);
    if (rc == 0) {
        ++(*reconnects);
        return true;
    }
    return false;
}

static void run_stability(void)
{
    timing_metrics_t initial;
    int rc = connect_and_prepare(&initial);
    if (rc != 0) {
        emit_error("稳定性测试初始连接失败", rc);
        cJSON *summary = cJSON_CreateObject();
        cJSON_AddNumberToObject(summary, "connectError", rc);
        emit_result(summary, "failed");
        disconnect_peer();
        return;
    }
    emit_metric_sample(1, &initial);
    uint32_t query_ok = 1;
    uint32_t query_failed = 0;
    uint32_t reconnects = 0;
    uint32_t disconnects = 0;
    uint32_t rssi_samples = 0;
    int32_t rssi_sum = 0;
    int8_t rssi_min = 127;
    int8_t rssi_max = -127;
    int64_t started = esp_timer_get_time();
    int64_t next_query = started + (int64_t)g_command.query_interval_ms * 1000;
    int64_t next_rssi = started;
    int64_t deadline = started + (int64_t)g_command.duration_seconds * 1000000;
    while (!g_stop_requested && esp_timer_get_time() < deadline) {
        if (!g_connected) {
            ++disconnects;
            if (!reconnect_if_needed(&reconnects)) break;
            next_query = esp_timer_get_time() + (int64_t)g_command.query_interval_ms * 1000;
        }
        int64_t now = esp_timer_get_time();
        if (now >= next_query) {
            double rtt;
            if (query_door_status(&rtt) == 0) ++query_ok; else ++query_failed;
            next_query = now + (int64_t)g_command.query_interval_ms * 1000;
        }
        if (now >= next_rssi && g_connected) {
            int8_t rssi;
            if (ble_gap_conn_rssi(g_conn_handle, &rssi) == 0) {
                ++rssi_samples;
                rssi_sum += rssi;
                if (rssi < rssi_min) rssi_min = rssi;
                if (rssi > rssi_max) rssi_max = rssi;
                cJSON *event = event_root("rssi");
                cJSON_AddNumberToObject(event, "value", rssi);
                emit_json(event);
            }
            next_rssi = now + (int64_t)g_command.rssi_interval_ms * 1000;
        }
        vTaskDelay(pdMS_TO_TICKS(20));
    }
    disconnect_peer();
    cJSON *summary = cJSON_CreateObject();
    cJSON_AddNumberToObject(summary, "querySucceeded", query_ok);
    cJSON_AddNumberToObject(summary, "queryFailed", query_failed);
    cJSON_AddNumberToObject(summary, "disconnects", disconnects);
    cJSON_AddNumberToObject(summary, "reconnects", reconnects);
    cJSON_AddNumberToObject(summary, "rssiSamples", rssi_samples);
    if (rssi_samples > 0) {
        cJSON_AddNumberToObject(summary, "rssiMin", rssi_min);
        cJSON_AddNumberToObject(summary, "rssiAverage", (double)rssi_sum / rssi_samples);
        cJSON_AddNumberToObject(summary, "rssiMax", rssi_max);
    }
    emit_result(summary, g_stop_requested ? "stopped" : "completed");
}

static void run_cycle(void)
{
    uint32_t succeeded = 0;
    uint32_t failed = 0;
    timing_metrics_t sum = {0};
    for (uint32_t cycle = 1; cycle <= g_command.cycles && !g_stop_requested; ++cycle) {
        int rc = -1;
        timing_metrics_t metrics = {0};
        for (uint32_t attempt = 0; attempt <= g_command.retries && !g_stop_requested; ++attempt) {
            rc = connect_and_prepare(&metrics);
            if (rc == 0) break;
            disconnect_peer();
        }
        if (rc == 0) {
            ++succeeded;
            add_metrics(&sum, &metrics);
            emit_metric_sample(cycle, &metrics);
        } else {
            ++failed;
            emit_error("循环连接失败", rc);
        }
        disconnect_peer();
        if (!g_stop_requested && g_command.cooldown_ms > 0) vTaskDelay(pdMS_TO_TICKS(g_command.cooldown_ms));
    }
    divide_metrics(&sum, succeeded);
    cJSON *summary = cJSON_CreateObject();
    cJSON_AddNumberToObject(summary, "requested", g_command.cycles);
    cJSON_AddNumberToObject(summary, "succeeded", succeeded);
    cJSON_AddNumberToObject(summary, "failed", failed);
    cJSON_AddItemToObject(summary, "averageMetrics", metrics_json(&sum));
    emit_result(summary, g_stop_requested ? "stopped" : (succeeded > 0 ? "completed" : "failed"));
}

static void run_stress(void)
{
    timing_metrics_t initial;
    int rc = connect_and_prepare(&initial);
    if (rc != 0) {
        emit_error("蓝牙压测初始连接失败", rc);
        cJSON *summary = cJSON_CreateObject();
        cJSON_AddNumberToObject(summary, "connectError", rc);
        emit_result(summary, "failed");
        disconnect_peer();
        return;
    }
    emit_metric_sample(1, &initial);
    uint32_t succeeded = 1;
    uint32_t failed = 0;
    uint32_t interval = g_command.start_interval_ms;
    double rtt_sum = initial.query_rtt_ms;
    double rtt_max = initial.query_rtt_ms;
    int64_t deadline = esp_timer_get_time() + (int64_t)g_command.duration_seconds * 1000000;
    while (!g_stop_requested && g_connected && esp_timer_get_time() < deadline) {
        double rtt;
        rc = query_door_status(&rtt);
        if (rc == 0) {
            ++succeeded;
            rtt_sum += rtt;
            if (rtt > rtt_max) rtt_max = rtt;
        } else {
            ++failed;
        }
        if (g_command.step_every > 0 && (succeeded + failed) % g_command.step_every == 0 && interval > g_command.min_interval_ms) {
            interval /= 2;
            if (interval < g_command.min_interval_ms) interval = g_command.min_interval_ms;
            cJSON *event = event_root("load-step");
            cJSON_AddNumberToObject(event, "intervalMs", interval);
            emit_json(event);
        }
        vTaskDelay(pdMS_TO_TICKS(interval));
    }
    bool connection_lost = !g_connected && !g_stop_requested;
    disconnect_peer();
    cJSON *summary = cJSON_CreateObject();
    cJSON_AddNumberToObject(summary, "querySucceeded", succeeded);
    cJSON_AddNumberToObject(summary, "queryFailed", failed);
    cJSON_AddNumberToObject(summary, "lossPercent", (succeeded + failed) ? (100.0 * failed / (succeeded + failed)) : 0);
    cJSON_AddNumberToObject(summary, "averageRttMs", succeeded ? rtt_sum / succeeded : 0);
    cJSON_AddNumberToObject(summary, "maxRttMs", rtt_max);
    cJSON_AddNumberToObject(summary, "finalIntervalMs", interval);
    emit_result(summary, g_stop_requested ? "stopped" : (connection_lost ? "failed" : "completed"));
}

static void test_task(void *arg)
{
    switch (g_command.type) {
    case TEST_TIMING: run_timing(); break;
    case TEST_STABILITY: run_stability(); break;
    case TEST_CYCLE: run_cycle(); break;
    case TEST_STRESS: run_stress(); break;
    }
    disconnect_peer();
    memset(g_auth_key, 0, sizeof(g_auth_key));
    g_test_running = false;
    g_stop_requested = false;
    vTaskDelete(NULL);
}

static bool parse_hex_key(const char *text, uint8_t output[16])
{
    if (text == NULL || strlen(text) != 32) return false;
    for (int i = 0; i < 16; ++i) {
        char byte_text[3] = {text[i * 2], text[i * 2 + 1], '\0'};
        char *end = NULL;
        long value = strtol(byte_text, &end, 16);
        if (end == NULL || *end != '\0' || value < 0 || value > 255) return false;
        output[i] = (uint8_t)value;
    }
    return true;
}

static uint32_t json_u32(cJSON *root, const char *name, uint32_t fallback)
{
    cJSON *item = cJSON_GetObjectItemCaseSensitive(root, name);
    return cJSON_IsNumber(item) && item->valuedouble >= 0 ? (uint32_t)item->valuedouble : fallback;
}

static bool parse_run_command(cJSON *root)
{
    cJSON *id = cJSON_GetObjectItemCaseSensitive(root, "id");
    cJSON *type = cJSON_GetObjectItemCaseSensitive(root, "testType");
    cJSON *target = cJSON_GetObjectItemCaseSensitive(root, "target");
    cJSON *key = cJSON_GetObjectItemCaseSensitive(root, "authKeyHex");
    if (!cJSON_IsString(id) || !cJSON_IsString(type) || !cJSON_IsString(target) || !cJSON_IsString(key)) return false;
    if (strlen(id->valuestring) >= sizeof(g_session_id) || strlen(target->valuestring) >= sizeof(g_target)) return false;
    if (!parse_hex_key(key->valuestring, g_auth_key)) return false;
    strncpy(g_session_id, id->valuestring, sizeof(g_session_id) - 1);
    strncpy(g_target, target->valuestring, sizeof(g_target) - 1);
    g_scan_timeout_ms = json_u32(root, "scanTimeoutMs", 10000);
    g_stage_timeout_ms = json_u32(root, "stageTimeoutMs", 10000);
    memset(&g_command, 0, sizeof(g_command));
    if (strcmp(type->valuestring, "timing") == 0) g_command.type = TEST_TIMING;
    else if (strcmp(type->valuestring, "stability") == 0) g_command.type = TEST_STABILITY;
    else if (strcmp(type->valuestring, "cycle") == 0) g_command.type = TEST_CYCLE;
    else if (strcmp(type->valuestring, "stress") == 0) g_command.type = TEST_STRESS;
    else return false;
    g_command.samples = json_u32(root, "samples", 1);
    g_command.duration_seconds = json_u32(root, "durationSeconds", 3600);
    g_command.query_interval_ms = json_u32(root, "queryIntervalMs", 5000);
    g_command.rssi_interval_ms = json_u32(root, "rssiIntervalMs", 5000);
    cJSON *auto_reconnect = cJSON_GetObjectItemCaseSensitive(root, "autoReconnect");
    g_command.auto_reconnect = !cJSON_IsFalse(auto_reconnect);
    g_command.cycles = json_u32(root, "cycles", 100);
    g_command.cooldown_ms = json_u32(root, "cooldownMs", 1000);
    g_command.retries = json_u32(root, "retries", 0);
    g_command.start_interval_ms = json_u32(root, "startIntervalMs", 2000);
    g_command.min_interval_ms = json_u32(root, "minIntervalMs", 250);
    g_command.step_every = json_u32(root, "stepEvery", 100);
    return true;
}

static void console_task(void *arg)
{
    char line[COMMAND_LINE_SIZE];
    while (fgets(line, sizeof(line), stdin) != NULL) {
        cJSON *root = cJSON_Parse(line);
        if (root == NULL) {
            emit_error("串口命令不是有效JSON", -1);
            continue;
        }
        cJSON *command = cJSON_GetObjectItemCaseSensitive(root, "command");
        if (cJSON_IsString(command) && strcmp(command->valuestring, "hello") == 0) {
            emit_hello();
            cJSON_Delete(root);
            continue;
        }
        if (cJSON_IsString(command) && strcmp(command->valuestring, "stop") == 0) {
            g_stop_requested = true;
            ble_gap_disc_cancel();
            if (g_conn_handle != BLE_HS_CONN_HANDLE_NONE) ble_gap_terminate(g_conn_handle, BLE_ERR_REM_USER_CONN_TERM);
            cJSON_Delete(root);
            continue;
        }
        if (!cJSON_IsString(command) || strcmp(command->valuestring, "run") != 0) {
            emit_error("不支持的串口命令", -2);
            cJSON_Delete(root);
            continue;
        }
        if (g_test_running) {
            emit_error("已有蓝牙性能测试正在运行", -3);
            cJSON_Delete(root);
            continue;
        }
        if (!parse_run_command(root)) {
            emit_error("run命令参数错误", -4);
            cJSON_Delete(root);
            continue;
        }
        cJSON_Delete(root);
        g_stop_requested = false;
        g_test_running = true;
        if (xTaskCreate(test_task, "ble_test", 12288, NULL, 5, NULL) != pdPASS) {
            g_test_running = false;
            emit_error("创建测试任务失败", -5);
        }
    }
    vTaskDelete(NULL);
}

static void host_reset_cb(int reason)
{
    ESP_LOGE(TAG, "NimBLE reset: %d", reason);
}

static void host_sync_cb(void)
{
    if (ble_hs_util_ensure_addr(0) == 0) {
        xEventGroupSetBits(g_events, BIT_HOST_READY);
        emit_hello();
    }
}

static void host_task(void *arg)
{
    nimble_port_run();
    nimble_port_freertos_deinit();
}

void app_main(void)
{
    esp_err_t rc = nvs_flash_init();
    if (rc == ESP_ERR_NVS_NO_FREE_PAGES || rc == ESP_ERR_NVS_NEW_VERSION_FOUND) {
        ESP_ERROR_CHECK(nvs_flash_erase());
        rc = nvs_flash_init();
    }
    ESP_ERROR_CHECK(rc);
    g_events = xEventGroupCreate();
    ESP_ERROR_CHECK(nimble_port_init());
    ble_hs_cfg.reset_cb = host_reset_cb;
    ble_hs_cfg.sync_cb = host_sync_cb;
    ble_svc_gap_device_name_set("ESP32-BLE-Performance");
    nimble_port_freertos_init(host_task);
    xEventGroupWaitBits(g_events, BIT_HOST_READY, pdFALSE, pdFALSE, portMAX_DELAY);
    xTaskCreate(console_task, "console", 6144, NULL, 5, NULL);
}
