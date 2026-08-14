#ifndef SMARTLOCK_MOSQUITTO_PLUGIN_ABI_H
#define SMARTLOCK_MOSQUITTO_PLUGIN_ABI_H

#include <stdbool.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

#define MOSQ_ERR_SUCCESS 0
#define MOSQ_ERR_NOMEM 1
#define MOSQ_ERR_INVAL 3
#define MOSQ_ERR_UNKNOWN 13

#define MOSQ_EVT_MESSAGE_IN 7
#define MOSQ_EVT_DISCONNECT 10
#define MOSQ_EVT_CONNECT 11
#define MOSQ_EVT_MESSAGE_OUT 27

struct mosquitto;
typedef struct mosquitto_plugin_id_t mosquitto_plugin_id_t;
typedef struct mosquitto_property mosquitto_property;
typedef int (*MOSQ_FUNC_generic_callback)(int, void *, void *);

struct mosquitto_opt {
    char *key;
    char *value;
};

struct mosquitto_evt_message {
    void *future;
    struct mosquitto *client;
    char *topic;
    void *payload;
    mosquitto_property *properties;
    char *reason_string;
    uint32_t payloadlen;
    uint8_t qos;
    uint8_t reason_code;
    bool retain;
    uint8_t padding;
    void *future2[4];
};

struct mosquitto_evt_connect {
    void *future;
    struct mosquitto *client;
    void *future2[4];
};

struct mosquitto_evt_disconnect {
    void *future;
    struct mosquitto *client;
    int reason;
    void *future2[4];
};

__declspec(dllimport) int mosquitto_plugin_set_info(
    mosquitto_plugin_id_t *identifier,
    const char *plugin_name,
    const char *plugin_version);
__declspec(dllimport) int mosquitto_callback_register(
    mosquitto_plugin_id_t *identifier,
    int event,
    MOSQ_FUNC_generic_callback callback,
    const void *event_data,
    void *userdata);
__declspec(dllimport) const char *mosquitto_client_id(const struct mosquitto *client);

#define MOSQUITTO_PLUGIN_DECLARE_VERSION(VERSION) \
    __declspec(dllexport) int mosquitto_plugin_version(int count, const int *versions) \
    { \
        int index; \
        for (index = 0; index < count; ++index) if (versions[index] == (VERSION)) return (VERSION); \
        return -1; \
    }

#define mosq_plugin_EXPORT __declspec(dllexport)

#ifdef __cplusplus
}
#endif
#endif
