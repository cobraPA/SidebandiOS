# Xcode Project Configuration for Reticulum iOS

After generating the Xcode project with `toolchain create Sideband .`,
apply these changes.

## Native Bridge Files

Copy the following files from `ios/` into the Xcode project's source directory
and add them to the Xcode target:

- `bridge.h` — Native ObjC bridge header (BGTaskScheduler, notifications, CoreMotion)
- `bridge.m` — Native ObjC bridge implementation
- `main.m` — Modified kivy-ios entry point with BGTask registration at launch
- `sideband-Info.plist` — Info.plist with BGTask identifiers, BLE/network entitlements

**Important:** `main.m` replaces the default kivy-ios `main.m`. The key addition
is `register_background_tasks()` which must run during app launch (before the
SDL2 run loop starts) because iOS requires BGTaskScheduler registration before
`applicationDidFinishLaunching` returns.

The `#include "SDL_main.h"` path in `main.m` must be updated to match your
kivy-ios dist path, e.g.:
```c
#include "/path/to/SidebandiOS/dist/include/common/sdl2/SDL_main.h"
```

## Required Frameworks

Add these frameworks to the Xcode target (Build Phases > Link Binary With Libraries):

- `BackgroundTasks.framework` — BGTaskScheduler for background sync
- `UserNotifications.framework` — Local notification delivery
- `CoreBluetooth.framework` — RNode BLE connectivity
- `CoreMotion.framework` — Sensor telemetry (already included by kivy-ios)

## Info.plist Additions

The included `sideband-Info.plist` contains all required keys. If applying
manually to an existing plist, add:

```xml
<!-- Background task identifiers -->
<key>BGTaskSchedulerPermittedIdentifiers</key>
<array>
    <string>net.reticulum.sideband.sync</string>
    <string>net.reticulum.sideband.refresh</string>
</array>

<!-- Background modes -->
<key>UIBackgroundModes</key>
<array>
    <string>fetch</string>
    <string>processing</string>
    <string>bluetooth-central</string>
</array>

<!-- Permission descriptions -->
<key>NSBluetoothAlwaysUsageDescription</key>
<string>Reticulum uses Bluetooth to connect to RNode LoRa transceivers</string>
<key>NSLocalNetworkUsageDescription</key>
<string>Reticulum uses local networking to discover and communicate with nearby peers</string>
<key>NSBonjourServices</key>
<array>
    <string>_reticulum._udp</string>
</array>
```

## Entitlements

Add to `Sideband.entitlements`:

```xml
<key>com.apple.developer.networking.multicast</key>
<true/>
```

Note: Multicast entitlement requires Apple approval for App Store.
Works without approval for development builds on your own device.

## Capabilities (in Xcode UI)

1. Signing & Capabilities > + Capability > Background Modes
   - Check: Background fetch
   - Check: Background processing
   - Check: Uses Bluetooth LE accessories

2. Signing & Capabilities > + Capability > Multicast Networking

## Architecture Notes

### Why native ObjC bridge instead of pyobjus?

pyobjus cannot convert Python callables to Objective-C blocks. APIs like
`BGTaskScheduler.registerForTaskWithIdentifier:usingQueue:launchHandler:`
require block callbacks. The native bridge pattern is:

1. `bridge.m` implements all block-based callbacks in native ObjC
2. State is exposed as properties on the `bridge` singleton
3. Python polls these properties via `autoclass('bridge').sharedInstance()`
4. Python calls bridge methods to schedule tasks and complete them

This same pattern should be used for any future iOS API that requires blocks.
