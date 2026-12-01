"""Queen's Domain lab helpers: launch a test copy windowed on the second monitor, inject a DLL, stop copies.

Only ever touches the copies under ../copies. Run with: py -3 -I runner/qdlab.py <command> ...
  launch <A|B> [extra game args...]   -> prints pid
  inject <pid> <dll path>
  stop                                 -> kills every game process started from ../copies
  list
"""
import ctypes
import ctypes.wintypes as wt
import os
import shutil
import stat
import subprocess
import sys
import time

LAB = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
COPIES = os.path.join(LAB, "copies")
EXE_REL = os.path.join("QueensDomain", "Binaries", "Win64", "QueensDomain-Win64-Shipping.exe")
# second monitor (DISPLAY1) origin and window size / slot per copy
MON_X, MON_Y = 1920, 0
WIN_W, WIN_H = 800, 450
# The owner's own setup, never in git: runner/local_settings.py may set MON = (x, y), WIN = (w, h), BEHIND = True
# (windows stay behind every other window) and MUTED = True (no game sound and no voice chat in the copies).
BEHIND = MUTED = False
try:
    import local_settings as _local
    MON_X, MON_Y = getattr(_local, "MON", (MON_X, MON_Y))
    WIN_W, WIN_H = getattr(_local, "WIN", (WIN_W, WIN_H))
    BEHIND = getattr(_local, "BEHIND", False)
    MUTED = getattr(_local, "MUTED", False)
except ImportError:
    pass
SLOTS = {"A": (0, 0), "B": (1, 0), "C": (0, 1), "D": (1, 1), "E": (2, 0), "F": (3, 0), "G": (2, 1), "H": (3, 1)}
# Parallel runs: QD_PAIR=n (0-3) runs the logical copies A and B of the scenarios on the physical copies of pair n
# (0: A/B, 1: C/D, 2: E/F, 3: G/H), with their own bridge and co-op ports; stop() then stops only that pair.
PAIR = int(os.environ.get("QD_PAIR", "0") or 0)
PARALLEL = "QD_PAIR" in os.environ   # pair 0 of a parallel run must not stop the other pairs either


def phys(name):
    """The physical copy behind a logical copy name of this runner's pair."""
    if PAIR and name in ("A", "B"):
        return "ABCDEFGH"[2 * PAIR + (name == "B")]
    return name

SETTINGS = """[/Script/Engine.GameUserSettings]
bUseVSync=False
ResolutionSizeX={w}
ResolutionSizeY={h}
LastUserConfirmedResolutionSizeX={w}
LastUserConfirmedResolutionSizeY={h}
WindowPosX={x}
WindowPosY={y}
FullscreenMode=2
LastConfirmedFullscreenMode=2
PreferredFullscreenMode=2
FrameRateLimit=30.000000

[ScalabilityGroups]
sg.ResolutionQuality=50.000000
sg.ViewDistanceQuality=0
sg.AntiAliasingQuality=0
sg.ShadowQuality=0
sg.PostProcessQuality=0
sg.TextureQuality=0
sg.EffectsQuality=0
sg.FoliageQuality=0
sg.ShadingQuality=0
"""

k32 = ctypes.WinDLL("kernel32", use_last_error=True)
u32 = ctypes.WinDLL("user32", use_last_error=True)
u32.GetForegroundWindow.restype = wt.HWND
u32.SetForegroundWindow.argtypes = [wt.HWND]
u32.GetWindowThreadProcessId.argtypes = [wt.HWND, ctypes.POINTER(wt.DWORD)]
u32.ClipCursor.argtypes = [ctypes.c_void_p]


def copy_dir(name):
    d = os.path.join(COPIES, phys(name))
    if not os.path.isfile(os.path.join(d, EXE_REL)):
        sys.exit(f"no test copy {name} at {d}")
    return d


def local_appdata(name):
    return os.path.join(COPIES, phys(name), "_localappdata")


def mod_saved(name, profile=1):
    d = os.path.join(local_appdata(name), "QueensDomain", "Saved", "KnightsDomain")
    return d if profile < 2 else os.path.join(d, f"DevProfile{profile}")


def window_pos(name):
    cx, cy = SLOTS[phys(name)]
    return MON_X + cx * (WIN_W + 20), MON_Y + 40 + cy * (WIN_H + 60)


