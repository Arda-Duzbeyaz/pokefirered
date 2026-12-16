# FireRed Link mobile development

Update the multiplayer ROM, FireRed Link app and Python server together.
The new version supports 20 trainers in a world. It shows the online count,
names and distinct cap and jacket colours. When connected, open the normal
in-game **START → WATCH** menu to follow live battles on any map. Left and
Right change fights. B exits. The view shows active battlers, HP and turns
with last moves in singles. This public battle information is visible to
others in the same world. Neither app includes a ROM or save.

Before updating, save in-game and back up your own cartridge save. In Delta,
long-press the old game and choose **Manage Save File → Export Save File**.
Import the updated game, then use **Manage Save File → Import Save File**
on its new entry. Choose the exported file and start from **Continue**.
Keep the original entry until the party, badges and position match. Avoid
using save states across ROM versions.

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
3. Connect [Tailscale on the iPhone](https://tailscale.com/docs/install/ios)
   with access to the host PC. If your friend uses a separate tailnet, the
   host can [share the PC](https://tailscale.com/docs/features/sharing) with them.
4. Import the matching patched GBA file into Delta and launch it. Open the
   emulator pause menu and select **Multiplayer**. Paste the host's
   `IPv4:port` into **Tailscale address**, tap **Test connection**, then use
   **Connect & Resume**. The port defaults to 8765 when you enter only an
   IPv4 address. If iOS asks for Local Network access, tap **Allow**.
5. For offline play, select **Disconnect**. Delta keeps its usual in-game
   cartridge saves. Loading a save-state ends a live link.

### Host the world on Windows

Connect Tailscale on the host PC and run this from the iOS branch checkout.
If you're using an older Windows kit, first copy the updated
[`start-server.ps1`](../netplay/start-server.ps1) into its `netplay` folder.

```powershell
.\netplay\start-server.bat -Tailscale
```

The launcher displays an address such as `100.x.y.z:8765` to share with
players. It listens on the PC's Tailscale IPv4 address. Keep the PC awake and the
launcher open while playing. Windows Firewall and the tailnet policy must allow
TCP 8765 from the iPhone, or the port selected with `-Port`. Use the same
Tailscale IP in the PC player's `-WorldHost` setting, including when playing
on the host PC. The emulator's GDB address stays at `127.0.0.1`.

**Test connection** checks that the TCP port is reachable. The multiplayer
status and player count confirm that the game joined the world.

The build disables the upstream signing entitlements for the sideloaded
variant. The fork does not use the upstream Apple team or its CloudKit
container. AltStore signing, iOS local-network permission behavior, launching
the signed build, and mixed-device battle and trade all require an iPhone.
Keep the ROM separate from the IPA.

To build on a Mac with Xcode 26 and Git LFS installed:

```sh
mobile/prepare.sh ios /tmp/firered-ios
mobile/ios/build.sh /tmp/firered-ios
```

The unsigned output is `/tmp/firered-ios/FireRed-Link-unsigned.ipa`.
