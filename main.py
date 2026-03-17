import os
import sys
import types

# Stub out modules unavailable on iOS before any imports trigger them.
# iOS cannot fork processes, so _multiprocessing C extension doesn't exist.
if os.environ.get("KIVY_BUILD", "") == "ios":
    # Stub _multiprocessing (no fork on iOS)
    _mp = types.ModuleType("_multiprocessing")
    _mp.SemLock = None
    sys.modules["_multiprocessing"] = _mp

    # Augment the subprocess stub with missing attributes that multiprocessing needs.
    # Stubs must be callable (not None) since code may call them.
    import subprocess as _sub

    def _subprocess_not_available(*args, **kwargs):
        raise OSError("subprocess is not available on iOS")

    if not hasattr(_sub, "Popen"):
        _sub.Popen = _subprocess_not_available
    if not hasattr(_sub, "_args_from_interpreter_flags"):
        _sub._args_from_interpreter_flags = lambda: []
    if not hasattr(_sub, "run"):
        _sub.run = _subprocess_not_available
    if not hasattr(_sub, "call"):
        _sub.call = _subprocess_not_available
    if not hasattr(_sub, "check_call"):
        _sub.check_call = _subprocess_not_available
    if not hasattr(_sub, "check_output"):
        _sub.check_output = _subprocess_not_available

# Patch RNS platformutils with iOS detection before anything else imports RNS.
# kivy-ios sets KIVY_BUILD=ios in the environment. RNS upstream only knows
# "darwin" (which covers both macOS and iOS via sys.platform). We monkey-patch
# the vendored platformutils so every `is_ios()` / `get_platform()` call in the
# entire stack returns the correct value on iOS devices.
if os.environ.get("KIVY_BUILD", "") == "ios":
    import RNS.vendor.platformutils as _pu

    _original_get_platform = _pu.get_platform

    def _patched_get_platform():
        return "ios"

    def _is_ios():
        return True

    _pu.get_platform = _patched_get_platform
    _pu.is_ios = _is_ios

    # is_darwin() should return False on iOS so existing darwin-only code
    # (e.g. macOS desktop integration) doesn't run on the phone.
    _pu.is_darwin = lambda: False

    # Patch RNodeInterface to use CoreBluetooth instead of bleak for BLE.
    # This replaces the BLEConnection class with our iOS-native implementation
    # so that RNode BLE works via CoreBluetooth on iOS devices.
    try:
        from RNS.Interfaces import RNodeInterface as _rni
        from rnode_ble_ios import IOSBLEConnection
        _rni.BLEConnection = IOSBLEConnection
        # Prevent bleak import error by marking it as already loaded
        IOSBLEConnection.bleak = True
    except Exception as _e:
        pass  # rnode_ble_ios may not be available in all builds
else:
    # On non-iOS platforms, add a no-op is_ios for compatibility
    import RNS.vendor.platformutils as _pu
    if not hasattr(_pu, "is_ios"):
        _pu.is_ios = lambda: False

try:
    import sbapp.main
except Exception as _exc:
    import traceback
    traceback.print_exc(file=sys.stdout)
    sys.stdout.flush()
    raise