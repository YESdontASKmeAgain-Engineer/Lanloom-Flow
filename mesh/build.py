"""Build the two embedded tsnet components from source.

Requirements: Go 1.27.4+ (matching mesh/go.mod) and Android NDK r26+ with an
aarch64 clang wrapper. On Windows the default NDK location is also searched.
Run from anywhere with ``python mesh/build.py``.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
PROJECT = ROOT.parent
OUT = PROJECT / ".build" / "mesh"


def fail(message: str) -> None:
    print(f"ERROR: {message}", file=sys.stderr)
    raise SystemExit(1)


def find_go() -> str:
    go = os.environ.get("GO_EXE") or shutil.which("go")
    if not go:
        fail("Go not found. Install Go 1.27.4+ or set GO_EXE.")
    return go


def _version_key(path: Path):
    return tuple(int(part) for part in re.findall(r"\d+", path.name)) or (-1,)


def find_ndk() -> Path:
    candidates = []
    for key in ("ANDROID_NDK_HOME", "ANDROID_NDK_ROOT", "ANDROID_NDK"):
        value = os.environ.get(key)
        if value:
            candidates.append(Path(value))
    candidates.append(PROJECT / ".build" / "android-ndk-r30")
    for key in ("ANDROID_SDK_ROOT", "ANDROID_HOME"):
        value = os.environ.get(key)
        if value:
            ndks = Path(value) / "ndk"
            if ndks.is_dir():
                candidates.extend(sorted(ndks.iterdir(), key=_version_key, reverse=True))
    for candidate in candidates:
        if (candidate / "toolchains").is_dir():
            return candidate
    fail("Android NDK not found. Set ANDROID_NDK_HOME to an installed NDK (r30 tested).")


def find_clang(ndk: Path) -> Path:
    suffix = ".cmd" if os.name == "nt" else ""
    matches = sorted((ndk / "toolchains" / "llvm" / "prebuilt").glob(
        f"*/bin/aarch64-linux-android26-clang{suffix}"))
    if not matches:
        fail(f"aarch64-linux-android26-clang{suffix} not found under {ndk}. Install NDK r26 or newer.")
    return matches[0]


def main() -> int:
    go = find_go()
    ndk = find_ndk()
    clang = find_clang(ndk)
    OUT.mkdir(parents=True, exist_ok=True)
    caches = dict(os.environ, GOPATH=str(OUT / "gopath"),
                  GOMODCACHE=os.environ.get("GOMODCACHE") or str(OUT / "gomodcache"),
                  GOCACHE=os.environ.get("GOCACHE") or str(OUT / "gocache"),
                  CGO_ENABLED="0", GOTOOLCHAIN="local")
    caches.pop("GOOS", None)
    caches.pop("GOARCH", None)
    base = caches
    android = dict(base, GOOS="android", GOARCH="arm64", CGO_ENABLED="1", CC=str(clang))

    def run(env, *cmd, capture=False):
        result = subprocess.run([go, *cmd], cwd=ROOT, env=env, text=True, encoding="utf-8",
                                errors="replace", check=True,
                                stdout=subprocess.PIPE if capture else None, stderr=None)
        return result.stdout if capture else ""

    print(f"Go: {go} | NDK: {ndk}")
    if "--notices-only" not in sys.argv:
        if "--android-only" not in sys.argv:
            print("Building Windows mesh sidecar...")
            run(base, "build", "-trimpath", "-ldflags", "-s -w", "-o", str(OUT / "lanloom-node.exe"), ".")
        print("Building Android arm64 native library...")
        run(android, "build", "-trimpath", "-tags", "ts_omit_cachenetmap,ts_omit_logtail,ts_omit_portlist",
            "-buildmode=c-shared", "-ldflags", "-s -w -linkmode=external -extldflags=-Wl,-z,max-page-size=16384",
            "-o", str(OUT / "liblanloom.so"), ".")

    modules = set()
    for env in (base, android):
        listing = run(env, "list", "-deps", "-f",
                      "{{with .Module}}{{.Path}}|{{.Version}}|{{.Dir}}{{end}}", ".", capture=True)
        for line in listing.splitlines():
            if "|" in line and not line.startswith("lanloom.local/"):
                modules.add(tuple(line.split("|", 2)))
    if not modules:
        fail("No Go module metadata was returned; cannot produce third-party notices.")
    goroot = Path(run(base, "env", "GOROOT", capture=True).strip())
    licenses = ["Go runtime\n" + (goroot / "LICENSE").read_text("utf-8")]
    for name, version, directory in sorted(modules):
        folder = Path(directory)
        docs = [p for p in folder.iterdir() if p.is_file()
                and p.name.lower().startswith(("license", "copying", "notice", "copyright"))
                and p.stat().st_size < 500000]
        if not docs:
            print("Missing notice:", name)
            continue
        licenses.append(name + " " + version + "\n" + "\n".join(
            p.read_text("utf-8", errors="replace") for p in sorted(docs)))
    (OUT / "NOTICE.txt").write_text("\n\n".join(licenses), encoding="utf-8", newline="\n")
    print("Network modules:", len(modules))
    print("Outputs:", OUT / "lanloom-node.exe", OUT / "liblanloom.so", OUT / "NOTICE.txt")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
