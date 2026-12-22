cmake_minimum_required(VERSION 3.16)
project(drone_sim CXX)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)
if(NOT CMAKE_BUILD_TYPE)
  set(CMAKE_BUILD_TYPE RelWithDebInfo)
endif()

# Flight code. Leave as is.
add_library(drone_core STATIC
  src/frame.cpp
  src/vehicle.cpp
)
target_include_directories(drone_core PUBLIC src)
target_compile_options(drone_core PRIVATE -Wall -Wextra)

# OpenSSL for SecureLink. On macOS, use Homebrew's copy.
if(APPLE AND NOT OPENSSL_ROOT_DIR)
  foreach(dir /opt/homebrew/opt/openssl@3 /usr/local/opt/openssl@3)
    if(EXISTS ${dir})
      set(OPENSSL_ROOT_DIR ${dir})
      break()
    endif()
  endforeach()
endif()
find_package(OpenSSL REQUIRED)

# The link. This is yours: add your SecureLink sources and any libraries it needs here.
add_library(drone_link STATIC
  link/link_factory.cpp
  link/plain_link.cpp
  link/ws_util.cpp
  link/secure_link.cpp
)
target_include_directories(drone_link PUBLIC link)
target_link_libraries(drone_link PUBLIC OpenSSL::SSL OpenSSL::Crypto)
target_compile_options(drone_link PRIVATE -Wall -Wextra)

add_executable(drone_sim src/main.cpp)
target_link_libraries(drone_sim PRIVATE drone_core drone_link)
target_compile_options(drone_sim PRIVATE -Wall -Wextra)
