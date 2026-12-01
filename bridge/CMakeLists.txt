cmake_minimum_required(VERSION 3.25)
project(qdbridge LANGUAGES C CXX)
set(CMAKE_CXX_STANDARD 23)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_MSVC_RUNTIME_LIBRARY "MultiThreaded")

set(QD_SDK ${CMAKE_CURRENT_SOURCE_DIR}/../sdk/CppSDK CACHE PATH "Dumper-7 C++ SDK of the game")
set(COOPBRIDGE ${CMAKE_CURRENT_SOURCE_DIR}/../third_party/coopbridge/include CACHE PATH "coopbridge headers (from the Co-op Anything hub, MIT)")

add_compile_options(/utf-8 /MP /bigobj /permissive- /W3 /wd4244 /wd4267 /wd4018 /wd4005 /EHsc)
add_compile_definitions(WIN32_LEAN_AND_MEAN NOMINMAX _CRT_SECURE_NO_WARNINGS)

add_library(qdbridge SHARED
    qdbridge.cpp
    ${QD_SDK}/SDK/Basic.cpp
    ${QD_SDK}/SDK/CoreUObject_functions.cpp
    ${QD_SDK}/SDK/Engine_functions.cpp)
target_include_directories(qdbridge PRIVATE ${QD_SDK} ${COOPBRIDGE})
target_link_libraries(qdbridge PRIVATE ws2_32 user32 dbghelp)
# symbols next to the dll: the hang watchdog's stack report names bridge functions too
target_compile_options(qdbridge PRIVATE $<$<CONFIG:Release>:/Zi>)
target_link_options(qdbridge PRIVATE $<$<CONFIG:Release>:/DEBUG /OPT:REF /OPT:ICF>)

# labguard.dll: loaded into every copy before it starts, so the copies never take the owner's focus or mouse
# (see labguard.cpp). MinHook (BSD-2-Clause) comes from the Knights' Domain checkout setup.py clones next to the lab.
set(MINHOOK ${CMAKE_CURRENT_SOURCE_DIR}/../../knights-domain/vendor/minhook CACHE PATH "MinHook sources")
file(GLOB_RECURSE LABGUARD_MINHOOK_SRC ${MINHOOK}/src/*.c)
add_library(labguard SHARED labguard.cpp ${LABGUARD_MINHOOK_SRC})
target_include_directories(labguard PRIVATE ${MINHOOK}/include)
target_link_libraries(labguard PRIVATE user32)
