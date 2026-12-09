#include "egl_frame_pacer.h"

#include <mmsystem.h>

#include <atomic>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstring>

#ifndef DST_MOD_ID
#define DST_MOD_ID "dst_native_fps"
#endif

namespace dst_native_pacer {

namespace {

using EglSwapBuffersFn = unsigned int(__stdcall*)(void* display, void* surface);
using EglSwapIntervalFn = unsigned int(__stdcall*)(void* display, int interval);

struct PacerConfig {
    int target_fps = 0;      // 0 = auto monitor Hz; >= 900 = unlimited
    int unlock_vsync = 1;
    int unlock_60cap = 1;
    int telemetry = 1;
};

HMODULE g_self_module = nullptr;
HANDLE g_worker_thread = nullptr;
HANDLE g_stop_event = nullptr;
std::atomic<bool> g_running{false};
std::atomic<bool> g_timer_period_active{false};

PacerConfig g_cfg{};
int g_monitor_hz = 240;
std::atomic<int> g_egl_hooked{0};
std::atomic<int> g_cap_unlocked{0};
std::atomic<int> g_vsync_applied{0};

EglSwapBuffersFn g_orig_swap_buffers = nullptr;
EglSwapIntervalFn g_orig_swap_interval = nullptr;
void** g_iat_swap_buffers_slot = nullptr;
void** g_iat_swap_interval_slot = nullptr;

float* g_rdata_cap_slot = nullptr;
float g_rdata_cap_original = 1.0f / 60.0f;

LARGE_INTEGER g_qpc_freq{};
LARGE_INTEGER g_last_frame_qpc{};
LARGE_INTEGER g_last_telemetry_qpc{};
LARGE_INTEGER g_last_cfg_check_qpc{};
FILETIME g_last_cfg_mtime{};
uint64_t g_frames_in_window = 0;

wchar_t g_base_dir[MAX_PATH] = {};

bool EqualsIgnoreCaseA(const char* a, const char* b) {
    if (a == nullptr || b == nullptr) return false;
    while (*a != '\0' && *b != '\0') {
        char ca = (*a >= 'A' && *a <= 'Z') ? static_cast<char>(*a + 32) : *a;
        char cb = (*b >= 'A' && *b <= 'Z') ? static_cast<char>(*b + 32) : *b;
        if (ca != cb) return false;
        ++a;
        ++b;
    }
    return *a == '\0' && *b == '\0';
}

bool EndsWithIgnoreCaseW(const wchar_t* str, const wchar_t* suffix) {
    size_t slen = wcslen(str);
    size_t flen = wcslen(suffix);
    if (flen > slen) return false;
    const wchar_t* tail = str + (slen - flen);
    for (size_t i = 0; i < flen; ++i) {
        wchar_t ca = (tail[i] >= L'A' && tail[i] <= L'Z') ? static_cast<wchar_t>(tail[i] + 32) : tail[i];
        wchar_t cb = (suffix[i] >= L'A' && suffix[i] <= L'Z') ? static_cast<wchar_t>(suffix[i] + 32) : suffix[i];
        if (ca != cb) return false;
    }
    return true;
}

bool IsDstClientHost() {
    wchar_t exe_path[MAX_PATH] = {};
    DWORD len = GetModuleFileNameW(nullptr, exe_path, MAX_PATH);
    if (len == 0 || len >= MAX_PATH) return false;
    return EndsWithIgnoreCaseW(exe_path, L"dontstarve_steam_x64.exe") ||
           EndsWithIgnoreCaseW(exe_path, L"dontstarve_steam.exe");
}

void ResolveBaseDir(HMODULE mod) {
    wchar_t path[MAX_PATH] = {};
    DWORD len = GetModuleFileNameW(mod, path, MAX_PATH);
    if (len == 0 || len >= MAX_PATH) return;
    wchar_t* slash = wcsrchr(path, L'\\');
    if (slash != nullptr) {
        *(slash + 1) = L'\0';
        wcsncpy(g_base_dir, path, MAX_PATH - 1);
        g_base_dir[MAX_PATH - 1] = L'\0';
    }
}

void BuildSiblingPath(wchar_t* out, size_t cap, const char* ascii_name) {
    out[0] = L'\0';
    size_t idx = 0;
    while (g_base_dir[idx] != L'\0' && idx + 1 < cap) {
        out[idx] = g_base_dir[idx];
        ++idx;
    }
    for (size_t i = 0; ascii_name[i] != '\0' && idx + 1 < cap; ++i) {
        out[idx++] = static_cast<wchar_t>(static_cast<unsigned char>(ascii_name[i]));
    }
    out[idx] = L'\0';
}

int DetectMonitorRefreshRate() {
    DEVMODEW dm{};
    dm.dmSize = sizeof(dm);
    if (EnumDisplaySettingsW(nullptr, ENUM_CURRENT_SETTINGS, &dm) &&
        dm.dmDisplayFrequency >= 30 && dm.dmDisplayFrequency <= 500) {
        return static_cast<int>(dm.dmDisplayFrequency);
    }
    return 240;
}

int EffectiveTargetFps() {
    int t = g_cfg.target_fps;
    if (t <= 0) return g_monitor_hz;
    if (t >= 900) return 0;  // unlimited
    if (t < 30) return 30;
    if (t > 480) return 480;
    return t;
}

int ParseIntSafe(const char* s, int fallback) {
    if (s == nullptr) return fallback;
    while (*s == ' ' || *s == '\t') ++s;
    if (*s == '\0') return fallback;
    int sign = 1;
    if (*s == '-') {
        sign = -1;
        ++s;
    }
    if (*s < '0' || *s > '9') return fallback;
    long val = 0;
    while (*s >= '0' && *s <= '9') {
        val = val * 10 + (*s - '0');
        if (val > 100000) break;
        ++s;
    }
    return static_cast<int>(val * sign);
}

void LoadConfigIfChanged(bool force) {
    wchar_t cfg_path[MAX_PATH] = {};
    BuildSiblingPath(cfg_path, MAX_PATH, DST_MOD_ID ".cfg");
    if (cfg_path[0] == L'\0') return;

    WIN32_FILE_ATTRIBUTE_DATA attrs{};
    if (!GetFileAttributesExW(cfg_path, GetFileExInfoStandard, &attrs)) {
        return;
    }
    if (!force &&
        attrs.ftLastWriteTime.dwLowDateTime == g_last_cfg_mtime.dwLowDateTime &&
        attrs.ftLastWriteTime.dwHighDateTime == g_last_cfg_mtime.dwHighDateTime) {
        return;
    }
    g_last_cfg_mtime = attrs.ftLastWriteTime;

    HANDLE h = CreateFileW(cfg_path, GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_WRITE, nullptr, OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, nullptr);
    if (h == INVALID_HANDLE_VALUE) return;

    char buf[2048] = {};
    DWORD read_bytes = 0;
    if (ReadFile(h, buf, sizeof(buf) - 1, &read_bytes, nullptr) && read_bytes > 0) {
        buf[read_bytes] = '\0';
        PacerConfig next = g_cfg;
        char* cursor = buf;
        while (*cursor != '\0') {
            char* line = cursor;
            while (*cursor != '\0' && *cursor != '\r' && *cursor != '\n') ++cursor;
            if (*cursor != '\0') {
                *cursor = '\0';
                ++cursor;
            }
            while (*line == ' ' || *line == '\t') ++line;
            if (*line == '\0' || *line == '#' || *line == ';') continue;
            char* eq = strchr(line, '=');
            if (eq == nullptr) continue;
            *eq = '\0';
            char* val = eq + 1;
            char* kend = eq - 1;
            while (kend >= line && (*kend == ' ' || *kend == '\t')) {
                *kend = '\0';
                --kend;
            }
            if (EqualsIgnoreCaseA(line, "target_fps")) next.target_fps = ParseIntSafe(val, next.target_fps);
            else if (EqualsIgnoreCaseA(line, "unlock_vsync")) next.unlock_vsync = ParseIntSafe(val, next.unlock_vsync) != 0 ? 1 : 0;
            else if (EqualsIgnoreCaseA(line, "unlock_60cap")) next.unlock_60cap = ParseIntSafe(val, next.unlock_60cap) != 0 ? 1 : 0;
            else if (EqualsIgnoreCaseA(line, "telemetry")) next.telemetry = ParseIntSafe(val, next.telemetry) != 0 ? 1 : 0;
        }
        g_cfg = next;
    }
    CloseHandle(h);
}

void WriteTelemetryAtomic(double fps, double frame_ms) {
    if (g_cfg.telemetry == 0) return;
    wchar_t final_path[MAX_PATH] = {};
    wchar_t tmp_path[MAX_PATH] = {};
    BuildSiblingPath(final_path, MAX_PATH, DST_MOD_ID "_status.txt");
    BuildSiblingPath(tmp_path, MAX_PATH, DST_MOD_ID "_status.tmp");
    if (final_path[0] == L'\0' || tmp_path[0] == L'\0') return;

    char body[512] = {};
    int n = std::snprintf(
        body,
        sizeof(body),
        "active=1\nfps=%.2f\nframe_ms=%.2f\ntarget_fps=%d\nmonitor_hz=%d\negl_hooked=%d\ncap_unlocked=%d\nvsync_unlocked=%d\n",
        fps,
        frame_ms,
        EffectiveTargetFps(),
        g_monitor_hz,
        g_egl_hooked.load(),
        g_cap_unlocked.load(),
        g_cfg.unlock_vsync
    );
    if (n <= 0) return;

    HANDLE h = CreateFileW(tmp_path, GENERIC_WRITE, 0, nullptr, CREATE_ALWAYS, FILE_ATTRIBUTE_NORMAL, nullptr);
    if (h == INVALID_HANDLE_VALUE) return;
    DWORD written = 0;
    WriteFile(h, body, static_cast<DWORD>(n), &written, nullptr);
    CloseHandle(h);
    MoveFileExW(tmp_path, final_path, MOVEFILE_REPLACE_EXISTING);
}

bool WriteProtectedPointer(void** slot, void* value) {
    DWORD old_prot = 0;
    if (!VirtualProtect(slot, sizeof(void*), PAGE_READWRITE, &old_prot)) {
        return false;
    }
    *slot = value;
    VirtualProtect(slot, sizeof(void*), old_prot, &old_prot);
    return true;
}

bool WriteProtectedFloat(float* slot, float value) {
    DWORD old_prot = 0;
    if (!VirtualProtect(slot, sizeof(float), PAGE_READWRITE, &old_prot)) {
        return false;
    }
    *slot = value;
    VirtualProtect(slot, sizeof(float), old_prot, &old_prot);
    return true;
}

void ApplyDynamic60CapUnlock() {
    if (g_cfg.unlock_60cap == 0) return;
    HMODULE host = GetModuleHandleW(nullptr);
    if (host == nullptr) return;

    auto* base = reinterpret_cast<uint8_t*>(host);
    auto* dos = reinterpret_cast<IMAGE_DOS_HEADER*>(base);
    if (dos->e_magic != IMAGE_DOS_SIGNATURE) return;
    auto* nt = reinterpret_cast<IMAGE_NT_HEADERS64*>(base + dos->e_lfanew);
    if (nt->Signature != IMAGE_NT_SIGNATURE || nt->OptionalHeader.Magic != IMAGE_NT_OPTIONAL_HDR64_MAGIC) return;

    IMAGE_SECTION_HEADER* sec = IMAGE_FIRST_SECTION(nt);
    const IMAGE_SECTION_HEADER* rdata = nullptr;
    const IMAGE_SECTION_HEADER* text = nullptr;
    for (WORD i = 0; i < nt->FileHeader.NumberOfSections; ++i) {
        if (std::strncmp(reinterpret_cast<const char*>(sec[i].Name), ".rdata", 6) == 0) rdata = &sec[i];
        if (std::strncmp(reinterpret_cast<const char*>(sec[i].Name), ".text", 5) == 0) text = &sec[i];
    }
    if (rdata == nullptr || text == nullptr) return;

    // Locate unique f32(1/60) = 0x3C888889 in .rdata.
    const uint32_t target_bits = 0x3C888889U;
    uint32_t match_count = 0;
    uint32_t match_rva = 0;
    uint8_t* rdata_ptr = base + rdata->VirtualAddress;
    uint32_t rdata_len = rdata->Misc.VirtualSize;
    for (uint32_t off = 0; off + 4 <= rdata_len; off += 4) {
        uint32_t val = 0;
        std::memcpy(&val, rdata_ptr + off, 4);
        if (val == target_bits) {
            ++match_count;
            match_rva = rdata->VirtualAddress + off;
        }
    }
    if (match_count != 1) return;

    // Confirm .text references this .rdata float via `movss xmm0, [rip+disp]; movss [reg+0x1D0], xmm0`.
    bool verified_xref = false;
    uint8_t* text_ptr = base + text->VirtualAddress;
    uint32_t text_len = text->Misc.VirtualSize;
    for (uint32_t off = 0; off + 16 <= text_len; ++off) {
        if (text_ptr[off] == 0xF3 && text_ptr[off + 1] == 0x0F && text_ptr[off + 2] == 0x10 &&
            (text_ptr[off + 3] & 0xC7) == 0x05) {
            int32_t disp = 0;
            std::memcpy(&disp, text_ptr + off + 4, 4);
            int64_t next_rva = static_cast<int64_t>(text->VirtualAddress + off + 8);
            if (next_rva + disp == static_cast<int64_t>(match_rva)) {
                // Check immediate store to [reg + 0x1D0] (F3 0F 11 ?? D0 01 00 00).
                if (text_ptr[off + 8] == 0xF3 && text_ptr[off + 9] == 0x0F && text_ptr[off + 10] == 0x11 &&
                    text_ptr[off + 12] == 0xD0 && text_ptr[off + 13] == 0x01 &&
                    text_ptr[off + 14] == 0x00 && text_ptr[off + 15] == 0x00) {
                    verified_xref = true;
                    break;
                }
            }
        }
    }
    if (!verified_xref) return;

    int eff = EffectiveTargetFps();
    float desired_fps = (eff > 60) ? static_cast<float>(eff) : 480.0f;
    float desired_dt = 1.0f / desired_fps;
    auto* slot = reinterpret_cast<float*>(base + match_rva);
    g_rdata_cap_original = *slot;
    if (WriteProtectedFloat(slot, desired_dt)) {
        g_rdata_cap_slot = slot;
        g_cap_unlocked.store(1);
    }
}

unsigned int __stdcall Hooked_eglSwapInterval(void* display, int interval) {
    if (g_orig_swap_interval == nullptr) return 0;
    int eff = (g_cfg.unlock_vsync != 0) ? 0 : interval;
    return g_orig_swap_interval(display, eff);
}

unsigned int __stdcall Hooked_eglSwapBuffers(void* display, void* surface) {
    if (g_cfg.unlock_vsync != 0 && g_orig_swap_interval != nullptr && g_vsync_applied.exchange(1) == 0) {
        g_orig_swap_interval(display, 0);
    }

    unsigned int res = (g_orig_swap_buffers != nullptr) ? g_orig_swap_buffers(display, surface) : 0;

    LARGE_INTEGER now{};
    QueryPerformanceCounter(&now);

    // Hybrid QPC frame pacer (sleep coarse remainder, spin final <1.8ms window).
    int target = EffectiveTargetFps();
    if (target > 0 && g_qpc_freq.QuadPart > 0 && g_last_frame_qpc.QuadPart > 0) {
        double target_ticks = static_cast<double>(g_qpc_freq.QuadPart) / static_cast<double>(target);
        int64_t deadline = g_last_frame_qpc.QuadPart + static_cast<int64_t>(target_ticks);
        while (now.QuadPart < deadline) {
            double remain_ms = static_cast<double>(deadline - now.QuadPart) * 1000.0 / static_cast<double>(g_qpc_freq.QuadPart);
            if (remain_ms > 2.0) {
                Sleep(1);
            } else {
                YieldProcessor();
            }
            QueryPerformanceCounter(&now);
        }
    }
    g_last_frame_qpc = now;

    ++g_frames_in_window;
    if (g_qpc_freq.QuadPart > 0) {
        double elapsed_sec = static_cast<double>(now.QuadPart - g_last_telemetry_qpc.QuadPart) / static_cast<double>(g_qpc_freq.QuadPart);
        if (elapsed_sec >= 0.5) {
            double fps = static_cast<double>(g_frames_in_window) / elapsed_sec;
            double frame_ms = (fps > 0.01) ? (1000.0 / fps) : 0.0;
            WriteTelemetryAtomic(fps, frame_ms);
            g_frames_in_window = 0;
            g_last_telemetry_qpc = now;
        }
        double cfg_elapsed = static_cast<double>(now.QuadPart - g_last_cfg_check_qpc.QuadPart) / static_cast<double>(g_qpc_freq.QuadPart);
        if (cfg_elapsed >= 2.0) {
            LoadConfigIfChanged(false);
            g_last_cfg_check_qpc = now;
        }
    }
    return res;
}

bool InstallEglIatHooks() {
    HMODULE hEgl = GetModuleHandleA("libEGL.dll");
    if (hEgl == nullptr) return false;

    void* orig_swap = reinterpret_cast<void*>(GetProcAddress(hEgl, "eglSwapBuffers"));
    void* orig_interval = reinterpret_cast<void*>(GetProcAddress(hEgl, "eglSwapInterval"));
    if (orig_swap == nullptr) return false;

    HMODULE host = GetModuleHandleW(nullptr);
    if (host == nullptr) return false;
    auto* base = reinterpret_cast<uint8_t*>(host);
    auto* dos = reinterpret_cast<IMAGE_DOS_HEADER*>(base);
    if (dos->e_magic != IMAGE_DOS_SIGNATURE) return false;
    auto* nt = reinterpret_cast<IMAGE_NT_HEADERS64*>(base + dos->e_lfanew);
    if (nt->Signature != IMAGE_NT_SIGNATURE) return false;

    const IMAGE_DATA_DIRECTORY& imp_dir = nt->OptionalHeader.DataDirectory[IMAGE_DIRECTORY_ENTRY_IMPORT];
    if (imp_dir.VirtualAddress == 0) return false;

    auto* desc = reinterpret_cast<IMAGE_IMPORT_DESCRIPTOR*>(base + imp_dir.VirtualAddress);
    bool hooked_swap = false;
    for (; desc->Name != 0; ++desc) {
        const char* dll_name = reinterpret_cast<const char*>(base + desc->Name);
        if (!EqualsIgnoreCaseA(dll_name, "libEGL.dll")) continue;

        auto* thunk = reinterpret_cast<IMAGE_THUNK_DATA64*>(base + desc->FirstThunk);
        for (; thunk->u1.Function != 0; ++thunk) {
            void** slot = reinterpret_cast<void**>(&thunk->u1.Function);
            if (*slot == orig_swap) {
                g_orig_swap_buffers = reinterpret_cast<EglSwapBuffersFn>(orig_swap);
                if (WriteProtectedPointer(slot, reinterpret_cast<void*>(&Hooked_eglSwapBuffers))) {
                    g_iat_swap_buffers_slot = slot;
                    hooked_swap = true;
                }
            } else if (orig_interval != nullptr && *slot == orig_interval) {
                g_orig_swap_interval = reinterpret_cast<EglSwapIntervalFn>(orig_interval);
                if (WriteProtectedPointer(slot, reinterpret_cast<void*>(&Hooked_eglSwapInterval))) {
                    g_iat_swap_interval_slot = slot;
                }
            }
        }
    }
    if (hooked_swap) {
        g_egl_hooked.store(1);
    }
    return hooked_swap;
}

DWORD WINAPI InitWorkerProc(LPVOID) {
    QueryPerformanceFrequency(&g_qpc_freq);
    QueryPerformanceCounter(&g_last_frame_qpc);
    g_last_telemetry_qpc = g_last_frame_qpc;
    g_last_cfg_check_qpc = g_last_frame_qpc;

    g_monitor_hz = DetectMonitorRefreshRate();
    LoadConfigIfChanged(true);

    if (timeBeginPeriod(1) == TIMERR_NOERROR) {
        g_timer_period_active.store(true);
    }

    ApplyDynamic60CapUnlock();

    // Poll cleanly for libEGL.dll (loaded early by DST RenderThread).
    for (int i = 0; i < 300 && g_running.load(); ++i) {
        if (InstallEglIatHooks()) {
            break;
        }
        if (g_stop_event != nullptr && WaitForSingleObject(g_stop_event, 50) == WAIT_OBJECT_0) {
            break;
        }
    }

    WriteTelemetryAtomic(0.0, 0.0);
    return 0;
}

}  // namespace

void Start(HMODULE self_module) {
    g_self_module = self_module;
    ResolveBaseDir(self_module);
    if (!IsDstClientHost()) {
        // Non-DST host (e.g. isolated ABI test loader): keep LoadLibrary/FreeLibrary 100% side-effect free.
        return;
    }
    g_running.store(true);
    g_stop_event = CreateEventW(nullptr, TRUE, FALSE, nullptr);
    g_worker_thread = CreateThread(nullptr, 0, InitWorkerProc, nullptr, 0, nullptr);
}

void Stop(bool process_terminating) {
    g_running.store(false);
    if (g_stop_event != nullptr) {
        SetEvent(g_stop_event);
    }
    if (!process_terminating && g_worker_thread != nullptr) {
        WaitForSingleObject(g_worker_thread, 1500);
    }
    if (g_worker_thread != nullptr) {
        CloseHandle(g_worker_thread);
        g_worker_thread = nullptr;
    }
    if (g_stop_event != nullptr) {
        CloseHandle(g_stop_event);
        g_stop_event = nullptr;
    }
    if (!process_terminating) {
        if (g_iat_swap_buffers_slot != nullptr && g_orig_swap_buffers != nullptr) {
            WriteProtectedPointer(g_iat_swap_buffers_slot, reinterpret_cast<void*>(g_orig_swap_buffers));
            g_iat_swap_buffers_slot = nullptr;
        }
        if (g_iat_swap_interval_slot != nullptr && g_orig_swap_interval != nullptr) {
            WriteProtectedPointer(g_iat_swap_interval_slot, reinterpret_cast<void*>(g_orig_swap_interval));
            g_iat_swap_interval_slot = nullptr;
        }
        if (g_rdata_cap_slot != nullptr) {
            WriteProtectedFloat(g_rdata_cap_slot, g_rdata_cap_original);
            g_rdata_cap_slot = nullptr;
        }
    }
    if (g_timer_period_active.exchange(false)) {
        timeEndPeriod(1);
    }
}

}  // namespace dst_native_pacer
