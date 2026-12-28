# SPDX-License-Identifier: BSD-3-Clause
"""Host-free checks for `resolve_api`'s start and connect defaults.

Covers backlog row 157: the UI start is the default on Windows while `-nogui`
stays opt-in, the platform log path is the default `host_log`, the timeout
message includes the log tail, and a script-server handshake failure line fails
the connect at once instead of waiting out the deadline.

    python tests/resolve/test_resolve_api.py
"""

import os
import sys
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent))

import resolve_api

# The concrete Path class for the real platform. Tests that pretend `os.name`
# is "nt" use this so a Linux runner can still build a temp path while the
# default-platform branch is being exercised (pathlib.Path would otherwise pick
# WindowsPath from os.name and refuse to instantiate).
NATIVE_PATH = type(Path("."))


class FakeProcess:
    def __init__(self, arguments):
        self.arguments = arguments
        self.pid = 4242

    def poll(self):
        return None


def with_fake_popen(body):
    """Run `body()` with Popen captured; returns the argument lists it saw."""
    calls = []
    original = resolve_api.subprocess.Popen

    def fake_popen(arguments, cwd=None, env=None):
        calls.append(list(arguments))
        return FakeProcess(arguments)

    with tempfile.TemporaryDirectory() as tmp:
        executable = NATIVE_PATH(tmp) / "Resolve.exe"
        executable.write_bytes(b"x")
        resolve_api.subprocess.Popen = fake_popen
        try:
            body(executable)
        finally:
            resolve_api.subprocess.Popen = original
    return calls


