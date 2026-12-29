#!/usr/bin/env python3
"""Build the Lanloom Flow Android controller APK without Gradle.

Uses a JDK 17 and Android SDK (aapt2 -> javac -> d8 -> zipalign -> apksigner).
The built-in networking library must first be produced by ``python mesh/build.py``.

Environment:
  LANLOOM_TOOLCHAIN   optional directory containing jdk/ and sdk/
  LANLOOM_KEYSTORE_PASSWORD  password for the local Android signing key (required)
  LANLOOM_DELIVERY    output folder (default: deliver)
"""
from __future__ import annotations

import hashlib
import locale
import os
import re
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path
from types import SimpleNamespace

ANDROID_DIR = Path(__file__).resolve().parent
PROJECT_DIR = ANDROID_DIR.parent
APP_MAIN = ANDROID_DIR / "app" / "src" / "main"
KEYSTORE = ANDROID_DIR / "keystore" / "lanloom-release.jks"
KEY_ALIAS = "lanloom"
PASSWORD_ENV = "LANLOOM_KEYSTORE_PASSWORD"
TRUST_FILE = ANDROID_DIR / "update-trust.json"
VERSION_CODE = "42"
VERSION_NAME = "1.0.41"
APK_NAME = "Lanloom Flow Android.apk"


def fail(message: str) -> None:
    print(f"ERROR: {message}", file=sys.stderr)
    raise SystemExit(1)


def _decode(data: bytes) -> str:
    for encoding in ("utf-8", locale.getpreferredencoding(False), "mbcs", "latin-1"):
        try:
            return data.decode(encoding)
        except (UnicodeDecodeError, LookupError):
            continue
    return data.decode("utf-8", "replace")


def run(cmd: list[str], *, quiet: bool = False, check: bool = True):
    display = " ".join(str(part) for part in cmd)
    if len(display) > 300:
        display = display[:297] + "..."
    print(f"> {display}")
    result = subprocess.run([str(part) for part in cmd], cwd=str(ANDROID_DIR), capture_output=True)
    stdout = _decode(result.stdout or b"")
    stderr = _decode(result.stderr or b"")
    if stdout.strip() and not quiet:
        print(stdout.strip())
    if result.returncode != 0:
        if stderr.strip():
            print(stderr.strip(), file=sys.stderr)
        if check:
            fail(f"command failed with exit code {result.returncode}: {cmd[0]}")
    return SimpleNamespace(returncode=result.returncode, stdout=stdout, stderr=stderr)


def _version_key(path: Path):
    return tuple(int(part) for part in re.findall(r"\d+", path.name)) or (-1,)


def find_toolchain() -> tuple[Path, Path, Path]:
    """Return (jdk_home, build_tools_dir, android_jar)."""
    toolchain = Path(os.environ.get("LANLOOM_TOOLCHAIN", PROJECT_DIR / ".build" / "android-toolchain"))
    jdk = None
    for candidate in sorted((toolchain / "jdk").glob("jdk-*")):
        if (candidate / "bin" / "javac.exe").exists():
            jdk = candidate
    if jdk is None and os.environ.get("ANDROID_JAVA_HOME"):
        candidate = Path(os.environ["ANDROID_JAVA_HOME"])
        if (candidate / "bin" / "javac.exe").exists():
            jdk = candidate
    sdk = Path(os.environ.get("ANDROID_SDK_ROOT", toolchain / "sdk"))
    if not (sdk / "build-tools").is_dir():
        fail(f"Android build-tools not found under {sdk}. See README.md for toolchain setup.")
    preferred_tools = sdk / "build-tools" / "35.0.0"
    build_tools = preferred_tools if preferred_tools.is_dir() else max((sdk / "build-tools").iterdir(), key=_version_key)
    preferred_platform = sdk / "platforms" / "android-35" / "android.jar"
    if preferred_platform.is_file():
        android_jar = preferred_platform
    else:
        platforms = sorted((sdk / "platforms").glob("android-*"), key=_version_key)
        if not platforms or not (platforms[-1] / "android.jar").is_file():
            fail("Install Android SDK Platform 35.")
        android_jar = platforms[-1] / "android.jar"
    if jdk is None or not (jdk / "bin" / "javac.exe").exists():
        fail("JDK 17 not found. Set LANLOOM_TOOLCHAIN or ANDROID_JAVA_HOME.")
    for name in ("aapt2.exe", "zipalign.exe"):
        if not (build_tools / name).exists():
            fail(f"Missing {name} in {build_tools}")
    for jar in ("d8.jar", "apksigner.jar"):
        if not (build_tools / "lib" / jar).exists():
            fail(f"Missing {jar} in {build_tools / 'lib'}")
    return jdk, build_tools, android_jar


