#define WIN32_LEAN_AND_MEAN
#include <windows.h>

#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <share.h>

#include "mosquitto_plugin_abi.h"

#define TRACE_VERSION "1.0.0"
typedef struct trace_state {
    FILE *file;
    CRITICAL_SECTION lock;
} trace_state;

static uint64_t utc_microseconds(void)
{
    FILETIME value;
    ULARGE_INTEGER ticks;
    GetSystemTimePreciseAsFileTime(&value);
    ticks.LowPart = value.dwLowDateTime;
    ticks.HighPart = value.dwHighDateTime;
    return (ticks.QuadPart - 116444736000000000ULL) / 10ULL;
}

static uint64_t monotonic_microseconds(void)
{
    LARGE_INTEGER counter;
    LARGE_INTEGER frequency;
    QueryPerformanceCounter(&counter);
    QueryPerformanceFrequency(&frequency);
    return (uint64_t)((counter.QuadPart * 1000000ULL) / frequency.QuadPart);
}

static void json_string(FILE *file, const char *value, size_t length)
{
    size_t index;
    fputc('"', file);
    if (value != NULL) {
        for (index = 0; index < length; ++index) {
            const unsigned char ch = (unsigned char)value[index];
            switch (ch) {
                case '"': fputs("\\\"", file); break;
                case '\\': fputs("\\\\", file); break;
                case '\b': fputs("\\b", file); break;
                case '\f': fputs("\\f", file); break;
                case '\n': fputs("\\n", file); break;
                case '\r': fputs("\\r", file); break;
                case '\t': fputs("\\t", file); break;
                default:
                    if (ch < 0x20) fprintf(file, "\\u%04x", ch);
                    else fputc(ch, file);
            }
        }
    }
    fputc('"', file);
}

static const char *client_id(const struct mosquitto *client)
{
    const char *value = client == NULL ? NULL : mosquitto_client_id(client);
    return value == NULL ? "" : value;
}

static int json_field(const char *payload, size_t length, const char *key, char *output, size_t output_size)
{
    char pattern[80];
    const char *cursor;
    const char *end = payload + length;
    size_t pattern_length;
    size_t written = 0;
    int depth = 0;
    if (payload == NULL || output_size == 0 || strlen(key) > 70) return 0;
    _snprintf_s(pattern, sizeof(pattern), _TRUNCATE, "\"%s\"", key);
    pattern_length = strlen(pattern);
    for (cursor = payload; cursor + pattern_length < end; ++cursor) {
        if (*cursor == '{' || *cursor == '[') {
            ++depth;
            continue;
        }
        if (*cursor == '}' || *cursor == ']') {
            --depth;
            continue;
        }
        if (*cursor != '"') continue;
        if (depth != 1 || memcmp(cursor, pattern, pattern_length) != 0) {
            do {
                if (*cursor == '\\' && cursor + 1 < end) ++cursor;
                ++cursor;
            } while (cursor < end && *cursor != '"');
            continue;
        }
        cursor += pattern_length;
        while (cursor < end && (*cursor == ' ' || *cursor == '\t' || *cursor == '\r' || *cursor == '\n')) ++cursor;
        if (cursor >= end || *cursor++ != ':') return 0;
        while (cursor < end && (*cursor == ' ' || *cursor == '\t' || *cursor == '\r' || *cursor == '\n')) ++cursor;
        if (cursor >= end || *cursor++ != '"') return 0;
        while (cursor < end && *cursor != '"' && written + 1 < output_size) {
            if (*cursor == '\\' && cursor + 1 < end) ++cursor;
            output[written++] = *cursor++;
        }
        output[written] = '\0';
        return 1;
    }
    output[0] = '\0';
    return 0;
}

static void begin_event(trace_state *state, const char *event, const char *client)
{
    fprintf(state->file, "{\"schema\":1,\"event\":");
    json_string(state->file, event, strlen(event));
    fprintf(state->file, ",\"utcUs\":%llu,\"monoUs\":%llu,\"clientId\":",
            (unsigned long long)utc_microseconds(),
            (unsigned long long)monotonic_microseconds());
    json_string(state->file, client, strlen(client));
}

static void finish_event(trace_state *state)
{
    fputs("}\n", state->file);
    fflush(state->file);
}

