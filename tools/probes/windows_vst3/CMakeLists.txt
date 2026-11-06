cmake_minimum_required(VERSION 3.21)
project(NewsRSWindowsVst3Check LANGUAGES CXX)

if(NOT WIN32 OR NOT DEFINED VST3_SDK_DIR)
  message(FATAL_ERROR "Windows and an explicitly supplied VST3_SDK_DIR are required")
endif()
set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
get_filename_component(ROOT "${CMAKE_CURRENT_LIST_DIR}/../../.." ABSOLUTE)
set(SDK "${VST3_SDK_DIR}")
set(SDK_COMMON
  "${SDK}/pluginterfaces/base/funknown.cpp"
  "${SDK}/pluginterfaces/base/coreiids.cpp"
  "${SDK}/public.sdk/source/vst/vstinitiids.cpp")
add_executable(newsrs_vst3_host
  "${ROOT}/native/vst3_host/main.cpp"
  "${SDK}/public.sdk/source/vst/hosting/module.cpp"
  "${SDK}/public.sdk/source/vst/hosting/module_win32.cpp"
  "${SDK}/public.sdk/source/vst/hosting/hostclasses.cpp"
  "${SDK}/public.sdk/source/vst/hosting/pluginterfacesupport.cpp"
  "${SDK}/public.sdk/source/vst/utility/stringconvert.cpp"
  "${SDK}/public.sdk/source/common/commonstringconvert.cpp"
  ${SDK_COMMON})
target_include_directories(newsrs_vst3_host PRIVATE "${SDK}")
target_compile_definitions(newsrs_vst3_host PRIVATE _CRT_SECURE_NO_WARNINGS)
target_link_libraries(newsrs_vst3_host PRIVATE shell32 ole32 uuid)

add_library(newsrs_vst3_fixture SHARED
  "${ROOT}/backend/tests/fixtures/vst3_delay_fixture.cpp" ${SDK_COMMON})
target_include_directories(newsrs_vst3_fixture PRIVATE "${SDK}")
target_compile_definitions(newsrs_vst3_fixture PRIVATE _CRT_SECURE_NO_WARNINGS)
target_link_libraries(newsrs_vst3_fixture PRIVATE ole32 uuid)

add_library(newsrs_vst3_realtime_fixture SHARED
  "${ROOT}/backend/tests/fixtures/vst3_delay_fixture.cpp" ${SDK_COMMON})
target_include_directories(newsrs_vst3_realtime_fixture PRIVATE "${SDK}")
target_compile_definitions(newsrs_vst3_realtime_fixture PRIVATE _CRT_SECURE_NO_WARNINGS NEWSRS_TEST_REALTIME_ONLY)
target_link_libraries(newsrs_vst3_realtime_fixture PRIVATE ole32 uuid)

add_library(newsrs_vst3_gain_fixture SHARED
  "${ROOT}/backend/tests/fixtures/vst3_delay_fixture.cpp" ${SDK_COMMON})
target_include_directories(newsrs_vst3_gain_fixture PRIVATE "${SDK}")
target_compile_definitions(newsrs_vst3_gain_fixture PRIVATE
  _CRT_SECURE_NO_WARNINGS NEWSRS_TEST_REALTIME_ONLY NEWSRS_TEST_GAIN_DIVISOR=4)
target_link_libraries(newsrs_vst3_gain_fixture PRIVATE ole32 uuid)

add_executable(newsrs_vst3_scan_fault_host "${CMAKE_CURRENT_LIST_DIR}/scan_fault_host.cpp")
target_compile_definitions(newsrs_vst3_scan_fault_host PRIVATE _CRT_SECURE_NO_WARNINGS)

add_executable(newsrs_vst3_appcontainer_probe "${CMAKE_CURRENT_LIST_DIR}/appcontainer_probe.cpp")
target_compile_definitions(newsrs_vst3_appcontainer_probe PRIVATE _WIN32_WINNT=0x0A00)
target_link_libraries(newsrs_vst3_appcontainer_probe PRIVATE userenv advapi32 ws2_32)

foreach(fault IN ITEMS crash stall)
  add_library(newsrs_vst3_${fault}_fixture SHARED
    "${ROOT}/backend/tests/fixtures/vst3_delay_fixture.cpp" ${SDK_COMMON})
  target_include_directories(newsrs_vst3_${fault}_fixture PRIVATE "${SDK}")
  target_compile_definitions(newsrs_vst3_${fault}_fixture PRIVATE
    _CRT_SECURE_NO_WARNINGS NEWSRS_TEST_REALTIME_ONLY NEWSRS_TEST_FAILURE_AFTER_BLOCKS=2)
  if(fault STREQUAL "stall")
    target_compile_definitions(newsrs_vst3_${fault}_fixture PRIVATE NEWSRS_TEST_STALL_PROCESS)
  endif()
  target_link_libraries(newsrs_vst3_${fault}_fixture PRIVATE ole32 uuid)
endforeach()
