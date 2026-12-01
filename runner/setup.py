"""Set up the lab on a new PC. Run with: py -3 -I runner/setup.py <step> [...]

  copies [<game dir>]   make test copies A and B of your Steam install (B hard-links the big files, ~150 MB extra)
  dumper                clone Dumper-7 at the pinned commit into tools/Dumper-7, patch the build, build it
  sdk                   boot copy A, inject Dumper-7, move the dump to sdk/CppSDK, stop A
  kd                    clone Knights' Domain next to this repo (our fork's world-sync branch, which adds world,
                        attack and loot sync; QD_KD_UPSTREAM=1 for the author's source branch instead), build its dev
                        flavour and install it into both copies
  bridge                build bridge/qdbridge.dll
  decompile             build repak + kismet-analyzer into tools/ue, unpack copy A's pak there, decompile every
                        Blueprint to text (tools/ue/bp) and write the co-op index (tools/ue/bp_index.md). Needs Rust
                        (cargo) and the .NET 9 SDK; about 3 GB of disk. Local only: never commit what it extracts.
  all [<game dir>]      every step above except decompile, in order

Default game dir: C:\\Program Files (x86)\\Steam\\steamapps\\common\\QueensDomain
Needs: Visual Studio 2022 with C++, CMake 3.25+, git, Python 3.10+, the game on Steam (Steam running).
"""
import hashlib
import os
import shutil
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
LAB = os.path.dirname(HERE)
sys.path.insert(0, HERE)
import qdlab  # noqa: E402

DEFAULT_GAME = r"C:\Program Files (x86)\Steam\steamapps\common\QueensDomain"
DUMPER_URL = "https://github.com/Encryqed/Dumper-7.git"
DUMPER_COMMIT = "2c1eae303f3d775f6f59aee6e95990d9ce2e1966"
KD_URL = "https://github.com/cranebeaker/KnightsDomain.git"
KD_BRANCH = "world-sync"
KD_UPSTREAM_URL, KD_UPSTREAM_BRANCH = "https://github.com/Lotisphere/KnightsDomain.git", "source"
KA_COMMIT = "e8982e99d628c92a43f2109c0f604c0d4061c6dd"
KD_DIR = os.path.join(os.path.dirname(LAB), "knights-domain")
SDK_DIR = os.path.join(LAB, "sdk")


def env_no_ndk():
    e = dict(os.environ)
    e.pop("CMAKE_TOOLCHAIN_FILE", None)   # an Android NDK toolchain here breaks every Windows configure
    # kismet-analyzer targets net9.0; a PC with the .NET 9 SDK but only a newer runtime (10) still runs it
    e.setdefault("DOTNET_ROLL_FORWARD", "LatestMajor")
    # cargo installed by rustup is often not on PATH yet in the same session
    cargo_bin = os.path.join(os.path.expanduser("~"), ".cargo", "bin")
    if os.path.isdir(cargo_bin) and cargo_bin not in e.get("PATH", ""):
        e["PATH"] = e.get("PATH", "") + os.pathsep + cargo_bin
    return e


def run(args, cwd=None):
    print(">", " ".join(args), flush=True)
    subprocess.run(args, cwd=cwd, check=True, env=env_no_ndk())


def cmake_build(src, build, *defs):
    run(["cmake", "-S", src, "-B", build, "-G", "Visual Studio 17 2022", "-A", "x64", *defs])
    run(["cmake", "--build", build, "--config", "Release"])


def step_copies(game=DEFAULT_GAME):
    if not os.path.isfile(os.path.join(game, qdlab.EXE_REL)):
        sys.exit(f"no Queen's Domain install at {game}")
    a = os.path.join(qdlab.COPIES, "A")
    if not os.path.isdir(a):
        print("copying the game to", a, flush=True)
        shutil.copytree(game, a)
    others = [os.path.join(qdlab.COPIES, n) for n in "BCDEF"]   # C-F: the extra pairs of runner/parallel.py
    for b in others:
        if os.path.isdir(b):
            continue
        for root, _, files in os.walk(a):
            rel = os.path.relpath(root, a)
            if rel.startswith("_localappdata") or rel.startswith(os.path.join("QueensDomain", "Saved")):
                continue
            os.makedirs(os.path.join(b, rel), exist_ok=True)
            for f in files:
                src, dst = os.path.join(root, f), os.path.join(b, rel, f)
                if f.endswith((".pak", ".mp4")):
                    os.link(src, dst)
                else:
                    shutil.copyfile(src, dst)
    for c in [a] + others:
        with open(os.path.join(c, "QueensDomain", "Binaries", "Win64", "steam_appid.txt"), "w") as f:
            f.write("1799840\n")
    print("copies ready")


