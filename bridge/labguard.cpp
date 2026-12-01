// labguard.dll: keeps a lab copy from taking over the owner's PC.
//
// qdlab.launch starts each copy suspended and loads this before the game runs a line of its own, so even the first
// window the game opens never takes the foreground. The copies run behind the owner's windows while they keep working
// on the same PC; a game window that steals the focus sends their typing into the game, and a confined or re-centred
// cursor takes their mouse. Blocked in this process only:
//   SetForegroundWindow, BringWindowToTop, SetActiveWindow, SwitchToThisWindow: no taking the focus
//   ShowWindow, SetWindowPos: shown and moved without activating
//   ClipCursor, SetCursorPos: the cursor is never confined or moved
// A copy still gets the focus the normal way, when someone clicks it (that is the window manager, not these calls).
// Set QD_LAB_GUARD=0 to launch without it. Blocked calls are counted in labguard.log next to the dll.
#include <Windows.h>

#include <MinHook.h>

#include <atomic>
#include <cstdio>

namespace {

HMODULE g_self = nullptr;
std::atomic<long> g_blocked[8];
const char* const kNames[8] = {"SetForegroundWindow", "BringWindowToTop", "SetActiveWindow", "SwitchToThisWindow",
                               "ShowWindow (activating)", "SetWindowPos (activating)", "ClipCursor", "SetCursorPos"};

void Note(int i) {
    const long n = ++g_blocked[i];
    if (n > 3 && (n & (n - 1)) != 0) return;   // the first three, then at 4, 8, 16 ...
    wchar_t path[MAX_PATH];
    const DWORD len = GetModuleFileNameW(g_self, path, MAX_PATH);
    if (!len || len >= MAX_PATH - 16) return;
    wchar_t* slash = wcsrchr(path, L'\\');
    if (!slash) return;
    wcscpy_s(slash + 1, MAX_PATH - (slash + 1 - path), L"labguard.log");
    FILE* f = nullptr;
    if (_wfopen_s(&f, path, L"a") != 0 || !f) return;
    SYSTEMTIME t;
    GetLocalTime(&t);
    fprintf(f, "%02d:%02d:%02d.%03d blocked %s (%ld so far)\n", t.wHour, t.wMinute, t.wSecond, t.wMilliseconds, kNames[i], n);
    fclose(f);
}

using ShowWindowFn = BOOL(WINAPI*)(HWND, int);
using SetWindowPosFn = BOOL(WINAPI*)(HWND, HWND, int, int, int, int, UINT);
ShowWindowFn g_showWindow = nullptr;
SetWindowPosFn g_setWindowPos = nullptr;

BOOL WINAPI NoSetForegroundWindow(HWND) { Note(0); return TRUE; }
BOOL WINAPI NoBringWindowToTop(HWND) { Note(1); return TRUE; }
HWND WINAPI NoSetActiveWindow(HWND) { Note(2); return GetActiveWindow(); }
void WINAPI NoSwitchToThisWindow(HWND, BOOL) { Note(3); }
BOOL WINAPI NoClipCursor(const RECT* r) { if (r) Note(6); return TRUE; }
BOOL WINAPI NoSetCursorPos(int, int) { Note(7); return TRUE; }

BOOL WINAPI QuietShowWindow(HWND h, int cmd) {
    int quiet = cmd;
    switch (cmd) {
        case SW_SHOWNORMAL: case SW_RESTORE: quiet = SW_SHOWNOACTIVATE; break;
        case SW_SHOW: quiet = SW_SHOWNA; break;
        case SW_SHOWMINIMIZED: quiet = SW_SHOWMINNOACTIVE; break;
        default: break;
    }
    if (quiet != cmd) Note(4);
    return g_showWindow(h, quiet);
}

BOOL WINAPI QuietSetWindowPos(HWND h, HWND after, int x, int y, int w, int hh, UINT flags) {
    if (!(flags & SWP_NOACTIVATE)) Note(5);
    return g_setWindowPos(h, after, x, y, w, hh, flags | SWP_NOACTIVATE);
}

void Hook(const char* name, void* detour, void** original = nullptr) {
    HMODULE user32 = GetModuleHandleW(L"user32.dll");
    void* target = user32 ? reinterpret_cast<void*>(GetProcAddress(user32, name)) : nullptr;
    if (target && MH_CreateHook(target, detour, original) == MH_OK) MH_EnableHook(target);
}

}  // namespace

BOOL APIENTRY DllMain(HMODULE mod, DWORD reason, LPVOID) {
    if (reason != DLL_PROCESS_ATTACH) return TRUE;
    g_self = mod;
    DisableThreadLibraryCalls(mod);
    if (MH_Initialize() != MH_OK) return TRUE;   // user32 is loaded already: this dll imports it
    Hook("SetForegroundWindow", reinterpret_cast<void*>(&NoSetForegroundWindow));
    Hook("BringWindowToTop", reinterpret_cast<void*>(&NoBringWindowToTop));
    Hook("SetActiveWindow", reinterpret_cast<void*>(&NoSetActiveWindow));
    Hook("SwitchToThisWindow", reinterpret_cast<void*>(&NoSwitchToThisWindow));
    Hook("ClipCursor", reinterpret_cast<void*>(&NoClipCursor));
    Hook("SetCursorPos", reinterpret_cast<void*>(&NoSetCursorPos));
    Hook("ShowWindow", reinterpret_cast<void*>(&QuietShowWindow), reinterpret_cast<void**>(&g_showWindow));
    Hook("SetWindowPos", reinterpret_cast<void*>(&QuietSetWindowPos), reinterpret_cast<void**>(&g_setWindowPos));
    return TRUE;
}
