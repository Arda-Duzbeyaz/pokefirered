# FireRed Link mobile development

Use the [multiplayer kit from `3ff3d83`](https://github.com/Arda-Duzbeyaz/pokefirered/actions/runs/49846095305) with this Android build.
Update the host's Python server and the desktop bridges too. Neither Android
package includes a ROM or a save.

## Multiplayer changes

The top-left count includes you and everyone else in your world, up to 20
trainers. Nearby players have names and distinct cap and jacket colours.
Open **START → WATCH** in the field to follow battles across maps. Press
Left or Right to change fights and B to leave. Others in your world can see
your active battlers, levels, HP percentages, turn and last moves in singles.
The WATCH screen is a live summary. It does not take a player slot in the
battle or let viewers choose moves.

Online battles send move data sooner and shorten the pauses after messages.
Keep both games at normal speed.

## Keep your save when changing builds

Save in-game and keep the old app and ROM until you have checked your
progress in the new build. Android stores saves separately for each app
and each ROM hash. Save inside FireRed, then choose **Menu → Export Save**.
Pick a folder such as Downloads and tap **Save** to write a portable `.sav`.
**Save progress** writes to the app's private storage.
To restore a backup, open the patched ROM, choose **Menu → Import Save**
and then **Continue**. Check your team and position.

## Android installation

1. From the FireRed Link Android workflow on `multiplayer/android`, download
   `FireRed-Link-Android` and extract `app-standard-debug.apk`. Install it on an
   arm64 or x86-64 Android device with OpenGL ES 3 and Android 6 or newer.
   The fullscreen APK from `FireRed-Link-Android-Fullscreen` uses a separate
   app ID and save storage. If an earlier debug APK uses a different signing
   key, install the other variant alongside it and import your backup there.
   Keep the old app and its data until your save loads in the update.
2. Join the same Tailscale network as the server. Leave Tailscale connected
   while playing.
3. Open FireRed Link, tap **Open ROM**, and import the patched GBA file from
   the matching multiplayer kit. Start or continue a game.
4. Open **Menu → Multiplayer** and use the host's Tailscale IPv4 address and port **8765**. Enter an
   individual trainer name of up to seven letters, numbers, underscores or
   hyphens. Avatar 0 and 1 select the two sprite appearances.
5. Find each other on the same in-game map. Face an adjacent trainer and press
   **A** to invite them to a single battle or trade.

Opening a ROM enters fullscreen. Swipe in from the top or bottom to
temporarily reveal the Android system bars. In portrait, the game uses the
available width and the controls sit below it. In landscape, the game uses
the largest 3:2 area the display can fit, with touch controls at the edges.
Controls that overlap the game are translucent. Slide your thumb across
the D-pad to change direction while holding a face button.

FireRed Link copies the ROM into app-private storage. Use the in-game Save
command first, then tap **Menu → Save progress** if you want to flush the cartridge save to
storage immediately. The app also periodically flushes the cartridge save.

To transfer progress, download your in-game FireRed `.sav` to your phone.
The raw save is 131,072 bytes (128 KiB), which some apps display as 131 KB.
The importer also accepts a FireRed save followed by a 16-byte emulator clock
footer or blank padding, up to 1 MiB.
Open the matching ROM in FireRed Link, tap **Menu → Import Save**, choose the file
in Android's file picker, and tap **Import** to confirm. The game restarts
and loads the cartridge save through **Continue**. If you already had
progress in that copy of the app, it keeps a backup in the app's private
`files/save-backups` folder.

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
loop. The presence, cable and direct invitation mailboxes must all match before
any RAM is modified. The extended roster has its own version and size checks. Network calls use nonblocking sockets. Loading a saved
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
