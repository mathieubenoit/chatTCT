# Builds libchattct_drs4.so (Linux) or libchattct_drs4.dylib (macOS) from PSI's DRS4
# evaluation-board sources.
#
#   make DRS_SRC=/path/to/drs4eb/software install
#
# Get the sources from https://www.psi.ch/en/ltp-muon-physics/software-download,
# https://bitbucket.org/ritt/drs4eb/ or `apt source drs4eb` on Debian/Ubuntu.
# On Windows use CMakeLists.txt instead (see docs/installation.md).
#
# Needs libusb-1.0 development headers (Linux: `apt install libusb-1.0-0-dev`; macOS: `brew install libusb pkg-config`).
#
# The PSI library is GPL-3.0, so the resulting shared library is GPL-3.0 too.

DRS_SRC ?= $(error set DRS_SRC to the drs4eb 'software' directory)
UNAME := $(shell uname -s)
BUILD = build
LIBDIR = $(HOME)/.local/lib

ifeq ($(UNAME),Darwin)
  # Apple clang; libusb from Homebrew (Apple Silicon: /opt/homebrew, Intel: /usr/local).
  # Ask brew directly: a MacPorts pkg-config earlier in PATH would not see Homebrew's libusb.
  CXX = clang++
  CC = clang
  OSFLAG = -DOS_DARWIN
  LIBUSB_PREFIX ?= $(shell brew --prefix libusb 2>/dev/null)
  ifneq ($(LIBUSB_PREFIX),)
    USB_CFLAGS = -I$(LIBUSB_PREFIX)/include/libusb-1.0
    USB_LIBS = -L$(LIBUSB_PREFIX)/lib -lusb-1.0
  else
    USB_CFLAGS := $(shell pkg-config --cflags libusb-1.0)
    USB_LIBS := $(shell pkg-config --libs libusb-1.0)
  endif
  OUT = $(BUILD)/libchattct_drs4.dylib
  SHARED = -dynamiclib -install_name $(LIBDIR)/libchattct_drs4.dylib
else
  CXX ?= g++
  CC ?= gcc
  OSFLAG = -DOS_LINUX
  USB_CFLAGS = -I/usr/include/libusb-1.0
  USB_LIBS = -lusb-1.0
  OUT = $(BUILD)/libchattct_drs4.so
  SHARED = -shared
endif

FLAGS = -O2 -fPIC $(OSFLAG) -DHAVE_USB -DHAVE_LIBUSB10 \
        -I$(DRS_SRC)/include -I$(DRS_SRC)/mxml $(USB_CFLAGS) -w
LIBS = -lpthread $(USB_LIBS)

OBJS = $(BUILD)/DRS.o $(BUILD)/averager.o $(BUILD)/musbstd.o $(BUILD)/mxml.o \
       $(BUILD)/strlcpy.o $(BUILD)/drs4shim.o

all: $(OUT)

$(BUILD):
	mkdir -p $(BUILD)

$(BUILD)/DRS.o: $(DRS_SRC)/src/DRS.cpp | $(BUILD)
	$(CXX) $(FLAGS) -c $< -o $@
$(BUILD)/averager.o: $(DRS_SRC)/src/averager.cpp | $(BUILD)
	$(CXX) $(FLAGS) -c $< -o $@
$(BUILD)/musbstd.o: $(DRS_SRC)/src/musbstd.c | $(BUILD)
	$(CC) $(FLAGS) -c $< -o $@
# mxml/strlcpy are .c in the release tarballs and .cxx in the git tree
MXML_SRC = $(firstword $(wildcard $(DRS_SRC)/mxml/mxml.c $(DRS_SRC)/mxml/mxml.cxx $(DRS_SRC)/src/mxml.c))
STRLCPY_SRC = $(firstword $(wildcard $(DRS_SRC)/mxml/strlcpy.c $(DRS_SRC)/mxml/strlcpy.cxx $(DRS_SRC)/src/strlcpy.c))

$(BUILD)/mxml.o: $(MXML_SRC) | $(BUILD)
	$(CXX) $(FLAGS) -c $< -o $@
$(BUILD)/strlcpy.o: $(STRLCPY_SRC) | $(BUILD)
	$(CXX) $(FLAGS) -c $< -o $@
$(BUILD)/drs4shim.o: drs4shim.cpp | $(BUILD)
	$(CXX) $(FLAGS) -c $< -o $@

$(OUT): $(OBJS)
	$(CXX) $(SHARED) -o $@ $(OBJS) $(LIBS)

install: $(OUT)
	mkdir -p $(LIBDIR)
	cp $(OUT) $(LIBDIR)/
	chmod 755 $(LIBDIR)/$(notdir $(OUT))

clean:
	rm -rf $(BUILD)

.PHONY: all install clean