def seed_settings(name):
    cfg = os.path.join(copy_dir(name), "QueensDomain", "Saved", "Config", "WindowsNoEditor")
    os.makedirs(cfg, exist_ok=True)
    x, y = window_pos(name)
    # read-only: the game rewrote it with its own defaults (fullscreen) mid-run and the copy took the owner's mouse
    gus = os.path.join(cfg, "GameUserSettings.ini")
    if os.path.exists(gus):
        os.chmod(gus, stat.S_IWRITE | stat.S_IREAD)
    with open(gus, "w", encoding="utf-8") as f:
        f.write(SETTINGS.format(w=WIN_W, h=WIN_H, x=x, y=y))
    os.chmod(gus, stat.S_IREAD)
    # A focused Unreal window captures the mouse (hides it and keeps it inside the window). The lab copies run while
    # their owner works on something else: never capture or lock it.
    with open(os.path.join(cfg, "Input.ini"), "w", encoding="utf-8") as f:
        f.write("[/Script/Engine.InputSettings]\nbCaptureMouseOnLaunch=False\n"
                "DefaultViewportMouseCaptureMode=NoCapture\nDefaultViewportMouseLockMode=DoNotLock\n")


def give_focus_back(prev, pid, wait=20):
    """A new game window takes the foreground; hand it back to the window that had it before the launch and free the
    cursor if the game confined it."""
    if not prev:
        return
    end = time.time() + wait
    while time.time() < end:
        fg = u32.GetForegroundWindow()
        p = wt.DWORD()
        u32.GetWindowThreadProcessId(fg, ctypes.byref(p))
        if p.value == pid:
            # SetForegroundWindow from a background process only works while attached to the foreground thread
            me = k32.GetCurrentThreadId()
            fg_thread = u32.GetWindowThreadProcessId(fg, None)
            u32.AttachThreadInput(me, fg_thread, True)
            u32.SetForegroundWindow(prev)
            u32.AttachThreadInput(me, fg_thread, False)
            u32.ClipCursor(None)
            return
        time.sleep(0.5)


def pid_windows(pid):
    out = []
    proto = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)

    def cb(hwnd, _):
        p = wt.DWORD()
        u32.GetWindowThreadProcessId(hwnd, ctypes.byref(p))
        if p.value == pid and u32.IsWindowVisible(hwnd):
            out.append(hwnd)
        return True

    u32.EnumWindows(proto(cb), 0)
    return out


def place_window(pid, name, wait=60):
    """Move the game window onto the second monitor without activating it."""
    x, y = window_pos(name)
    end = time.time() + wait
    while time.time() < end:
        for hwnd in pid_windows(pid):
            SWP_NOACTIVATE, SWP_NOZORDER = 0x10, 0x4
            if BEHIND:   # HWND_BOTTOM: behind every other window
                u32.SetWindowPos(hwnd, 1, x, y, WIN_W, WIN_H, SWP_NOACTIVATE)
            else:
                u32.SetWindowPos(hwnd, 0, x, y, WIN_W, WIN_H, SWP_NOACTIVATE | SWP_NOZORDER)
            return True
        time.sleep(0.5)
    return False


def keep_logs(name):
    """The mod starts a fresh log on every launch: keep the last one in results/logs (newest 40 per copy)."""
    import shutil
    import time as _t
    out = os.path.join(LAB, "results", "logs")
    for root, _, files in os.walk(local_appdata(name)):
        for f in files:
            if f == "KnightsDomain.log":
                os.makedirs(out, exist_ok=True)
                stamp = _t.strftime("%Y%m%d-%H%M%S", _t.localtime(os.path.getmtime(os.path.join(root, f))))
                shutil.copyfile(os.path.join(root, f), os.path.join(out, f"{stamp}_{phys(name)}.log"))
    if os.path.isdir(out):
        old = sorted(x for x in os.listdir(out) if x.endswith(f"_{phys(name)}.log"))
        for x in old[:-40]:
            os.remove(os.path.join(out, x))


def mute_voice(appdata):
    """MUTED: voice chat off in every dev profile of a copy (it opens the owner's real speakers and microphone; the
    game itself runs with -nosound)."""
    base = os.path.join(appdata, "QueensDomain", "Saved", "KnightsDomain")
    for d in [base] + [os.path.join(base, f"DevProfile{i}") for i in range(2, 5)]:
        os.makedirs(d, exist_ok=True)
        ini = os.path.join(d, "voice.ini")
        lines = open(ini, encoding="utf-8").read().splitlines() if os.path.isfile(ini) else []
        lines = [l for l in lines if not l.strip().lower().startswith("enabled")]
        if "[voice]" not in [l.strip().lower() for l in lines]:
            lines.insert(0, "[voice]")
        i = [l.strip().lower() for l in lines].index("[voice]")
        lines.insert(i + 1, "enabled=0")
        open(ini, "w", encoding="utf-8").write("\n".join(lines) + "\n")


