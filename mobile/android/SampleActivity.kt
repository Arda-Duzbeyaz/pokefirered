/*
 * Based on LibretroDroid's sample application.
 * Copyright (C) 2022 Filippo Scognamiglio
 * SPDX-License-Identifier: GPL-3.0-or-later
 */
package com.swordfish.libretrodroid

import android.content.res.Configuration
import android.content.res.ColorStateList
import android.graphics.Color
import android.graphics.Typeface
import android.graphics.drawable.RippleDrawable
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.text.InputType
import android.text.TextUtils
import android.util.AtomicFile
import android.view.Gravity
import android.view.KeyEvent
import android.view.InputDevice
import android.view.View
import android.view.SurfaceView
import android.view.WindowManager
import android.widget.EditText
import android.widget.FrameLayout
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import android.widget.Toast
import androidx.activity.result.contract.ActivityResultContracts
import androidx.appcompat.app.AlertDialog
import androidx.appcompat.app.AppCompatActivity
import androidx.core.view.ViewCompat
import androidx.core.view.WindowCompat
import androidx.core.view.WindowInsetsCompat
import androidx.core.view.WindowInsetsControllerCompat
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.lifecycleScope
import com.swordfish.libretrodroid.session.LibretroDroidSession
import com.swordfish.libretrodroid.session.SessionConfig
import java.io.File
import java.nio.ByteBuffer
import java.nio.ByteOrder
import java.security.MessageDigest
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.collect
import kotlinx.coroutines.launch
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withContext

private const val FIRERED_SAVE_SIZE = 128 * 1024
private const val MAX_SAVE_INPUT_SIZE = 1024 * 1024
private const val GBA_CLOCK_FOOTER_SIZE = 16
private const val SAVE_SECTOR_SIZE = 4096
private const val SAVE_SECTORS_PER_SLOT = 14
private const val SAVE_SECTOR_SIGNATURE = 0x08012025
private const val NETPLAY_PAUSE_GRACE_MS = 1_500L

class SampleActivity : AppCompatActivity() {
    private val session = LibretroDroidSession
    private val settings by lazy { getSharedPreferences("firered", MODE_PRIVATE) }
    private val saveLock = Mutex()
    private lateinit var console: FrameLayout
    private lateinit var surface: SurfaceView
    private lateinit var deck: EmulatorDeck
    private lateinit var emptyScreen: View
    private val touchKeys = mutableSetOf<Int>()
    private val hardwareKeys = mutableSetOf<Int>()
    private lateinit var status: TextView
    private var game: File? = null
    private var autoSave: Job? = null
    private var pendingNetworkPause: Job? = null
    private var swapping = false
    private var coreFailed = false
    private var exporting = false

    private external fun configureNetplay(host: String, port: Int, name: String, gender: Int, path: String): Boolean
    private external fun disconnectNetplay()
    private external fun suspendNetplay()
    private external fun netplayStatus(): String

    private val picker = registerForActivityResult(ActivityResultContracts.OpenDocument()) { uri ->
        if (uri != null && !swapping) lifecycleScope.launch {
            swapping = true
            try {
                val rom = withContext(Dispatchers.IO) { importRom(uri) }
                if (rom != game) {
                    if (!coreFailed) persistSave()
                    openGame(rom)
                }
                settings.edit().putString("rom", rom.name).apply()
            } catch (error: Exception) {
                notify(error.message ?: "Could not load ROM")
            } finally {
                swapping = false
            }
        }
    }

    private val savePicker = registerForActivityResult(ActivityResultContracts.OpenDocument()) { uri ->
        val rom = game
        if (uri != null && rom != null && !swapping) {
            AlertDialog.Builder(this)
                .setTitle("Import FireRed save?")
                .setMessage("FireRed will restart. The app keeps a backup of your current save before importing.")
                .setNegativeButton("Cancel", null)
                .setPositiveButton("Import") { _, _ -> importSave(rom, uri) }
                .show()
        }
    }

