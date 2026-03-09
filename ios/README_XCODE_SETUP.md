# Xcode Project Configuration for Reticulum iOS

After generating the Xcode project with `toolchain create Sideband .`,
apply these changes in Xcode.

## Info.plist Additions

Add these keys to `Sideband-ios/Sideband/Info.plist`:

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
