cmake_minimum_required(VERSION 3.16)
project(art-ac-strip-tests C)

set(CMAKE_C_STANDARD 17)
set(CMAKE_C_FLAGS "${CMAKE_C_FLAGS} --coverage -O0 -g -Wall -Wextra")
set(CMAKE_EXE_LINKER_FLAGS "${CMAKE_EXE_LINKER_FLAGS} --coverage")

enable_testing()

# Upstream cJSON at the firmware's locked version; Espressif's 1.7.19~2 adds only print-side hardening.
include(FetchContent)
FetchContent_Declare(cjson
    URL      https://github.com/DaveGamble/cJSON/archive/refs/tags/v1.7.19.tar.gz
    URL_HASH SHA256=7fa616e3046edfa7a28a32d5f9eacfd23f92900fe1f8ccd988c1662f30454562
    DOWNLOAD_EXTRACT_TIMESTAMP TRUE
    SOURCE_SUBDIR none)   # fetch only; cJSON's own CMake builds far more than cJSON.c
FetchContent_MakeAvailable(cjson)
add_library(cjson STATIC ${cjson_SOURCE_DIR}/cJSON.c)
target_include_directories(cjson PUBLIC ${cjson_SOURCE_DIR})

function(add_tt_test name)
    add_executable(${name} ${name}.c ${ARGN})
    target_include_directories(${name} PRIVATE . stubs ../main)   # stubs supplies <sdkconfig.h>
    add_test(NAME ${name} COMMAND ${name})
endfunction()

# stubs/ is first on the include path so IDF-shaped headers resolve to host stubs.
function(add_tt_test_stubbed name)
    add_executable(${name} ${name}.c stubs/stubs.c ${ARGN})
    target_include_directories(${name} PRIVATE . stubs ../main)
    add_test(NAME ${name} COMMAND ${name})
endfunction()

add_tt_test(test_ports_sm   ../main/ports_sm.c)
add_tt_test(test_ble_proto  ../main/ble_proto.c)
add_tt_test(test_ota_sm     ../main/ota_sm.c)
add_tt_test(test_wifi_sm    ../main/wifi_sm.c)
add_tt_test(test_utf8       ../main/utf8.c)
add_tt_test(test_bytes      ../main/bytes.c)

add_tt_test_stubbed(test_button_sm ../main/button_sm.c)
add_tt_test_stubbed(test_button    ../main/button.c ../main/button_sm.c)
add_tt_test_stubbed(test_relay     ../main/relay.c)
add_tt_test_stubbed(test_led       ../main/led.c)
add_tt_test_stubbed(test_device_id ../main/device_id.c)
add_tt_test_stubbed(test_pm        ../main/pm.c)
target_compile_definitions(test_pm PRIVATE CONFIG_PM_ENABLE=1)

add_tt_test_stubbed(test_debug_log ../main/debug_log.c)
target_compile_definitions(test_debug_log PRIVATE CONFIG_APP_DEBUG_LOGS=1 CONFIG_APP_DEBUG_LOGS_BUFFER_BYTES=256)

add_tt_test_stubbed(test_config    ../main/config.c stubs/nvs_stub.c stubs/ota_stubs.c)
add_tt_test_stubbed(test_auth       ../main/auth.c ../main/bytes.c stubs/nvs_stub.c stubs/psa_stub.c)
add_tt_test_stubbed(test_auth_evict ../main/auth.c ../main/bytes.c stubs/nvs_stub.c stubs/psa_stub.c)
target_compile_definitions(test_auth_evict PRIVATE CONFIG_APP_AUTH_EVICT_OLDEST=1)
add_tt_test_stubbed(test_ota       ../main/ota.c ../main/ota_sm.c stubs/ota_stubs.c)

add_tt_test_stubbed(test_ports     ../main/ports.c ../main/ports_sm.c
                                   fakes/fake_relay.c fakes/fake_config.c)

add_tt_test_stubbed(test_api     ../main/api.c ../main/utf8.c fakes/fake_ports.c fakes/fake_config.c)
add_tt_test_stubbed(test_pairing ../main/pairing.c fakes/fake_led.c)
add_tt_test_stubbed(test_debug   ../main/debug.c ../main/pairing.c
                                 fakes/fake_led.c fakes/fake_button.c fakes/fake_config.c)
target_compile_definitions(test_debug PRIVATE CONFIG_APP_SETUP_WINDOW_SEC=300)
add_tt_test_stubbed(test_captive_dns ../main/captive_dns.c)
add_tt_test_stubbed(test_wifi    ../main/wifi.c ../main/wifi_sm.c ../main/pairing.c ../main/captive_dns.c
                                 stubs/wifi_stubs.c stubs/nvs_stub.c fakes/fake_led.c fakes/fake_ota.c)
target_compile_definitions(test_wifi PRIVATE CONFIG_APP_HAS_WIFI=1 CONFIG_APP_SETUP_WINDOW_SEC=300)

set(rest_auth_srcs ../main/rest_auth.c ../main/auth.c ../main/bytes.c stubs/nvs_stub.c stubs/psa_stub.c)
add_tt_test_stubbed(test_rest_json ../main/rest_json.c ../main/wifi_sm.c ${rest_auth_srcs})
target_link_libraries(test_rest_json PRIVATE cjson)
add_tt_test_stubbed(test_rest_auth ${rest_auth_srcs})
foreach(t test_rest test_rest_sse test_rest_hmac)
    add_tt_test_stubbed(${t} ../main/rest.c ../main/rest_sse.c ../main/rest_json.c ../main/wifi_sm.c
                             ../main/api.c ../main/utf8.c ../main/pairing.c ../main/debug.c ../main/debug_log.c
                             ${rest_auth_srcs} stubs/httpd_stub.c stubs/setup_page_stub.c fakes/fake_wifi.c fakes/fake_ota.c
                             fakes/fake_ports.c fakes/fake_led.c fakes/fake_button.c fakes/fake_config.c)
    target_link_libraries(${t} PRIVATE cjson)
    target_compile_definitions(${t} PRIVATE CONFIG_APP_HAS_WIFI=1 CONFIG_APP_SETUP_WINDOW_SEC=300)
endforeach()
target_compile_definitions(test_rest_hmac PRIVATE CONFIG_APP_WIFI_AUTH_HMAC=1)
target_compile_definitions(test_rest_sse PRIVATE CONFIG_APP_DEBUG_LOGS=1 CONFIG_APP_DEBUG_LOGS_BUFFER_BYTES=1024)

add_tt_test_stubbed(test_ble       ../main/ble.c ../main/ble_proto.c ../main/bytes.c ../main/api.c ../main/utf8.c ../main/pairing.c
                                   ../main/debug.c fakes/fake_button.c stubs/ble_stubs.c
                                   fakes/fake_ports.c fakes/fake_led.c fakes/fake_ota.c
                                   fakes/fake_config.c fakes/fake_wifi.c)
target_compile_definitions(test_ble PRIVATE CONFIG_APP_BLE_WIFI_SETUP=1)
