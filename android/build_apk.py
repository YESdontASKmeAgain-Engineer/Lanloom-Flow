#!/usr/bin/env python3
"""Build the Lanloom Flow Android controller APK without Gradle.

Uses the portable toolchain in <project>/.build/android-toolchain:
  aapt2 (resource compile + link) -> javac -> d8 (dex) -> zipalign -> apksigner

Environment overrides (optional):
  LANLOOM_TOOLCHAIN   directory containing jdk/ and sdk/ (default: .build/android-toolchain)
  ANDROID_JAVA_HOME   JDK root when not using the bundled toolchain
  ANDROID_SDK_ROOT    SDK root (expects build-tools/<ver> and platforms/android-<ver>)
"""
from __future__ import annotations

import hashlib
import locale
import os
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
VERSION_CODE = "34"
VERSION_NAME = "1.0.33"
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


def find_toolchain() -> tuple[Path, Path, Path]:
    """Return (jdk_home, build_tools_dir, android_jar)."""
    toolchain = Path(os.environ.get("LANLOOM_TOOLCHAIN", PROJECT_DIR / ".build" / "android-toolchain"))
    jdk = None
    sdk = None
    for candidate in sorted((toolchain / "jdk").glob("jdk-*")):
        if (candidate / "bin" / "javac.exe").exists():
            jdk = candidate
    if jdk is None and os.environ.get("ANDROID_JAVA_HOME"):
        candidate = Path(os.environ["ANDROID_JAVA_HOME"])
        if (candidate / "bin" / "javac.exe").exists():
            jdk = candidate
    sdk = Path(os.environ.get("ANDROID_SDK_ROOT", toolchain / "sdk"))
    if not (sdk / "build-tools").is_dir():
        fail(f"Android build-tools not found under {sdk}. See the root README.md for toolchain setup.")
    build_tools = sorted((sdk / "build-tools").iterdir())[-1]
    platforms = sorted((sdk / "platforms").glob("android-*"))
    if not platforms:
        fail(f"Android platform (android.jar) not found under {sdk / 'platforms'}.")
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


def main() -> int:
    if len(os.environ.get(PASSWORD_ENV, '')) < 6:
        fail(f'Set {PASSWORD_ENV} in the build environment (at least 6 characters).')
    jdk, build_tools, android_jar = find_toolchain()
    java = jdk / "bin" / "java.exe"
    javac = jdk / "bin" / "javac.exe"
    keytool = jdk / "bin" / "keytool.exe"
    aapt2 = build_tools / "aapt2.exe"
    zipalign = build_tools / "zipalign.exe"
    d8_jar = build_tools / "lib" / "d8.jar"
    apksigner_jar = build_tools / "lib" / "apksigner.jar"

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

    # 2. compile Java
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

    # 4. add classes.dex to the APK
    shutil.copyfile(temp_apk, unaligned)
    with zipfile.ZipFile(unaligned, "a", zipfile.ZIP_DEFLATED) as apk:
        apk.write(dex_file, "classes.dex")

    # 5. align
    run([zipalign, "-f", "-p", "4", unaligned, aligned], quiet=True)

    # 6. signing key (self-signed release key for sideloading; keep it for future updates)
    KEYSTORE.parent.mkdir(parents=True, exist_ok=True)
    if not KEYSTORE.exists():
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

    # 8. publish
    dist_dir = ANDROID_DIR / "dist"
    deliver_dir = PROJECT_DIR / "deliver"
    dist_dir.mkdir(exist_ok=True)
    deliver_dir.mkdir(exist_ok=True)
    dist_target = dist_dir / APK_NAME
    deliver_target = deliver_dir / APK_NAME
    shutil.copyfile(signed, dist_target)
    shutil.copyfile(signed, deliver_target)
    digest = hashlib.sha256(signed.read_bytes()).hexdigest()
    print(f"APK: {deliver_target} ({signed.stat().st_size} bytes)")
    print(f"SHA-256: {digest}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