def run_cases():
    results = []

    def case(name, body):
        try:
            ok, detail = body()
        except Exception as error:                        # noqa: BLE001
            ok, detail = False, f"raised {type(error).__name__}: {error}"
        results.append((name, ok, detail))

    def windows_default_is_ui():
        original_name = resolve_api.os.name
        original_path = resolve_api.Path
        resolve_api.os.name = "nt"
        resolve_api.Path = NATIVE_PATH
        try:
            calls = with_fake_popen(lambda exe: resolve_api.launch(str(exe)))
        finally:
            resolve_api.os.name = original_name
            resolve_api.Path = original_path
        ok = bool(calls) and "-nogui" not in calls[0]
        return ok, f"arguments {calls}"

    def windows_nogui_is_opt_in():
        original_name = resolve_api.os.name
        original_path = resolve_api.Path
        resolve_api.os.name = "nt"
        resolve_api.Path = NATIVE_PATH
        try:
            calls = with_fake_popen(lambda exe: resolve_api.launch(str(exe), nogui=True))
        finally:
            resolve_api.os.name = original_name
            resolve_api.Path = original_path
        ok = bool(calls) and "-nogui" in calls[0]
        return ok, f"arguments {calls}"

    def posix_default_stays_headless():
        ok = (resolve_api.default_nogui("posix") is True
              and resolve_api.default_nogui("nt") is False)
        return ok, "default_nogui(posix) and default_nogui(nt) differ"

    def default_host_log_is_platform_path():
        original_name = resolve_api.os.name
        original_path = resolve_api.Path
        original_appdata = os.environ.get("APPDATA")
        resolve_api.os.name = "nt"
        resolve_api.Path = NATIVE_PATH
        os.environ["APPDATA"] = r"C:\Users\test\AppData\Roaming"
        try:
            path = resolve_api.default_host_log()
        finally:
            resolve_api.os.name = original_name
            resolve_api.Path = original_path
            if original_appdata is None:
                os.environ.pop("APPDATA", None)
            else:
                os.environ["APPDATA"] = original_appdata
        ok = path is not None and path.replace("\\", "/").endswith(
            "Blackmagic Design/DaVinci Resolve/Support/logs/davinci_resolve.log")
        return ok, f"path {path}"

    def handshake_line_is_found_only_after_offset():
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / "davinci_resolve.log"
            log.write_text("old Failed to connect to script server line\n",
                           encoding="utf-8")
            offset = resolve_api.log_size(log)
            old_ignored = resolve_api.handshake_failure(str(log), offset) is None
            with log.open("a", encoding="utf-8") as stream:
                stream.write("RemoteApp::Connect ... ioctlsocket(block) err 1\n")
            found = resolve_api.handshake_failure(str(log), offset)
        ok = old_ignored and found is not None and "ioctlsocket(block)" in found
        return ok, f"old ignored {old_ignored}, found {found!r}"

    def failure_line_fails_connect_fast():
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / "davinci_resolve.log"
            log.write_text("", encoding="utf-8")
            original_dir = resolve_api.scripting_api_dir
            original_default_log = resolve_api.default_host_log
            original_library = resolve_api.library_path
            original_module = sys.modules.get("DaVinciResolveScript")

            def scriptapp(name):
                with log.open("a", encoding="utf-8") as stream:
                    stream.write("2026-12-27 Failed to connect to script server, retrying\r\n")
                return None

            sys.modules["DaVinciResolveScript"] = SimpleNamespace(scriptapp=scriptapp)
            resolve_api.scripting_api_dir = lambda: tmp
            resolve_api.default_host_log = lambda: str(log)
            resolve_api.library_path = lambda executable=None: None
            started = time.monotonic()
            try:
                resolve_api.connect(timeout=30, poll=0.02)
                error = None
            except Exception as caught:                   # noqa: BLE001
                error = caught
            finally:
                resolve_api.scripting_api_dir = original_dir
                resolve_api.default_host_log = original_default_log
                resolve_api.library_path = original_library
                if original_module is None:
                    sys.modules.pop("DaVinciResolveScript", None)
                else:
                    sys.modules["DaVinciResolveScript"] = original_module
            elapsed = time.monotonic() - started
        ok = (isinstance(error, TimeoutError) and elapsed < 5.0
              and "Failed to connect to script server" in str(error))
        return ok, f"error {type(error).__name__} after {elapsed:.2f}s: {error}"

    def timeout_includes_default_log_tail():
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / "davinci_resolve.log"
            log.write_text("2026-12-27 still loading a project\n", encoding="utf-8")
            original_dir = resolve_api.scripting_api_dir
            original_default_log = resolve_api.default_host_log
            original_library = resolve_api.library_path
            original_module = sys.modules.get("DaVinciResolveScript")
            sys.modules["DaVinciResolveScript"] = SimpleNamespace(
                scriptapp=lambda name: None)
            resolve_api.scripting_api_dir = lambda: tmp
            resolve_api.default_host_log = lambda: str(log)
            resolve_api.library_path = lambda executable=None: None
            try:
                resolve_api.connect(timeout=0.25, poll=0.02)
                error = None
            except Exception as caught:                   # noqa: BLE001
                error = caught
            finally:
                resolve_api.scripting_api_dir = original_dir
                resolve_api.default_host_log = original_default_log
                resolve_api.library_path = original_library
                if original_module is None:
                    sys.modules.pop("DaVinciResolveScript", None)
                else:
                    sys.modules["DaVinciResolveScript"] = original_module
        ok = (isinstance(error, TimeoutError)
              and "still loading a project" in str(error)
              and "the host log ends with" in str(error))
        return ok, f"error {type(error).__name__}: {error}"

    case("Windows default launch uses the UI start", windows_default_is_ui)
    case("--nogui stays an opt-in on Windows", windows_nogui_is_opt_in)
    case("other platforms keep the headless default", posix_default_stays_headless)
    case("default host_log is the platform log path", default_host_log_is_platform_path)
    case("handshake failure is read only after the start offset",
         handshake_line_is_found_only_after_offset)
    case("a script-server failure line fails the connect fast",
         failure_line_fails_connect_fast)
    case("a timeout includes the default log tail", timeout_includes_default_log_tail)

    return results


def main():
    results = run_cases()
    failed = 0
    for index, (name, ok, detail) in enumerate(results, 1):
        print(f"case {index}: {name} ... {'ok' if ok else 'FAILED'} ({detail})")
        failed += 0 if ok else 1
    print(f"resolve api test: {failed} case(s) failed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