def step_dumper():
    d = os.path.join(LAB, "tools", "Dumper-7")
    if not os.path.isdir(d):
        run(["git", "clone", DUMPER_URL, d])
    run(["git", "checkout", "-q", DUMPER_COMMIT], cwd=d)

    def patch(rel, old, new):
        p = os.path.join(d, rel)
        s = open(p, encoding="utf-8").read()
        if old in s:
            open(p, "w", encoding="utf-8").write(s.replace(old, new))

    # this commit needs C++23 features (explicit object parameters) with MSVC
    patch("CMakeLists.txt", "cxx_std_20", "cxx_std_23")
    patch(os.path.join("cmake", "CompilerFlags.cmake"), "set(CMAKE_CXX_STANDARD 20)", "set(CMAKE_CXX_STANDARD 23)")
    patch(os.path.join("cmake", "CompilerFlags.cmake"), "/MP /std:c++20", "/MP /std:c++latest")
    patch(os.path.join("Dumper", "Settings.h"), '"C:/Dumper-7"', '"' + SDK_DIR.replace("\\", "/") + '"')
    cmake_build(d, os.path.join(d, "build"))


def step_sdk():
    dll = os.path.join(LAB, "tools", "Dumper-7", "build", "bin", "Release", "Dumper-7.dll")
    if not os.path.isfile(dll):
        sys.exit("build Dumper-7 first: runner/setup.py dumper")
    qdlab.stop()
    pid = qdlab.launch("A")
    time.sleep(25)
    qdlab.inject(pid, dll)
    end = time.time() + 300
    found = None
    while time.time() < end and not found:
        time.sleep(10)
        for root, dirs, _ in os.walk(SDK_DIR):
            if "CppSDK" in dirs and os.path.isfile(os.path.join(root, "CppSDK", "SDK", "Basic.cpp")):
                found = os.path.join(root, "CppSDK")
                break
    time.sleep(15)
    qdlab.stop()
    if not found:
        sys.exit("no SDK dump appeared in sdk/")
    target = os.path.join(SDK_DIR, "CppSDK")
    if os.path.abspath(found) != os.path.abspath(target):
        if os.path.isdir(target):
            shutil.rmtree(target)
        shutil.move(found, target)
    print("SDK at", target)


def patch_sdk_offsets():
    """Knights' Domain 1.0.6 looks the engine addresses up at run time and writes them into the SDK's Offsets table,
    so the table must be variables (see "Building" in its source README). Harmless for older sources and the bridge."""
    basic = os.path.join(SDK_DIR, "CppSDK", "SDK", "Basic.hpp")
    s = open(basic, encoding="utf-8").read()
    for name in ("GObjects", "AppendString", "GNames", "GWorld", "ProcessEvent ", "FindFunctionChecked"):
        s = s.replace("constexpr int32 " + name, "inline int32 " + name)
    open(basic, "w", encoding="utf-8").write(s)
    eng = os.path.join(SDK_DIR, "CppSDK", "SDK", "Engine_functions.cpp")
    s = open(eng, encoding="utf-8").read()
    s = s.replace("if constexpr (Offsets::GWorld != 0)", "if (Offsets::GWorld != 0)")
    open(eng, "w", encoding="utf-8").write(s)


def step_kd():
    upstream = os.environ.get("QD_KD_UPSTREAM") == "1"
    url, branch = (KD_UPSTREAM_URL, KD_UPSTREAM_BRANCH) if upstream else (KD_URL, KD_BRANCH)
    if not os.path.isdir(KD_DIR):
        run(["git", "clone", "-b", branch, url, KD_DIR])
    else:
        cur = subprocess.run(["git", "rev-parse", "--abbrev-ref", "HEAD"], cwd=KD_DIR, capture_output=True,
                             text=True).stdout.strip()
        if cur == branch:
            run(["git", "pull", "--ff-only"], cwd=KD_DIR)
        else:   # a working branch (a fix in progress): build it as it is
            print(f"building the checked-out branch {cur} as it is (not {branch}, so no pull)", flush=True)
    patch_sdk_offsets()
    qdlab.stop()
    sdk = os.path.join(SDK_DIR, "CppSDK").replace("\\", "/")
    build = os.path.join(KD_DIR, "build-dev")
    cmake_build(os.path.join(KD_DIR, "src"), build, "-DQD_DEV_BUILD=ON", f"-DQD_SDK={sdk}")
    out = os.path.join(build, "Release")
    run([os.path.join(out, "qdnet_tests.exe")])
    for c in [n for n in "ABCDEF" if os.path.isdir(os.path.join(qdlab.COPIES, n))]:   # every pair parallel.py may use
        w = os.path.join(qdlab.COPIES, c, "QueensDomain", "Binaries", "Win64")
        os.makedirs(os.path.join(w, "KnightsDomain"), exist_ok=True)
        shutil.copyfile(os.path.join(out, "xinput1_3.dll"), os.path.join(w, "xinput1_3.dll"))
        shutil.copyfile(os.path.join(out, "KnightsDomain.dll"), os.path.join(w, "KnightsDomain", "KnightsDomain.dll"))
    print("Knights' Domain dev build installed into A and B")