def ensure_update_trust(java: Path, apksigner_jar: Path, signed: Path) -> None:
    """Create this workspace's update trust anchor once from the real signing keys."""
    if TRUST_FILE.exists():
        return
    if str(PROJECT_DIR) not in sys.path:
        sys.path.insert(0, str(PROJECT_DIR))
    from android.publish_ui import PRIVATE
    if not PRIVATE.is_file():
        fail("UI signing identity missing. Run `python -m android.publish_ui --init` first.")
    import base64
    import json
    from cryptography.hazmat.primitives import serialization
    verify = subprocess.check_output(
        [str(java), "-jar", str(apksigner_jar), "verify", "--verbose", "--print-certs", str(signed)], timeout=45
    ).decode("utf-8", "replace")
    certs = re.findall(r"Signer #\d+ certificate SHA-256 digest: ([0-9a-fA-F]{64})", verify)
    if len(certs) != 1:
        fail("Could not determine the APK signing certificate for update verification.")
    key = serialization.load_pem_private_key(PRIVATE.read_bytes(), password=None)
    public = base64.b64encode(key.public_key().public_bytes(
        serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)).decode("ascii")
    payload = json.dumps({"certificate": certs[0].lower(), "key": public}, sort_keys=True, indent=2) + "\n"
    tmp = TRUST_FILE.with_suffix(".json.tmp")
    tmp.write_text(payload, encoding="ascii")
    os.replace(tmp, TRUST_FILE)
    print("Created local update trust anchor:", TRUST_FILE)


