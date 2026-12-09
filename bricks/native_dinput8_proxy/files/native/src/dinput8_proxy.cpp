#define WIN32_LEAN_AND_MEAN
#include <windows.h>

#include <atomic>
#include <cstdint>

#if defined(DST_ENABLE_EGL_PACER)
#include "egl_frame_pacer.h"
#endif

namespace {

using DirectInput8CreateFn = HRESULT(WINAPI*)(
    HINSTANCE hinst,
    DWORD dwVersion,
    const void* riidltf,
    void** ppvOut,
    void* punkOuter
);

HMODULE g_self_module = nullptr;
SRWLOCK g_proxy_lock = SRWLOCK_INIT;
HMODULE g_real_dinput8 = nullptr;
DirectInput8CreateFn g_real_create = nullptr;

DirectInput8CreateFn ResolveRealDirectInput8Create() {
    AcquireSRWLockShared(&g_proxy_lock);
    DirectInput8CreateFn cached = g_real_create;
    ReleaseSRWLockShared(&g_proxy_lock);
    if (cached != nullptr) {
        return cached;
    }

    AcquireSRWLockExclusive(&g_proxy_lock);
    if (g_real_create == nullptr) {
        wchar_t sys_dir[MAX_PATH] = {};
        UINT len = GetSystemDirectoryW(sys_dir, MAX_PATH);
        if (len > 0 && len < MAX_PATH - 16) {
            const wchar_t suffix[] = L"\\dinput8.dll";
            for (size_t i = 0; i < (sizeof(suffix) / sizeof(suffix[0])); ++i) {
                sys_dir[len + i] = suffix[i];
            }
            g_real_dinput8 = LoadLibraryW(sys_dir);
            if (g_real_dinput8 != nullptr) {
                g_real_create = reinterpret_cast<DirectInput8CreateFn>(
                    GetProcAddress(g_real_dinput8, "DirectInput8Create")
                );
            }
        }
    }
    cached = g_real_create;
    ReleaseSRWLockExclusive(&g_proxy_lock);
    return cached;
}

}  // namespace

extern "C" HRESULT WINAPI DirectInput8Create(
    HINSTANCE hinst,
    DWORD dwVersion,
    const void* riidltf,
    void** ppvOut,
    void* punkOuter
) {
    DirectInput8CreateFn fn = ResolveRealDirectInput8Create();
    if (fn == nullptr) {
        return E_FAIL;
    }
    return fn(hinst, dwVersion, riidltf, ppvOut, punkOuter);
}

BOOL WINAPI DllMain(HINSTANCE hinstDLL, DWORD fdwReason, LPVOID lpReserved) {
    if (fdwReason == DLL_PROCESS_ATTACH) {
        g_self_module = hinstDLL;
        DisableThreadLibraryCalls(hinstDLL);
#if defined(DST_ENABLE_EGL_PACER)
        dst_native_pacer::Start(hinstDLL);
#endif
    } else if (fdwReason == DLL_PROCESS_DETACH) {
#if defined(DST_ENABLE_EGL_PACER)
        dst_native_pacer::Stop(lpReserved != nullptr);
#endif
        if (lpReserved == nullptr && g_real_dinput8 != nullptr) {
            FreeLibrary(g_real_dinput8);
            g_real_dinput8 = nullptr;
            g_real_create = nullptr;
        }
    }
    return TRUE;
}
