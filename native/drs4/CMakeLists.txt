# Builds the ChatTCT DRS4 shim from PSI's DRS4 evaluation-board sources with CMake.
# Works on Windows (Visual Studio), Linux and macOS:
#
#   cmake -S native/drs4 -B native/drs4/build -DDRS_SRC=/path/to/drs/software
#   cmake --build native/drs4/build --config Release
#   cmake --install native/drs4/build --config Release
#
# The library is installed to ~/.local/lib (ChatTCT looks there), or set
# CMAKE_INSTALL_PREFIX to install it elsewhere and point CHATTCT_DRS4_LIB at it.
#
# On Windows the PSI code talks to the board through PSI's own USB driver,
# installed by PSI's DRS4 Windows software; no libusb is needed. On Linux and
# macOS it uses libusb-1.0.
#
# The PSI library is GPL-3.0, so the resulting shared library is GPL-3.0 too.

cmake_minimum_required(VERSION 3.15)
project(chattct_drs4 C CXX)

set(DRS_SRC "" CACHE PATH "The 'software' folder of PSI's DRS4 sources")
if(NOT DRS_SRC OR NOT EXISTS "${DRS_SRC}/src/DRS.cpp")
  message(FATAL_ERROR "Set DRS_SRC to the 'software' folder of PSI's DRS4 sources, "
                      "for example -DDRS_SRC=C:/drs/software")
endif()

if(CMAKE_INSTALL_PREFIX_INITIALIZED_TO_DEFAULT)
  file(TO_CMAKE_PATH "$ENV{HOME}" _home)
  if(WIN32)
    file(TO_CMAKE_PATH "$ENV{USERPROFILE}" _home)
  endif()
  set(CMAKE_INSTALL_PREFIX "${_home}/.local" CACHE PATH "Install prefix" FORCE)
endif()

# mxml and strlcpy are .c in the release tarballs and .cxx in PSI's git tree.
file(GLOB _mxml "${DRS_SRC}/mxml/mxml.c" "${DRS_SRC}/mxml/mxml.cxx" "${DRS_SRC}/src/mxml.c")
file(GLOB _strlcpy "${DRS_SRC}/mxml/strlcpy.c" "${DRS_SRC}/mxml/strlcpy.cxx" "${DRS_SRC}/src/strlcpy.c")
list(GET _mxml 0 _mxml)
list(GET _strlcpy 0 _strlcpy)

add_library(chattct_drs4 SHARED
  drs4shim.cpp
  "${DRS_SRC}/src/DRS.cpp"
  "${DRS_SRC}/src/averager.cpp"
  "${DRS_SRC}/src/musbstd.c"
  "${_mxml}"
  "${_strlcpy}")
set_source_files_properties("${_mxml}" "${_strlcpy}" PROPERTIES LANGUAGE CXX)
target_include_directories(chattct_drs4 PRIVATE "${DRS_SRC}/include" "${DRS_SRC}/mxml")
target_compile_definitions(chattct_drs4 PRIVATE HAVE_USB)
set_target_properties(chattct_drs4 PROPERTIES
  WINDOWS_EXPORT_ALL_SYMBOLS ON
  POSITION_INDEPENDENT_CODE ON)

if(MSVC)
  # DRS.cpp expects C linkage for mxml under MSVC; mxml is C++ (see mxml_bridge_*.cpp).
  target_sources(chattct_drs4 PRIVATE mxml_bridge_cxx.cpp mxml_bridge_c.cpp)
  target_compile_definitions(chattct_drs4 PRIVATE _CRT_SECURE_NO_WARNINGS)
  target_compile_options(chattct_drs4 PRIVATE /W0)
  target_link_libraries(chattct_drs4 PRIVATE setupapi)
elseif(WIN32)
  message(FATAL_ERROR "On Windows build with Visual Studio (MSVC); PSI's code needs it for USB access")
else()
  find_package(PkgConfig REQUIRED)
  pkg_check_modules(LIBUSB REQUIRED IMPORTED_TARGET libusb-1.0)
  find_package(Threads REQUIRED)
  if(APPLE)
    target_compile_definitions(chattct_drs4 PRIVATE OS_DARWIN)
  else()
    target_compile_definitions(chattct_drs4 PRIVATE OS_LINUX)
  endif()
  target_compile_definitions(chattct_drs4 PRIVATE HAVE_LIBUSB10)
  target_compile_options(chattct_drs4 PRIVATE -w)
  target_link_libraries(chattct_drs4 PRIVATE PkgConfig::LIBUSB Threads::Threads)
  set_target_properties(chattct_drs4 PROPERTIES PREFIX "lib")
endif()

install(TARGETS chattct_drs4
  LIBRARY DESTINATION lib
  RUNTIME DESTINATION lib)