def launch(name, extra=()):
    d = copy_dir(name)
    seed_settings(name)
    exe = os.path.join(d, EXE_REL)
    x, y = window_pos(name)
    args = [exe, "QueensDomain", "-NotInstalled", "-windowed", f"-ResX={WIN_W}", f"-ResY={WIN_H}",
            f"-WinX={x}", f"-WinY={y}", "-nosplash", *(["-nosound"] if MUTED else []), *extra]
    # The mod keeps its log/config/devcmd under %LOCALAPPDATA%\QueensDomain\Saved; give each copy its own so nothing
    # lands in the owner's real folder (the engine itself uses the copy's own Saved because of -NotInstalled).
    keep_logs(name)
    env = dict(os.environ)
    env["LOCALAPPDATA"] = local_appdata(name)
    os.makedirs(env["LOCALAPPDATA"], exist_ok=True)
    if MUTED:
        mute_voice(env["LOCALAPPDATA"])
    prev = u32.GetForegroundWindow()
    si = subprocess.STARTUPINFO()
    si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    si.wShowWindow = 4   # SW_SHOWNOACTIVATE: do not take the foreground on start
    guard = guard_dll(name)
    p = subprocess.Popen(args, cwd=os.path.dirname(exe), env=env, startupinfo=si,
                         creationflags=CREATE_SUSPENDED if guard else 0)
    if guard:   # loaded before the game's first line runs, so even its first window never takes the focus
        inject_early(p.pid, guard)
        ntdll.NtResumeProcess(wt.HANDLE(p._handle))
    place_window(p.pid, name)
    give_focus_back(prev, p.pid)
    return p.pid


CREATE_SUSPENDED = 0x4
GUARD_DLL = os.path.join(LAB, "bridge", "build", "Release", "labguard.dll")
ntdll = ctypes.WinDLL("ntdll")
ntdll.NtResumeProcess.argtypes = [wt.HANDLE]


def guard_dll(name):
    """labguard.dll (bridge/labguard.cpp) copied into the copy, or None: it keeps the copy from taking the owner's
    focus, mouse and cursor. QD_LAB_GUARD=0 launches without it; before setup has built the bridge there is none."""
    if os.environ.get("QD_LAB_GUARD") == "0":
        return None
    if not os.path.isfile(GUARD_DLL):
        print(f"no {GUARD_DLL}: {name} starts without the input guard (run setup.py bridge)")
        return None
    dll = os.path.join(copy_dir(name), "labguard.dll")   # a copy, so the build output never stays locked
    try:
        shutil.copyfile(GUARD_DLL, dll)
    except OSError:
        pass   # a copy of this copy is still running: the dll there is the same build or close enough
    return dll


class THREADENTRY32(ctypes.Structure):
    _fields_ = [("dwSize", wt.DWORD), ("cntUsage", wt.DWORD), ("th32ThreadID", wt.DWORD),
                ("th32OwnerProcessID", wt.DWORD), ("tpBasePri", ctypes.c_long), ("tpDeltaPri", ctypes.c_long),
                ("dwFlags", wt.DWORD)]


def inject_early(pid, dll):
    """Load `dll` into a process started suspended, on its own main thread: an APC queued there runs once the loader
    has set the process up (the game's own DLLs, the mod among them, start on the main thread as always) and before
    the game's entry point. A remote thread would do the process set-up itself, and the mod would take it for the game
    thread."""
    k32.OpenProcess.restype = wt.HANDLE
    k32.VirtualAllocEx.restype = ctypes.c_void_p
    k32.VirtualAllocEx.argtypes = [wt.HANDLE, ctypes.c_void_p, ctypes.c_size_t, wt.DWORD, wt.DWORD]
    k32.WriteProcessMemory.argtypes = [wt.HANDLE, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t, ctypes.c_void_p]
    k32.GetModuleHandleW.restype = ctypes.c_void_p
    k32.GetModuleHandleW.argtypes = [wt.LPCWSTR]
    k32.GetProcAddress.restype = ctypes.c_void_p
    k32.GetProcAddress.argtypes = [ctypes.c_void_p, ctypes.c_char_p]
    k32.CreateToolhelp32Snapshot.restype = wt.HANDLE
    k32.OpenThread.restype = wt.HANDLE
    k32.QueueUserAPC.argtypes = [ctypes.c_void_p, wt.HANDLE, ctypes.c_void_p]
    h = k32.OpenProcess(0x1F0FFF, False, pid)
    if not h:
        sys.exit(f"OpenProcess failed: {ctypes.get_last_error()}")
    buf = ctypes.create_unicode_buffer(os.path.abspath(dll))
    mem = k32.VirtualAllocEx(h, None, ctypes.sizeof(buf), 0x3000, 0x04)
    k32.WriteProcessMemory(h, mem, buf, ctypes.sizeof(buf), None)
    k32.CloseHandle(h)
    load = k32.GetProcAddress(k32.GetModuleHandleW("kernel32.dll"), b"LoadLibraryW")   # same address in every process
    snap = k32.CreateToolhelp32Snapshot(0x4, 0)   # TH32CS_SNAPTHREAD
    te = THREADENTRY32()
    te.dwSize = ctypes.sizeof(te)
    queued = False
    ok = k32.Thread32First(snap, ctypes.byref(te))
    while ok and not queued:
        if te.th32OwnerProcessID == pid:   # suspended at birth: its only thread is the main one
            th = k32.OpenThread(0x0010, False, te.th32ThreadID)   # THREAD_SET_CONTEXT
            if th:
                queued = bool(k32.QueueUserAPC(load, th, mem))
                k32.CloseHandle(th)
        ok = k32.Thread32Next(snap, ctypes.byref(te))
    k32.CloseHandle(snap)
    if not queued:
        print(f"could not queue {dll} into pid {pid}: it starts without it")