UE_DIR = os.path.join(LAB, "tools", "ue")
REPAK_GIT = "https://github.com/trumank/repak"
KA_GIT = "https://github.com/trumank/kismet-analyzer"


def step_decompile():
    os.makedirs(UE_DIR, exist_ok=True)
    cargo = shutil.which("cargo") or os.path.join(os.path.expanduser("~"), ".cargo", "bin", "cargo.exe")
    repak = os.path.join(UE_DIR, "bin", "repak.exe")
    if not os.path.isfile(repak):
        run([cargo, "install", "--root", UE_DIR, "--git", REPAK_GIT, "repak_cli", "--locked"])
    ka_src, ka_bin = os.path.join(UE_DIR, "ka"), os.path.join(UE_DIR, "ka-bin")
    patch = os.path.join(LAB, "tools", "patches", "kismet-analyzer-gen-txt-tree.patch")
    with open(patch, "rb") as f:
        patch_id = hashlib.sha1(f.read()).hexdigest()
    stamp = os.path.join(ka_src, ".qd-patch")
    if not os.path.isdir(ka_src):
        run(["git", "clone", "--recursive", KA_GIT, ka_src])
        run(["git", "checkout", "-q", KA_COMMIT], cwd=ka_src)
    applied = open(stamp).read().strip() if os.path.isfile(stamp) else None
    if applied != patch_id:
        # adds gen-txt-tree (text only, no graphviz, keeps going past assets it cannot read) and makes the text cover
        # every ubergraph entry; a newer patch replaces an older one and the tool is rebuilt
        run(["git", "checkout", "-q", "--", "."], cwd=ka_src)
        run(["git", "apply", patch], cwd=ka_src)
        with open(stamp, "w") as f:
            f.write(patch_id)
        shutil.rmtree(ka_bin, ignore_errors=True)
    if not os.path.isfile(os.path.join(ka_bin, "kismet-analyzer.exe")):
        run(["dotnet", "build", "-c", "Release", "-o", ka_bin], cwd=ka_src)
    unpacked = os.path.join(UE_DIR, "unpacked")
    if not os.path.isdir(os.path.join(unpacked, "QueensDomain")):
        pak = os.path.join(qdlab.COPIES, "A", "QueensDomain", "Content", "Paks", "QueensDomain-WindowsNoEditor.pak")
        run([repak, "unpack", "-q", "-o", unpacked, pak])
    bp = os.path.join(UE_DIR, "bp")
    os.makedirs(bp, exist_ok=True)
    run([os.path.join(ka_bin, "kismet-analyzer.exe"), "gen-txt-tree", os.path.join(unpacked, "QueensDomain", "Content"),
         bp])
    run([sys.executable, "-I", os.path.join(LAB, "tools", "bpindex.py"), bp, os.path.join(UE_DIR, "bp_index.md")])


def step_bridge():
    cmake_build(os.path.join(LAB, "bridge"), os.path.join(LAB, "bridge", "build"))


if __name__ == "__main__":
    a = sys.argv[1:]
    if not a:
        sys.exit(__doc__)
    game = a[1] if len(a) > 1 else DEFAULT_GAME
    steps = {"copies": lambda: step_copies(game), "dumper": step_dumper, "sdk": step_sdk, "kd": step_kd,
             "bridge": step_bridge, "decompile": step_decompile}
    if a[0] == "all":
        for s in ("copies", "dumper", "sdk", "kd", "bridge"):
            steps[s]()
    elif a[0] in steps:
        steps[a[0]]()
    else:
        sys.exit(__doc__)
