// Minimal C API over PSI's DRS library for the DRS4 evaluation board,
// loaded from Python with ctypes (chattct.digitizer.drs4).
//
// Build against the PSI drs4eb sources (5.0.6): see Makefile in this folder.
// Handles one board (the first one found), like the original DRSLV.dll.

#include <cstdio>
#include <cstring>
#include <chrono>
#include <thread>

#include "DRS.h"

namespace {
DRS *g_drs = nullptr;
DRSBoard *g_board = nullptr;
char g_err[256] = "";

void set_err(const char *msg) { std::snprintf(g_err, sizeof g_err, "%s", msg); }
}  // namespace

extern "C" {

const char *drs4_last_error() { return g_err; }

// Returns the number of boards found; opens and initializes board `index`.
int drs4_open(int index) {
  if (g_drs) return g_drs->GetNumberOfBoards();
  g_drs = new DRS();
  char err[256];
  if (g_drs->GetError(err, sizeof err)) {
    set_err(err);
    delete g_drs;
    g_drs = nullptr;
    return -1;
  }
  int n = g_drs->GetNumberOfBoards();
  if (n <= index) {
    set_err("no DRS4 evaluation board found");
    delete g_drs;
    g_drs = nullptr;
    return 0;
  }
  g_board = g_drs->GetBoard(index);
  g_board->Init();
  return n;
}

void drs4_close() {
  delete g_drs;  // deletes the boards too
  g_drs = nullptr;
  g_board = nullptr;
}

int drs4_info(int *serial, int *firmware, int *board_type, int *tcal_valid, int *vcal_valid) {
  if (!g_board) return -1;
  *serial = g_board->GetBoardSerialNumber();
  *firmware = g_board->GetFirmwareVersion();
  *board_type = g_board->GetBoardType();
  *tcal_valid = g_board->IsTimingCalibrationValid() ? 1 : 0;
  *vcal_valid = g_board->IsVoltageCalibrationValid() ? 1 : 0;
  return 0;
}

// freq_ghz: sampling rate (0.7 - 5.12); range_center_v: input range center (-0.5..0.5 V around it).
int drs4_configure(double freq_ghz, double range_center_v, const char *calib_dir) {
  if (!g_board) return -1;
  if (calib_dir && *calib_dir) g_board->SetCalibrationDirectory(calib_dir);
  g_board->SetFrequency(freq_ghz, true);
  g_board->SetTranspMode(1);  // needed for the analog trigger
  g_board->SetInputRange(range_center_v);
  return 0;
}

double drs4_true_frequency() { return g_board ? g_board->GetTrueFrequency() : 0.0; }

// source_mask: bit 0..3 = CH1..CH4, bit 4 = external trigger (V4/V5 boards).
int drs4_set_trigger(int source_mask, double level_v, int negative_edge, int delay_ns) {
  if (!g_board) return -1;
  if (g_board->GetBoardType() >= 8) {
    g_board->EnableTrigger(1, 0);
    g_board->SetTriggerConfig(source_mask);
  } else {
    g_board->EnableTrigger(source_mask & (1 << 4) ? 1 : 0, source_mask & 0xF ? 1 : 0);
    g_board->SetTriggerConfig(source_mask & 0xF);
  }
  g_board->SetTriggerLevel(level_v);
  g_board->SetTriggerPolarity(negative_edge != 0);
  g_board->SetTriggerDelayNs(delay_ns);
  return 0;
}

// Take one event. time_ns and wave_mv are float[4*1024] (row per input channel).
// Returns 1 on success, 0 on timeout, -1 on error. soft_trigger forces an event.
int drs4_acquire(int timeout_ms, int soft_trigger, float *time_ns, float *wave_mv) {
  if (!g_board) return -1;
  g_board->StartDomino();
  if (soft_trigger) g_board->SoftTrigger();
  auto t0 = std::chrono::steady_clock::now();
  while (g_board->IsBusy()) {
    if (timeout_ms >= 0 &&
        std::chrono::steady_clock::now() - t0 > std::chrono::milliseconds(timeout_ms)) {
      g_board->SoftTrigger();  // release the board, discard the event
      while (g_board->IsBusy()) {
      }
      return 0;
    }
    std::this_thread::sleep_for(std::chrono::microseconds(50));
  }
  g_board->TransferWaves(0, 8);
  int tc = g_board->GetTriggerCell(0);
  // Evaluation board: input n is on DRS channels 2n and 2n+1; read channel 2n.
  for (int ch = 0; ch < 4; ch++) {
    g_board->GetTime(0, 2 * ch, tc, time_ns + ch * 1024);
    g_board->GetWave(0, 2 * ch, wave_mv + ch * 1024);
  }
  return 1;
}

}  // extern "C"