static int message_callback(int event, void *event_data, void *userdata)
{
    trace_state *state = (trace_state *)userdata;
    struct mosquitto_evt_message *message = (struct mosquitto_evt_message *)event_data;
    const char *event_name = event == MOSQ_EVT_MESSAGE_IN ? "message_in" : "message_out";
    char serial_no[160] = {0};
    char command[96] = {0};
    char uuid[160] = {0};
    char code[64] = {0};
    int has_code;
    if (state == NULL || state->file == NULL) return MOSQ_ERR_SUCCESS;
    EnterCriticalSection(&state->lock);
    begin_event(state, event_name, client_id(message->client));
    fputs(",\"topic\":", state->file);
    json_string(state->file, message->topic == NULL ? "" : message->topic,
                message->topic == NULL ? 0 : strlen(message->topic));
    json_field((const char *)message->payload, message->payloadlen, "serialNo", serial_no, sizeof(serial_no));
    json_field((const char *)message->payload, message->payloadlen, "cmd", command, sizeof(command));
    json_field((const char *)message->payload, message->payloadlen, "uuid", uuid, sizeof(uuid));
    has_code = json_field((const char *)message->payload, message->payloadlen, "code", code, sizeof(code));
    fprintf(state->file, ",\"qos\":%u,\"retain\":%s,\"payloadBytes\":%u,\"serialNo\":",
            message->qos, message->retain ? "true" : "false", message->payloadlen);
    json_string(state->file, serial_no, strlen(serial_no));
    fputs(",\"cmd\":", state->file);
    json_string(state->file, command, strlen(command));
    fputs(",\"uuid\":", state->file);
    json_string(state->file, uuid, strlen(uuid));
    fputs(",\"code\":", state->file);
    json_string(state->file, code, strlen(code));
    fprintf(state->file, ",\"messageType\":\"%s\"", has_code ? "reply" : "request");
    finish_event(state);
    LeaveCriticalSection(&state->lock);
    return MOSQ_ERR_SUCCESS;
}

static int connection_callback(int event, void *event_data, void *userdata)
{
    trace_state *state = (trace_state *)userdata;
    struct mosquitto *client = NULL;
    int reason = 0;
    const char *event_name;
    if (event == MOSQ_EVT_CONNECT) {
        client = ((struct mosquitto_evt_connect *)event_data)->client;
        event_name = "connect";
    } else {
        client = ((struct mosquitto_evt_disconnect *)event_data)->client;
        reason = ((struct mosquitto_evt_disconnect *)event_data)->reason;
        event_name = "disconnect";
    }
    if (state == NULL || state->file == NULL) return MOSQ_ERR_SUCCESS;
    EnterCriticalSection(&state->lock);
    begin_event(state, event_name, client_id(client));
    if (event == MOSQ_EVT_DISCONNECT) fprintf(state->file, ",\"reason\":%d", reason);
    finish_event(state);
    LeaveCriticalSection(&state->lock);
    return MOSQ_ERR_SUCCESS;
}

MOSQUITTO_PLUGIN_DECLARE_VERSION(5);

mosq_plugin_EXPORT int mosquitto_plugin_init(
    mosquitto_plugin_id_t *identifier,
    void **userdata,
    struct mosquitto_opt *options,
    int option_count)
{
    const char *trace_file = NULL;
    trace_state *state;
    int index;
    for (index = 0; index < option_count; ++index) {
        if (strcmp(options[index].key, "trace_file") == 0) trace_file = options[index].value;
    }
    if (trace_file == NULL || trace_file[0] == '\0') return MOSQ_ERR_INVAL;
    state = (trace_state *)calloc(1, sizeof(trace_state));
    if (state == NULL) return MOSQ_ERR_NOMEM;
    InitializeCriticalSection(&state->lock);
    state->file = _fsopen(trace_file, "ab", _SH_DENYNO);
    if (state->file == NULL) {
        DeleteCriticalSection(&state->lock);
        free(state);
        return MOSQ_ERR_UNKNOWN;
    }
    *userdata = state;
    mosquitto_plugin_set_info(identifier, "smartlock-trace", TRACE_VERSION);
    mosquitto_callback_register(identifier, MOSQ_EVT_CONNECT, connection_callback, NULL, state);
    mosquitto_callback_register(identifier, MOSQ_EVT_DISCONNECT, connection_callback, NULL, state);
    mosquitto_callback_register(identifier, MOSQ_EVT_MESSAGE_IN, message_callback, NULL, state);
    mosquitto_callback_register(identifier, MOSQ_EVT_MESSAGE_OUT, message_callback, NULL, state);
    return MOSQ_ERR_SUCCESS;
}

mosq_plugin_EXPORT int mosquitto_plugin_cleanup(void *userdata, struct mosquitto_opt *options, int option_count)
{
    trace_state *state = (trace_state *)userdata;
    (void)options;
    (void)option_count;
    if (state != NULL) {
        if (state->file != NULL) fclose(state->file);
        DeleteCriticalSection(&state->lock);
        free(state);
    }
    return MOSQ_ERR_SUCCESS;
}