    private val exportPicker = registerForActivityResult(
        ActivityResultContracts.CreateDocument("application/octet-stream")
    ) { uri ->
        lifecycleScope.launch { finishSaveExport(uri) }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        System.loadLibrary("libretrodroid")
        WindowCompat.setDecorFitsSystemWindows(window, false)
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.P) {
            window.attributes = window.attributes.apply {
                layoutInDisplayCutoutMode = WindowManager.LayoutParams.LAYOUT_IN_DISPLAY_CUTOUT_MODE_SHORT_EDGES
            }
        }
        console = buildConsole()
        ViewCompat.setOnApplyWindowInsetsListener(console) { view, insets ->
            val types = WindowInsetsCompat.Type.displayCutout() or
                (if (game == null) WindowInsetsCompat.Type.systemBars() else 0)
            val safeArea = insets.getInsets(types)
            view.setPadding(safeArea.left, safeArea.top, safeArea.right, safeArea.bottom)
            insets
        }
        setContentView(console)
        window.statusBarColor = ConsoleColors.paper
        window.navigationBarColor = ConsoleColors.panel
        updateFullscreen()
        lifecycleScope.launch {
            session.errors.collect {
                coreFailed = true
                notify(it.message ?: "Emulator failed")
            }
        }
        settings.getString("rom", null)?.let { filename ->
            File(filesDir, filename).takeIf(File::isFile)?.let(::openGame)
        }
    }

    override fun onResume() {
        super.onResume()
        pendingNetworkPause?.cancel()
        updateFullscreen()
        if (game != null) session.start()
        autoSave = lifecycleScope.launch {
            var seconds = 0
            while (true) {
                updateStatus()
                if (++seconds % 5 == 0 && !swapping && !coreFailed) persistSave()
                delay(1000)
            }
        }
    }

    override fun onPause() {
        autoSave?.cancel()
        releaseInput()
        if (game != null && !swapping && !coreFailed) lifecycleScope.launch { persistSave() }
        if (game != null) session.stop()
        pendingNetworkPause?.cancel()
        pendingNetworkPause = lifecycleScope.launch {
            delay(NETPLAY_PAUSE_GRACE_MS)
            suspendNetplay()
        }
        super.onPause()
    }

    override fun onDestroy() {
        pendingNetworkPause?.cancel()
        closeGame()
        disconnectNetplay()
        super.onDestroy()
    }

    private fun buildConsole(): FrameLayout {
        val root = FrameLayout(this)
        status = TextView(this).apply {
            gravity = Gravity.CENTER
            setSingleLine()
            ellipsize = TextUtils.TruncateAt.END
            textSize = 12f
            setTypeface(Typeface.DEFAULT, Typeface.BOLD)
            setPadding(dp(6), 0, dp(6), 0)
        }
        val menu = actionButton("Menu", ConsoleColors.ink, ConsoleColors.white, ::gameMenu)

        val display = FrameLayout(this).apply {
            setBackgroundColor(Color.BLACK)
        }
        surface = SurfaceView(this).apply {
            keepScreenOn = true
            // Keep the render buffer at an integer multiple of the GBA screen.
            // Android scales it to the view, so rotating just changes layout.
            holder.setFixedSize(720, 480)
            contentDescription = "Game screen"
            importantForAccessibility = View.IMPORTANT_FOR_ACCESSIBILITY_YES
        }
        display.addView(surface, FrameLayout.LayoutParams(-1, -1))
        emptyScreen = LinearLayout(this).apply {
            gravity = Gravity.CENTER
            setBackgroundColor(Color.rgb(19, 24, 31))
            addView(actionButton("Open ROM", ConsoleColors.orange, ConsoleColors.ink, ::chooseRom),
                    LinearLayout.LayoutParams(dp(124), dp(46)))
        }
        display.addView(emptyScreen, FrameLayout.LayoutParams(-1, -1))
        deck = EmulatorDeck(this, display, status, menu) { key, held ->
            updateKey(touchKeys, hardwareKeys, key, held)
        }
        root.addView(deck, FrameLayout.LayoutParams(-1, -1))
        updateStatus()
        return root
    }

    private fun updateFullscreen() {
        val landscape = resources.configuration.orientation == Configuration.ORIENTATION_LANDSCAPE
        console.setBackgroundColor(if (landscape && game != null) ConsoleColors.panel else ConsoleColors.paper)
        val controller = WindowCompat.getInsetsController(window, window.decorView)
        controller.isAppearanceLightStatusBars = true
        controller.systemBarsBehavior = WindowInsetsControllerCompat.BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE
        if (game != null) controller.hide(WindowInsetsCompat.Type.systemBars())
        else controller.show(WindowInsetsCompat.Type.systemBars())
        ViewCompat.requestApplyInsets(console)
    }

    private fun actionButton(label: String, fill: Int, textColor: Int, action: () -> Unit) =
        TextView(this).apply {
            text = label
            gravity = Gravity.CENTER
            setTextColor(textColor)
            setTypeface(Typeface.DEFAULT, Typeface.BOLD)
            textSize = 14f
            background = RippleDrawable(ColorStateList.valueOf(0x26ffffff), shape(fill, dp(14)), null)
            isFocusable = true
            setOnClickListener { action() }
        }

    private fun updateStatus() {
        val label = if (game == null) "No ROM" else netplayStatus()
        if (status.text.toString() == label) return
        status.text = label
        val connected = label == "Connected"
        status.setTextColor(if (connected) Color.rgb(21, 97, 65) else ConsoleColors.muted)
        status.background = shape(if (connected) Color.rgb(219, 240, 226) else ConsoleColors.boundary, dp(16))
    }

    private fun chooseRom() {
        if (!swapping) picker.launch(arrayOf("*/*"))
    }

    private fun gameMenu() {
        if (swapping) return
        val entries = if (game == null) arrayOf("Open ROM", "Multiplayer")
                      else arrayOf("Open ROM", "Multiplayer", "Import Save", "Export Save", "Save progress")
        AlertDialog.Builder(this)
            .setTitle("Game menu")
            .setItems(entries) { _, option ->
                when (entries[option]) {
                    "Open ROM" -> chooseRom()
                    "Multiplayer" -> connectionMenu()
                    "Import Save" -> savePicker.launch(arrayOf("*/*"))
                    "Export Save" -> chooseSaveExport()
                    "Save progress" -> lifecycleScope.launch {
                        if (persistSave()) notify("In-game save copied to storage")
                    }
                    else -> Unit
                }
            }
            .setNegativeButton("Close", null)
            .show()
    }

    override fun onConfigurationChanged(newConfig: Configuration) {
        releaseInput()
        super.onConfigurationChanged(newConfig)
        updateFullscreen()
        deck.requestLayout()
        if (game != null) session.requestFrame()
    }

    override fun onWindowFocusChanged(hasFocus: Boolean) {
        super.onWindowFocusChanged(hasFocus)
        if (hasFocus && ::console.isInitialized) updateFullscreen()
        if (!hasFocus) releaseInput()
    }

    private fun updateKey(keys: MutableSet<Int>, otherKeys: Set<Int>, key: Int, held: Boolean) {
        if (game == null || (held && swapping)) return
        val changed = if (held) keys.add(key) else keys.remove(key)
        if (changed && key !in otherKeys) {
            session.sendKeyEvent(if (held) KeyEvent.ACTION_DOWN else KeyEvent.ACTION_UP, key)
        }
    }

    private fun releaseInput() {
        if (::deck.isInitialized) deck.release()
        if (game != null) {
            for (key in hardwareKeys) session.sendKeyEvent(KeyEvent.ACTION_UP, key)
        }
        touchKeys.clear()
        hardwareKeys.clear()
    }

    private fun openGame(rom: File) {
        closeGame()
        coreFailed = false
        val sram = saveFile(rom).let { if (it.baseFile.exists()) it.readFully() else null }
        session.create(
            SessionConfig(
                coreFilePath = File(applicationInfo.nativeLibraryDir, "libmgba_libretro_android.so").absolutePath,
                game = SessionConfig.GameSource.Path(rom.absolutePath),
                systemDirectory = filesDir.absolutePath,
                savesDirectory = filesDir.absolutePath,
                glesVersion = SessionConfig.GlesVersion.GLES_3,
                refreshRate = windowManager.defaultDisplay.refreshRate
            ),
            initialSram = sram
        )
        game = rom
        emptyScreen.visibility = View.GONE
        updateStatus()
        updateFullscreen()
        session.attach(surface)
        if (lifecycle.currentState.isAtLeast(Lifecycle.State.RESUMED)) session.start()
    }

    private fun closeGame() {
        if (game == null) return
        releaseInput()
        session.detach()
        session.destroy()
        game = null
        emptyScreen.visibility = View.VISIBLE
        updateStatus()
    }

    private fun saveFile(rom: File) = AtomicFile(File(filesDir, rom.nameWithoutExtension + ".sav"))

    // Keep the snapshot until Android returns the picker result, even if the
    // activity is recreated while the picker is open.
    private fun exportDraft() = AtomicFile(File(filesDir, "pending-save-export"))

    private fun chooseSaveExport() {
        val rom = game ?: return
        if (swapping || exporting) return
        exporting = true
        lifecycleScope.launch {
            try {
                saveLock.withLock {
                    check(rom == game && !swapping) { "Open the game you want to export again" }
                    val live = if (coreFailed) null else session.serializeSRAM()
                        .takeIf { it.size == FIRERED_SAVE_SIZE }
                    withContext(Dispatchers.IO) {
                        val saved = saveFile(rom)
                        val bytes = live ?: saved.baseFile.takeIf(File::isFile)?.let { saved.readFully() }
                        check(bytes != null && bytes.size == FIRERED_SAVE_SIZE) {
                            "Save inside FireRed first, then try again"
                        }
                        writeSave(exportDraft(), bytes)
                    }
                }
                exportPicker.launch("FireRed-save.sav")
            } catch (error: CancellationException) {
                throw error
            } catch (error: Exception) {
                exporting = false
                showSaveExportError(error)
            }
        }
    }

    private suspend fun finishSaveExport(uri: Uri?) {
        exporting = true
        try {
            withContext(Dispatchers.IO) {
                val draft = exportDraft()
                try {
                    if (uri != null) {
                        val bytes = draft.readFully()
                        check(bytes.size == FIRERED_SAVE_SIZE) { "Try exporting the save again" }
                        checkNotNull(contentResolver.openOutputStream(uri, "wt")) {
                            "Choose a writable folder"
                        }.use { it.write(bytes) }
                    }
                } finally {
                    draft.delete()
                }
            }
            if (uri != null) notify("Save exported")
        } catch (error: CancellationException) {
            throw error
        } catch (error: Exception) {
            showSaveExportError(error)
        } finally {
            exporting = false
        }
    }

    private fun showSaveExportError(error: Exception) {
        AlertDialog.Builder(this)
            .setTitle("Could not export save")
            .setMessage(error.message ?: "Try exporting to another folder")
            .setPositiveButton("OK", null)
            .show()
    }

    private fun writeSave(file: AtomicFile, bytes: ByteArray) {
        val stream = file.startWrite()
        try {
            stream.write(bytes)
            file.finishWrite(stream)
        } catch (error: Exception) {
            file.failWrite(stream)
            throw error
        }
    }

    private fun importSave(rom: File, uri: Uri) {
        if (swapping || game != rom) return
        swapping = true
        lifecycleScope.launch {
            try {
                val imported = withContext(Dispatchers.IO) { readImport(uri) }
                saveLock.withLock {
                    val current = if (coreFailed) null else session.serializeSRAM().takeIf { it.isNotEmpty() }
                    withContext(Dispatchers.IO) {
                        val file = saveFile(rom)
                        val previous = current ?: file.baseFile.takeIf(File::isFile)?.let { file.readFully() }
                        if (previous != null && !previous.contentEquals(imported)) {
                            val backups = File(filesDir, "save-backups")
                            check(backups.isDirectory || backups.mkdirs()) { "Could not create a save backup" }
                            val backup = File.createTempFile(rom.nameWithoutExtension + "-", ".sav", backups)
                            backup.writeBytes(previous)
                        }
                        writeSave(file, imported)
                    }
                    openGame(rom)
                }
                notify("Save imported. Choose Continue in FireRed.")
            } catch (error: CancellationException) {
                throw error
            } catch (error: Exception) {
                AlertDialog.Builder(this@SampleActivity)
                    .setTitle("Could not import save")
                    .setMessage(error.message ?: "Choose a FireRed in-game save")
                    .setPositiveButton("OK", null)
                    .show()
            } finally {
                swapping = false
            }
        }
    }

    private fun readImport(uri: Uri): ByteArray {
        val imported = ByteArray(FIRERED_SAVE_SIZE)
        val unsupported = "Choose an in-game FireRed save. If this came from a save state, load it on your computer and save in FireRed first."
        checkNotNull(contentResolver.openInputStream(uri)) { "Could not read the save file" }.use { input ->
            var written = 0
            while (written < imported.size) {
                val count = input.read(imported, written, imported.size - written)
                require(count > 0) { unsupported }
                written += count
            }
            val tail = ByteArray(8192)
            var tailSize = 0
            var allZero = true
            var allErased = true
            while (true) {
                val count = input.read(tail)
                if (count == -1) break
                require(count > 0) { "Could not finish reading the save file" }
                tailSize += count
                require(FIRERED_SAVE_SIZE + tailSize <= MAX_SAVE_INPUT_SIZE) { unsupported }
                for (index in 0 until count) {
                    allZero = allZero && tail[index] == 0.toByte()
                    allErased = allErased && tail[index] == (-1).toByte()
                }
            }
            if (tailSize != 0) {
                require((tailSize == GBA_CLOCK_FOOTER_SIZE || allZero || allErased) &&
                    hasCompleteSaveSlot(imported)) { unsupported }
            }
        }
        return imported
    }

    private fun hasCompleteSaveSlot(bytes: ByteArray): Boolean {
        val data = ByteBuffer.wrap(bytes).order(ByteOrder.LITTLE_ENDIAN)
        return (0..1).any { slot ->
            var sections = 0
            var saveCounter = 0
            for (sector in 0 until SAVE_SECTORS_PER_SLOT) {
                val footer = (slot * SAVE_SECTORS_PER_SLOT + sector + 1) * SAVE_SECTOR_SIZE - 12
                val section = data.getShort(footer).toInt()
                val counter = data.getInt(footer + 8)
                if (section !in 0 until SAVE_SECTORS_PER_SLOT ||
                    data.getInt(footer + 4) != SAVE_SECTOR_SIGNATURE ||
                    (counter and 1) != slot || (sector != 0 && counter != saveCounter)) {
                    return@any false
                }
                saveCounter = counter
                sections = sections or (1 shl section)
            }
            sections == (1 shl SAVE_SECTORS_PER_SLOT) - 1
        }
    }

    private suspend fun persistSave(): Boolean = saveLock.withLock {
        val rom = game ?: return@withLock false
        if (coreFailed) return@withLock false
        try {
            val bytes = session.serializeSRAM()
            if (bytes.isEmpty() || rom != game) return@withLock false
            withContext(Dispatchers.IO) { writeSave(saveFile(rom), bytes) }
            true
        } catch (error: CancellationException) {
            throw error
        } catch (error: Exception) {
            notify(error.message ?: "Could not save")
            false
        }
    }

    private fun importRom(uri: Uri): File {
        val temp = File.createTempFile("rom-", ".tmp", filesDir)
        try {
            val hash = MessageDigest.getInstance("SHA-256")
            checkNotNull(contentResolver.openInputStream(uri)) { "Could not read ROM" }.use { input ->
                temp.outputStream().use { output ->
                    val buffer = ByteArray(64 * 1024)
                    var size = 0
                    while (true) {
                        val count = input.read(buffer)
                        if (count < 0) break
                        size += count
                        require(size <= 32 * 1024 * 1024) { "Select a GBA ROM up to 32 MB" }
                        output.write(buffer, 0, count)
                        hash.update(buffer, 0, count)
                    }
                    require(size >= 192) { "Select a GBA ROM" }
                }
            }
            val digest = hash.digest().joinToString("") { "%02x".format(it.toInt() and 255) }
            val rom = File(filesDir, "$digest.gba")
            if (!rom.exists()) check(temp.renameTo(rom)) { "Could not store ROM" }
            return rom
        } finally {
            temp.delete()
        }
    }

    private fun connectionMenu() {
        val form = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(24), dp(4), dp(24), dp(8))
        }
        fun field(label: String, initial: String, type: Int = InputType.TYPE_CLASS_TEXT): EditText {
            val input = EditText(this).apply {
                inputType = type
                setSingleLine()
                setText(initial)
            }
            form.addView(TextView(this).apply {
                text = label
                setTextColor(ConsoleColors.muted)
                textSize = 12f
                input.id = View.generateViewId()
                labelFor = input.id
            })
            form.addView(input, LinearLayout.LayoutParams(-1, dp(48)))
            return input
        }
        val host = field("Tailscale IPv4", settings.getString("host", "100.70.120.34").orEmpty())
        val port = field("Port", settings.getInt("port", 8765).toString(), InputType.TYPE_CLASS_NUMBER)
        val name = field("Trainer name", settings.getString("name", "").orEmpty())
        val gender = field("Avatar 0 or 1", settings.getInt("gender", 0).toString(), InputType.TYPE_CLASS_NUMBER)
        form.addView(TextView(this).apply { text = netplayStatus() })
        val dialog = AlertDialog.Builder(this)
            .setTitle("Multiplayer").setView(ScrollView(this).apply { addView(form) })
            .setNegativeButton("Close", null)
            .setNeutralButton("Disconnect") { _, _ -> disconnectNetplay() }
            .setPositiveButton("Connect", null).create()
        dialog.setOnShowListener {
            dialog.getButton(AlertDialog.BUTTON_POSITIVE).setOnClickListener {
                val endpoint = host.text.toString().trim()
                val number = port.text.toString().toIntOrNull() ?: 0
                val trainer = name.text.toString().trim()
                val avatar = gender.text.toString().toIntOrNull() ?: -1
                val identity = File(filesDir, "identity.json").absolutePath
                if (!configureNetplay(endpoint, number, trainer, avatar, identity)) {
                    notify("Enter a valid IPv4, port, 1–7 character trainer name and avatar")
                } else {
                    settings.edit().putString("host", endpoint).putInt("port", number)
                        .putString("name", trainer).putInt("gender", avatar).apply()
                    dialog.dismiss()
                }
            }
        }
        dialog.show()
    }

    override fun dispatchKeyEvent(event: KeyEvent): Boolean {
        val controller = event.isFromSource(InputDevice.SOURCE_GAMEPAD) || event.isFromSource(InputDevice.SOURCE_DPAD)
        if (game != null && controller && event.action in KeyEvent.ACTION_DOWN..KeyEvent.ACTION_UP) {
            updateKey(hardwareKeys, touchKeys, event.keyCode, event.action == KeyEvent.ACTION_DOWN)
            return true
        }
        return super.dispatchKeyEvent(event)
    }

    private fun notify(message: String) = Toast.makeText(this, message, Toast.LENGTH_SHORT).show()
}