def inject(pid, dll):
    dll = os.path.abspath(dll)
    if not os.path.isfile(dll):
        sys.exit(f"no dll {dll}")
    k32.OpenProcess.restype = wt.HANDLE
    k32.VirtualAllocEx.restype = ctypes.c_void_p
    k32.VirtualAllocEx.argtypes = [wt.HANDLE, ctypes.c_void_p, ctypes.c_size_t, wt.DWORD, wt.DWORD]
    k32.WriteProcessMemory.argtypes = [wt.HANDLE, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t, ctypes.c_void_p]
    k32.GetModuleHandleW.restype = ctypes.c_void_p
    k32.GetModuleHandleW.argtypes = [wt.LPCWSTR]
    k32.GetProcAddress.restype = ctypes.c_void_p
    k32.GetProcAddress.argtypes = [ctypes.c_void_p, ctypes.c_char_p]
    k32.CreateRemoteThread.restype = wt.HANDLE
    k32.CreateRemoteThread.argtypes = [wt.HANDLE, ctypes.c_void_p, ctypes.c_size_t, ctypes.c_void_p, ctypes.c_void_p,
                                       wt.DWORD, ctypes.c_void_p]
    h = k32.OpenProcess(0x1F0FFF, False, pid)
    if not h:
        sys.exit(f"OpenProcess failed: {ctypes.get_last_error()}")
    buf = ctypes.create_unicode_buffer(dll)
    size = ctypes.sizeof(buf)
    mem = k32.VirtualAllocEx(h, None, size, 0x3000, 0x04)
    k32.WriteProcessMemory(h, mem, buf, size, None)
    load = k32.GetProcAddress(k32.GetModuleHandleW("kernel32.dll"), b"LoadLibraryW")
    th = k32.CreateRemoteThread(h, None, 0, load, mem, 0, None)
    if not th:
        sys.exit(f"CreateRemoteThread failed: {ctypes.get_last_error()}")
    k32.WaitForSingleObject(th, 15000)
    k32.CloseHandle(th)
    k32.CloseHandle(h)


def lab_pids():
    """PIDs of game processes whose exe lives under the lab copies folder (never the owner's install)."""
    ps = ("Get-CimInstance Win32_Process -Filter \"Name='QueensDomain-Win64-Shipping.exe'\" | "
          "ForEach-Object { \"$($_.ProcessId)|$($_.ExecutablePath)\" }")
    out = subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True, text=True).stdout
    res = []
    for line in out.splitlines():
        if "|" not in line:
            continue
        pid, path = line.split("|", 1)
        if os.path.normcase(path).startswith(os.path.normcase(COPIES)):
            res.append((int(pid), path))
    return res


def wait_gone(pids, timeout=30):
    """Wait until these processes have exited: a copy relaunched while the old one still holds its files (the mod's
    log, which it rotates at start) runs without a log."""
    end = time.time() + timeout
    while time.time() < end and any(p in pids for p, _ in lab_pids()):
        time.sleep(0.5)


def stop():
    if PARALLEL:   # a parallel runner stops only its own pair
        stop_copy("A")
        stop_copy("B")
        return
    pids = [pid for pid, _ in lab_pids()]
    for pid in pids:
        subprocess.run(["taskkill", "/F", "/PID", str(pid)], capture_output=True)
    wait_gone(pids)


def stop_copy(name):
    """Kill only the copy started from copies/<name>."""
    prefix = os.path.normcase(os.path.join(COPIES, phys(name)) + os.sep)
    pids = [pid for pid, path in lab_pids() if os.path.normcase(path).startswith(prefix)]
    for pid in pids:
        subprocess.run(["taskkill", "/F", "/PID", str(pid)], capture_output=True)
    wait_gone(pids)


if __name__ == "__main__":
    a = sys.argv[1:]
    if not a:
        sys.exit(__doc__)
    if a[0] == "launch":
        print(launch(a[1], a[2:]))
    elif a[0] == "inject":
        inject(int(a[1]), a[2])
    elif a[0] == "stop":
        stop()
    elif a[0] == "list":
        for pid, path in lab_pids():
            print(pid, path)
    else:
        sys.exit(__doc__)