def main() -> int:
    if len(os.environ.get(PASSWORD_ENV, "")) < 6:
        fail(f"Set {PASSWORD_ENV} in the build environment (at least 6 characters).")
    jdk, build_tools, android_jar = find_toolchain()
    java = jdk / "bin" / "java.exe"
    javac = jdk / "bin" / "javac.exe"
    keytool = jdk / "bin" / "keytool.exe"
    aapt2 = build_tools / "aapt2.exe"
    zipalign = build_tools / "zipalign.exe"
    d8_jar = build_tools / "lib" / "d8.jar"
    apksigner_jar = build_tools / "lib" / "apksigner.jar"
    mesh = PROJECT_DIR / ".build" / "mesh"
    mobile_lib = mesh / "liblanloom.so"
    mesh_notice = mesh / "NOTICE.txt"
    for required in (mobile_lib, mesh_notice):
        if not required.is_file():
            fail(f"Missing {required}. Build the networking library with `python mesh/build.py` first.")

    # Isolate each run. Existing workspaces (including prior signed APKs) stay intact.
    import tempfile
    WORK_DIR = Path(tempfile.mkdtemp(prefix=f".apk-{VERSION_NAME}-", dir=ANDROID_DIR))
    (WORK_DIR / "gen").mkdir()
    (WORK_DIR / "classes").mkdir()
    (WORK_DIR / "dex").mkdir()
    (WORK_DIR / "res").mkdir()
    temp_apk = WORK_DIR / "unsigned.apk"
    unaligned = WORK_DIR / "unaligned.apk"
    aligned = WORK_DIR / "aligned.apk"
    signed = WORK_DIR / "signed.apk"

    manifest = APP_MAIN / "AndroidManifest.xml"

    # 1. resources
    run([aapt2, "compile", "--dir", APP_MAIN / "res", "-o", WORK_DIR / "res" / "compiled.zip"], quiet=True)
    run([aapt2, "link", "-o", temp_apk, "-I", android_jar, "--manifest", manifest,
         "--java", WORK_DIR / "gen", "--min-sdk-version", "26", "--target-sdk-version", "35",
         "--version-code", VERSION_CODE, "--version-name", VERSION_NAME,
         "--no-version-vectors", WORK_DIR / "res" / "compiled.zip"], quiet=True)

    # 2. compile Java (R.java is generated by aapt2 link above)
    java_files = sorted((APP_MAIN / "java").rglob("*.java")) + sorted((WORK_DIR / "gen").rglob("*.java"))
    if not java_files:
        fail("No Java sources found")

    # NOTE: no -bootclasspath android.jar here; javac needs the JDK's LambdaMetafactory
    # to compile lambdas at -source 8. D8 desugars them and checks the Android API level.
    run([javac, "-encoding", "UTF-8", "-source", "8", "-target", "8", "-Xlint:-options",
         "-classpath", android_jar, "-d", WORK_DIR / "classes", *java_files], quiet=True)

    # 3. dex
    classes_jar = WORK_DIR / "classes.jar"
    with zipfile.ZipFile(classes_jar, "w", zipfile.ZIP_DEFLATED) as jar:
        for class_file in sorted((WORK_DIR / "classes").rglob("*.class")):
            jar.write(class_file, class_file.relative_to(WORK_DIR / "classes").as_posix())
    run([java, "-cp", d8_jar, "com.android.tools.r8.D8", "--lib", android_jar, "--min-api", "26",
         "--output", WORK_DIR / "dex", classes_jar], quiet=True)
    dex_file = WORK_DIR / "dex" / "classes.dex"
    if not dex_file.exists():
        fail("d8 did not produce classes.dex")

    # 4. add classes.dex and the built-in networking native library
    shutil.copyfile(temp_apk, unaligned)
    with zipfile.ZipFile(unaligned, "a", zipfile.ZIP_DEFLATED) as apk:
        apk.write(dex_file, "classes.dex")
        apk.write(mobile_lib, "lib/arm64-v8a/liblanloom.so", compress_type=zipfile.ZIP_STORED)
        apk.write(mesh_notice, "assets/mesh-NOTICE.txt")

    # 5. align, including 16 KB page support for newer Android devices
    run([zipalign, "-f", "-P", "16", "4", unaligned, aligned], quiet=True)

    # 6. Keep one signing identity. Replacing it would break in-place updates.
    KEYSTORE.parent.mkdir(parents=True, exist_ok=True)
    if not KEYSTORE.exists():
        if TRUST_FILE.exists():
            fail("Existing update identity has no matching Android keystore; refusing to generate a replacement.")
        run([keytool, "-genkeypair", "-keystore", KEYSTORE, "-alias", KEY_ALIAS,
             "-keyalg", "RSA", "-keysize", "2048", "-validity", "10000",
             "-storepass:env", PASSWORD_ENV, "-keypass:env", PASSWORD_ENV,
             "-dname", "CN=Lanloom Flow, OU=Local, O=Lanloom, L=Local, ST=Local, C=CN"], quiet=True)

    # 7. sign (v1 + v2 + v3) and verify
    run([java, "-jar", apksigner_jar, "sign", "--ks", KEYSTORE, "--ks-key-alias", KEY_ALIAS,
         "--ks-pass", f"env:{PASSWORD_ENV}", "--key-pass", f"env:{PASSWORD_ENV}",
         "--min-sdk-version", "26", "--out", signed, aligned], quiet=True)
    verify = run([java, "-jar", apksigner_jar, "verify", "--verbose", "--print-certs", signed], quiet=True)
    print(verify.stdout.strip().splitlines()[0] if verify.stdout.strip() else "verified")
    badging = run([aapt2, "dump", "badging", signed], quiet=True)
    for line in badging.stdout.splitlines():
        if line.startswith(("package:", "sdkVersion", "targetSdkVersion", "application-label", "launchable-activity")):
            print("  " + line.strip())

    # 8. Bind the update manifest to this signing identity, then publish atomically.
    ensure_update_trust(java, apksigner_jar, signed)
    sys.path.insert(0, str(PROJECT_DIR))
    activity = (APP_MAIN / 'java/com/lanloom/flow/MainActivity.java').read_text('utf-8')
    if f'APP_VERSION_CODE = {VERSION_CODE};' not in activity or f'APP_VERSION_NAME = "{VERSION_NAME}";' not in activity:
        fail('Client version and release version differ')
    from android.publish_apk import publish
    deliver_dir = PROJECT_DIR / os.environ.get('LANLOOM_DELIVERY', 'deliver')
    dist_dir = ANDROID_DIR / 'dist'
    deliver_dir.mkdir(exist_ok=True)
    dist_dir.mkdir(exist_ok=True)
    publish(signed, deliver_dir, (VERSION_NAME, int(VERSION_CODE)))
    shutil.copyfile(signed, dist_dir / APK_NAME)
    shutil.copyfile(deliver_dir / 'lanloom-android.json', dist_dir / 'lanloom-android.json')
    digest = hashlib.sha256(signed.read_bytes()).hexdigest()
    print(f"APK: {deliver_dir / APK_NAME} ({signed.stat().st_size} bytes)")
    print(f"SHA-256: {digest}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
