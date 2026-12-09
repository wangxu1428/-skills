#pragma once
#define WIN32_LEAN_AND_MEAN
#include <windows.h>

namespace dst_native_pacer {

void Start(HMODULE self_module);
void Stop(bool process_terminating);

}  // namespace dst_native_pacer
