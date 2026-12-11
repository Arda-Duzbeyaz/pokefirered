/*
 * Based on LibretroDroid's sample application.
 * Copyright (C) 2022 Filippo Scognamiglio
 * SPDX-License-Identifier: GPL-3.0-or-later
 */
package com.swordfish.libretrodroid

import android.net.Uri
import android.os.Bundle
import android.util.AtomicFile
import android.view.Gravity
import android.view.KeyEvent
import android.view.MotionEvent
import android.view.SurfaceView
import android.widget.Button
import android.widget.EditText
import android.widget.FrameLayout
import android.widget.LinearLayout
import android.widget.TextView
import android.widget.Toast
import androidx.activity.result.contract.ActivityResultContracts
import androidx.appcompat.app.AlertDialog
import androidx.appcompat.app.AppCompatActivity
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

class SampleActivity : AppCompatActivity() {
    private val session = LibretroDroidSession
    private val settings by lazy { getSharedPreferences("firered", MODE_PRIVATE) }
    private val saveLock = Mutex()
    private lateinit var surface: SurfaceView
    private lateinit var screen: FrameLayout
    private lateinit var status: TextView
    private var game: File? = null
    private var autoSave: Job? = null
    private var swapping = false
    private var coreFailed = false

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

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        System.loadLibrary("libretrodroid")
        val root = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL }
        val toolbar = LinearLayout(this)
        toolbar.addView(button("Open ROM") { if (!swapping) picker.launch(arrayOf("*/*")) })
        toolbar.addView(button("Multiplayer") { connectionMenu() })
        toolbar.addView(button("Save") {
            if (!swapping) lifecycleScope.launch { if (persistSave()) notify("In-game save copied to storage") }
        })
        status = TextView(this).apply { text = "Open a FireRed multiplayer ROM" }
        val saveRow = LinearLayout(this).apply {
            gravity = Gravity.CENTER_VERTICAL
            addView(status, LinearLayout.LayoutParams(0, -2, 1f))
            addView(button("Import Save") {
                if (game == null) notify("Open the patched FireRed ROM first")
                else if (!swapping) savePicker.launch(arrayOf("*/*"))
            })
        }
        screen = FrameLayout(this)
        surface = SurfaceView(this).apply { keepScreenOn = true }
        screen.addView(surface, FrameLayout.LayoutParams(-1, -1, Gravity.CENTER))
        root.addView(toolbar)
        root.addView(saveRow)
        root.addView(screen, LinearLayout.LayoutParams(-1, 0, 1f))
        root.addView(controlRow("↑" to KeyEvent.KEYCODE_DPAD_UP, "A" to KeyEvent.KEYCODE_BUTTON_A,
                                "B" to KeyEvent.KEYCODE_BUTTON_B))
        root.addView(controlRow("←" to KeyEvent.KEYCODE_DPAD_LEFT, "↓" to KeyEvent.KEYCODE_DPAD_DOWN,
                                "→" to KeyEvent.KEYCODE_DPAD_RIGHT))
        root.addView(controlRow("L" to KeyEvent.KEYCODE_BUTTON_L1, "Select" to KeyEvent.KEYCODE_BUTTON_SELECT,
                                "Start" to KeyEvent.KEYCODE_BUTTON_START, "R" to KeyEvent.KEYCODE_BUTTON_R1))
        setContentView(root)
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
        if (game != null) session.start()
        autoSave = lifecycleScope.launch {
            var seconds = 0
            while (true) {
                status.text = if (game == null) "Open a FireRed multiplayer ROM" else netplayStatus()
                if (++seconds % 5 == 0 && !swapping && !coreFailed) persistSave()
                delay(1000)
            }
        }
    }

    override fun onPause() {
        autoSave?.cancel()
        if (game != null && !swapping && !coreFailed) lifecycleScope.launch { persistSave() }
        if (game != null) session.stop()
        suspendNetplay()
        super.onPause()
    }

    override fun onDestroy() {
        closeGame()
        disconnectNetplay()
        super.onDestroy()
    }

    private fun button(label: String, action: () -> Unit) =
        Button(this).apply { text = label; setOnClickListener { action() } }

    private fun controlRow(vararg keys: Pair<String, Int>) = LinearLayout(this).apply {
        gravity = Gravity.CENTER
        for ((label, code) in keys) {
            val key = Button(this@SampleActivity).apply { text = label }
            key.setOnTouchListener { _, event ->
                if (game != null) when (event.actionMasked) {
                    MotionEvent.ACTION_DOWN -> session.sendKeyEvent(KeyEvent.ACTION_DOWN, code)
                    MotionEvent.ACTION_UP, MotionEvent.ACTION_CANCEL -> session.sendKeyEvent(KeyEvent.ACTION_UP, code)
                }
                false
            }
            addView(key)
        }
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
        session.attach(surface)
        if (lifecycle.currentState.isAtLeast(Lifecycle.State.RESUMED)) session.start()
    }

    private fun closeGame() {
        if (game == null) return
        session.detach()
        session.destroy()
        game = null
    }

    private fun saveFile(rom: File) = AtomicFile(File(filesDir, rom.nameWithoutExtension + ".sav"))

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
        val form = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL; setPadding(32, 0, 32, 0) }
        fun field(label: String, initial: String) = EditText(this).apply {
            hint = label
            setSingleLine()
            setText(initial)
            form.addView(this)
        }
        val host = field("Tailscale IPv4", settings.getString("host", "100.70.120.34").orEmpty())
        val port = field("Port", settings.getInt("port", 8765).toString())
        val name = field("Trainer name", settings.getString("name", "").orEmpty())
        val gender = field("Avatar 0 or 1", settings.getInt("gender", 0).toString())
        form.addView(TextView(this).apply { text = netplayStatus() })
        val dialog = AlertDialog.Builder(this)
            .setTitle("Multiplayer").setView(form)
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
        if (game != null && event.source and android.view.InputDevice.SOURCE_GAMEPAD == android.view.InputDevice.SOURCE_GAMEPAD) {
            session.sendKeyEvent(event.action, event.keyCode)
            return true
        }
        return super.dispatchKeyEvent(event)
    }

    private fun notify(message: String) = Toast.makeText(this, message, Toast.LENGTH_SHORT).show()
}
