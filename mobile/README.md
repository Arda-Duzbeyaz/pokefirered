# FireRed Link mobile development

The mobile emulators use the released multiplayer ROM from commit
`2d135803` and the existing version-1 Python world server. Windows keeps
using its current bridge. No ROM or save data is included in either app.

## Android installation

1. From the FireRed Link Android workflow on `multiplayer/android`, download
   `FireRed-Link-Android` and extract `app-debug.apk`. Install it on an arm64 or
   x86-64 Android device with OpenGL ES 3 and Android 6 or newer. The APK uses
   the build's debug signing key, so a build signed by another key cannot
   install over it.
2. Join the same Tailscale network as the server. Leave Tailscale connected
   while playing.
3. Open FireRed Link, tap **Open ROM**, and import the patched GBA file from
   the matching multiplayer kit. Start or continue a game.
4. Tap **Multiplayer** and connect to **100.70.120.34**, port **8765**. Enter an
   individual trainer name of up to seven letters, numbers, underscores or
   hyphens. Avatar 0 and 1 select the two sprite appearances.
5. Find each other on the same in-game map. Face an adjacent trainer and press
   **A** to invite them to a single battle or trade.

FireRed Link copies the ROM into app-private storage. Use the in-game Save
command first, then tap **Save** if you want to flush the cartridge save to
storage immediately. The app also periodically flushes the cartridge save.
Disconnect in the multiplayer menu to keep playing offline. Backgrounding
the app ends a live battle or trade. The bridge retries the world connection
when gameplay resumes.

## Network and compatibility

The embedded bridge speaks the same newline-delimited JSON and native cable
frames as the desktop bridge. It accepts numeric IPv4 addresses and uses
plain TCP inside the Tailscale tunnel. The world is `kanto`. The deployment
assumes the server listens on its tailnet interface and allows clients
without an additional application join code. The clients cover overworld
presence, native sessions and direct invitations. The ROM handles game
rules and collision, so this work retains the existing simultaneous
empty-tile collision limitation.

Read and write access to emulator memory stays inside the emulator frame
loop. All three mailbox identifiers and layout versions must match before
any RAM is modified. Network calls use nonblocking sockets. Loading a saved
state ends any active link rather than replaying stale network frames.

## Build Android

Use JDK 17 and install SDK 34, Build Tools 34.0.0, NDK 27.2.12479018 and CMake
3.22.1 into the Android SDK. From the root of the project run:

```sh
mobile/prepare.sh android /tmp/firered-mobile
mobile/tests/run.sh /tmp/firered-mobile
mobile/android/build.sh /tmp/firered-mobile
```

The build reconstructs a LibretroDroid fork from a pinned upstream revision,
keeps its renderer, audio and Libretro input support, and uses the mGBA 0.10.5
Libretro core built from source. The Android frontend derives from
LibretroDroid's GPL-3.0-or-later sample. The mGBA core is MPL-2.0. See upstream
licence files for the libraries and bundled notices. The source modifications,
pins and build scripts here accompany the APK. The shared bridge is MIT.

Physical-device tests should cover installation, app switching, touch input,
save import/reload, and at least one battle and trade between Windows and
Android. The Linux host tests exercise the native bridge against the same
Python server using synthetic EWRAM mailboxes. They do not substitute for
a phone running the ROM.

## iPhone installation

The iPhone fork is reconstructed from the pinned AGPL-3.0 Delta source and
its original VBA-M GBA core. It uses the same embedded bridge as Android.

1. Download the unsigned IPA from the FireRed Link iOS workflow on
   `multiplayer/ios`. Use an iPhone running iOS 17.4 or newer.
2. Use AltStore Classic installed with AltServer. In **My Apps**, tap **+**,
   then select the downloaded IPA. AltStore signs the IPA using your Apple
   account. Keep AltStore's normal signing and refresh setup available.
3. Join your server's Tailscale network. Import the matching patched GBA file
   into Delta and launch it. Open the emulator pause menu and select
   **Multiplayer**. Connect to **100.70.120.34:8765**, then resume the game.
4. For offline play, select **Disconnect**. Delta keeps its usual in-game
   cartridge saves. Loading a save-state ends a live link.

The build disables the upstream signing entitlements for the sideloaded
variant. The fork does not use the upstream Apple team or its CloudKit
container. AltStore signing, iOS local-network permission behavior, launching
the signed build, and mixed-device battle and trade all require an iPhone.
Keep the ROM separate from the IPA.

To build on a Mac with Xcode 26, Git LFS and `mogenerator` installed:

```sh
mobile/prepare.sh ios /tmp/firered-ios
mobile/ios/build.sh /tmp/firered-ios
```

The unsigned output is `/tmp/firered-ios/FireRed-Link-unsigned.ipa`.
