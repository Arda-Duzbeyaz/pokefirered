/* SPDX-License-Identifier: GPL-3.0-or-later */
package com.swordfish.libretrodroid

import android.content.Context
import android.content.res.Configuration
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Paint
import android.graphics.Path
import android.graphics.Rect
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.graphics.drawable.StateListDrawable
import android.view.Gravity
import android.view.HapticFeedbackConstants
import android.view.KeyEvent
import android.view.MotionEvent
import android.view.View
import android.view.ViewGroup
import android.widget.TextView
import kotlin.math.abs
import kotlin.math.max
import kotlin.math.min
import kotlin.math.roundToInt

internal object ConsoleColors {
    val paper = Color.rgb(249, 245, 239)
    val ink = Color.rgb(27, 32, 40)
    val muted = Color.rgb(85, 90, 98)
    val boundary = Color.rgb(233, 225, 214)
    val panel = Color.rgb(28, 33, 42)
    val button = Color.rgb(48, 58, 73)
    val litButton = Color.rgb(84, 100, 119)
    val white = Color.rgb(247, 245, 242)
    val accent = Color.rgb(169, 53, 30)
    val orange = Color.rgb(255, 133, 99)
    val orangePressed = Color.rgb(255, 177, 145)
}

internal fun Context.dp(value: Int) = (value * resources.displayMetrics.density).roundToInt()

internal fun shape(fill: Int, radius: Int, stroke: Int? = null) = GradientDrawable().apply {
    setColor(fill)
    cornerRadius = radius.toFloat()
    if (stroke != null) setStroke(1, stroke)
}

private fun keypadBackground(context: Context, fill: Int, active: Int, radius: Int) =
    StateListDrawable().apply {
        addState(intArrayOf(android.R.attr.state_pressed), shape(active, context.dp(radius)))
        addState(intArrayOf(android.R.attr.state_focused), shape(active, context.dp(radius)))
        addState(intArrayOf(), shape(fill, context.dp(radius)))
    }

internal class EmulatorDeck(
    context: Context,
    private val display: View,
    private val status: View,
    private val menu: View,
    onKey: (Int, Boolean) -> Unit
) : ViewGroup(context) {
    private val panel = Paint(Paint.ANTI_ALIAS_FLAG).apply { color = ConsoleColors.panel }
    private val positions = mutableMapOf<View, Rect>()
    private var panelTop = 0
    private val dpad = DirectionPad(context, onKey)
    private val l = GameKey(context, "L", KeyEvent.KEYCODE_BUTTON_L1, onKey)
    private val r = GameKey(context, "R", KeyEvent.KEYCODE_BUTTON_R1, onKey)
    private val b = GameKey(context, "B", KeyEvent.KEYCODE_BUTTON_B, onKey, round = true)
    private val a = GameKey(context, "A", KeyEvent.KEYCODE_BUTTON_A, onKey, round = true)
    private val select = GameKey(context, "Select", KeyEvent.KEYCODE_BUTTON_SELECT, onKey)
    private val start = GameKey(context, "Start", KeyEvent.KEYCODE_BUTTON_START, onKey)
    private val buttons = listOf(l, r, b, a, select, start)

    init {
        setWillNotDraw(false)
        isMotionEventSplittingEnabled = true
        setBackgroundColor(ConsoleColors.paper)
        addView(display)
        addView(dpad)
        buttons.forEach { addView(it) }
        addView(status)
        addView(menu)
    }

    fun release() {
        dpad.release()
        buttons.forEach { it.release() }
    }

    override fun onMeasure(widthMeasureSpec: Int, heightMeasureSpec: Int) {
        val width = MeasureSpec.getSize(widthMeasureSpec)
        val height = MeasureSpec.getSize(heightMeasureSpec)
        setMeasuredDimension(width, height)
        if (resources.configuration.orientation == Configuration.ORIENTATION_LANDSCAPE) {
            arrangeLandscape(width, height)
        } else {
            arrangePortrait(width, height)
        }
        val image = positions.getValue(display)
        dpad.setOverImage(Rect.intersects(image, positions.getValue(dpad)))
        buttons.forEach { it.setOverImage(Rect.intersects(image, positions.getValue(it))) }
        positions.forEach { (view, rect) ->
            view.measure(MeasureSpec.makeMeasureSpec(rect.width(), MeasureSpec.EXACTLY),
                         MeasureSpec.makeMeasureSpec(rect.height(), MeasureSpec.EXACTLY))
        }
    }

    override fun onLayout(changed: Boolean, left: Int, top: Int, right: Int, bottom: Int) {
        positions.forEach { (view, rect) -> view.layout(rect.left, rect.top, rect.right, rect.bottom) }
    }

    override fun onDraw(canvas: Canvas) {
        val radius = context.dp(28).toFloat()
        canvas.drawRoundRect(0f, panelTop.toFloat(), width.toFloat(), height + radius, radius, radius, panel)
    }

    private fun arrangePortrait(width: Int, height: Int) {
        val edge = context.dp(18)
        val panelHeight = min(context.dp(310), height * 50 / 100)
        panelTop = height - panelHeight
        val header = placeHeader(width)
        placeDisplay(0, header, width, panelTop - header)
        val shoulderY = panelTop + context.dp(16)
        val shoulderWidth = min(context.dp(82), width / 4)
        val shoulderHeight = min(context.dp(44), panelHeight / 6)
        place(l, edge, shoulderY, shoulderWidth, shoulderHeight)
        place(r, width - edge - shoulderWidth, shoulderY, shoulderWidth, shoulderHeight)

        val padSize = min(context.dp(150), min(width * 42 / 100, panelHeight * 49 / 100))
        val padY = panelTop + (panelHeight - padSize) / 2 + context.dp(6)
        place(dpad, edge, padY, padSize, padSize)
        val faceSize = min(context.dp(68), min(width / 5, padSize / 2))
        place(a, width - edge - faceSize, padY + padSize / 9, faceSize, faceSize)
        place(b, width - edge - 2 * faceSize - context.dp(9), padY + padSize * 4 / 9, faceSize, faceSize)
        val keyWidth = context.dp(76)
        val gap = context.dp(10)
        val keyHeight = context.dp(42)
        val y = height - keyHeight - context.dp(6)
        place(select, (width - gap) / 2 - keyWidth, y, keyWidth, keyHeight)
        place(start, (width + gap) / 2, y, keyWidth, keyHeight)
    }

    private fun arrangeLandscape(width: Int, height: Int) {
        panelTop = 0
        placeDisplay(0, 0, width, height)
        val header = placeHeader(width)
        val edge = context.dp(8)
        val gutter = positions.getValue(display).left
        val slimKeyWidth = min(context.dp(80), max(context.dp(60), gutter - 2 * edge))
        val slimKeyHeight = min(context.dp(40), height / 7)
        val shoulderY = header + context.dp(5)
        place(l, edge, shoulderY, slimKeyWidth, slimKeyHeight)
        place(r, width - edge - slimKeyWidth, shoulderY, slimKeyWidth, slimKeyHeight)
        val footerY = height - slimKeyHeight - edge
        place(select, edge, footerY, slimKeyWidth, slimKeyHeight)
        place(start, width - edge - slimKeyWidth, footerY, slimKeyWidth, slimKeyHeight)

        val gap = context.dp(7)
        val controlsTop = shoulderY + slimKeyHeight + gap
        val controlsBottom = footerY - gap
        val controlsHeight = (controlsBottom - controlsTop).coerceAtLeast(0)
        val padSize = min(controlsHeight, min(context.dp(132), max(context.dp(106), gutter)))
        place(dpad, edge, controlsBottom - padSize, padSize, padSize)
        val faceSize = min(context.dp(66), ((controlsHeight - gap) / 2).coerceAtLeast(0))
        place(a, width - edge - faceSize, controlsBottom - 2 * faceSize - gap, faceSize, faceSize)
        place(b, width - edge - faceSize - faceSize / 3, controlsBottom - faceSize, faceSize, faceSize)
    }

    private fun placeHeader(width: Int): Int {
        val edge = context.dp(8)
        val menuHeight = context.dp(44)
        val menuWidth = context.dp(66)
        val statusHeight = context.dp(28)
        place(status, edge, edge + (menuHeight - statusHeight) / 2, context.dp(90), statusHeight)
        place(menu, width - edge - menuWidth, edge, menuWidth, menuHeight)
        return menuHeight + 2 * edge
    }

    private fun placeDisplay(left: Int, top: Int, width: Int, height: Int) {
        val pixels = min(width.coerceAtLeast(0) / 3, height.coerceAtLeast(0) / 2)
        val displayWidth = pixels * 3
        val displayHeight = pixels * 2
        place(display, left + (width - displayWidth) / 2, top + (height - displayHeight) / 2,
              displayWidth, displayHeight)
    }

    private fun place(view: View, x: Int, y: Int, w: Int, h: Int) {
        positions.getOrPut(view) { Rect() }.set(x, y, x + w.coerceAtLeast(0), y + h.coerceAtLeast(0))
    }
}

private class GameKey(
    context: Context,
    label: String,
    private val code: Int,
    private val onKey: (Int, Boolean) -> Unit,
    private val round: Boolean = false
) : TextView(context) {
    private var pointer = -1
    private val releasePulse = Runnable { release() }
    private val primary = label == "A"
    private var overImage = false

    init {
        text = label
        gravity = Gravity.CENTER
        setTypeface(Typeface.DEFAULT, Typeface.BOLD)
        textSize = if (round) 25f else 13f
        setTextColor(if (primary) ConsoleColors.ink else ConsoleColors.white)
        updateBackground()
        isFocusable = true
        setOnClickListener {
            press()
            removeCallbacks(releasePulse)
            postDelayed(releasePulse, 85)
        }
    }

    fun setOverImage(overlap: Boolean) {
        if (overlap == overImage) return
        overImage = overlap
        updateBackground()
    }

    private fun updateBackground() {
        val fill = if (primary) ConsoleColors.orange else ConsoleColors.button
        val active = if (primary) ConsoleColors.orangePressed else ConsoleColors.litButton
        val visibleFill = if (overImage) (fill and 0x00ffffff) or 0xb0000000.toInt() else fill
        background = keypadBackground(context, visibleFill, active, if (round) 100 else 18)
    }

    override fun onTouchEvent(event: MotionEvent): Boolean {
        when (event.actionMasked) {
            MotionEvent.ACTION_DOWN -> {
                removeCallbacks(releasePulse)
                pointer = event.getPointerId(0)
                press()
            }
            MotionEvent.ACTION_UP, MotionEvent.ACTION_POINTER_UP ->
                if (event.getPointerId(event.actionIndex) == pointer) release()
            MotionEvent.ACTION_CANCEL -> release()
        }
        return true
    }

    private fun press() {
        if (isPressed) return
        isPressed = true
        onKey(code, true)
        performHapticFeedback(HapticFeedbackConstants.KEYBOARD_TAP)
    }

    fun release() {
        pointer = -1
        removeCallbacks(releasePulse)
        if (!isPressed) return
        isPressed = false
        onKey(code, false)
    }

    override fun getAccessibilityClassName() = "android.widget.Button"
}

private class DirectionPad(
    context: Context,
    private val onKey: (Int, Boolean) -> Unit
) : ViewGroup(context) {
    private val keys = intArrayOf(KeyEvent.KEYCODE_DPAD_UP, KeyEvent.KEYCODE_DPAD_RIGHT,
                                  KeyEvent.KEYCODE_DPAD_DOWN, KeyEvent.KEYCODE_DPAD_LEFT)
    private val labels = arrayOf("Up", "Right", "Down", "Left")
    private val paint = Paint(Paint.ANTI_ALIAS_FLAG)
    private val arrow = Path()
    private val cells = arrayOf(1 to 0, 2 to 1, 1 to 2, 0 to 1)
    private var pointer = -1
    private var directions = 0
    private var overImage = false
    private val releasePulse = Runnable { update(0) }

    init {
        setWillNotDraw(false)
        labels.forEachIndexed { i, label ->
            addView(View(context).apply {
                contentDescription = label
                isFocusable = true
                setOnClickListener {
                    update(1 shl i)
                    removeCallbacks(releasePulse)
                    postDelayed(releasePulse, 85)
                }
            })
        }
    }

    fun setOverImage(overlap: Boolean) {
        if (overlap == overImage) return
        overImage = overlap
        invalidate()
    }

    override fun onMeasure(widthMeasureSpec: Int, heightMeasureSpec: Int) {
        val size = MeasureSpec.getSize(widthMeasureSpec)
        setMeasuredDimension(size, size)
        val cell = MeasureSpec.makeMeasureSpec(size / 3, MeasureSpec.EXACTLY)
        cells.indices.forEach { getChildAt(it).measure(cell, cell) }
    }

    override fun onLayout(changed: Boolean, left: Int, top: Int, right: Int, bottom: Int) {
        cells.forEachIndexed { i, (x, y) ->
            val size = width / 3
            getChildAt(i).layout(x * size, y * size, (x + 1) * size, (y + 1) * size)
        }
    }

    override fun onDraw(canvas: Canvas) {
        val cell = width / 3f
        val radius = context.dp(11).toFloat()
        paint.color = ConsoleColors.button
        if (overImage) paint.alpha = 176
        canvas.drawRoundRect(cell, 0f, cell * 2, height.toFloat(), radius, radius, paint)
        canvas.drawRoundRect(0f, cell, width.toFloat(), cell * 2, radius, radius, paint)

        cells.forEachIndexed { i, (x, y) ->
            val active = directions and (1 shl i) != 0
            if (active) {
                paint.color = ConsoleColors.litButton
                val inset = context.dp(3).toFloat()
                canvas.drawRoundRect(x * cell + inset, y * cell + inset, (x + 1) * cell - inset,
                                     (y + 1) * cell - inset, radius, radius, paint)
            }
            paint.color = if (active) ConsoleColors.orangePressed else ConsoleColors.white
            val centerX = (x + .5f) * cell
            val centerY = (y + .5f) * cell
            val size = cell * .16f
            arrow.reset()
            arrow.moveTo(centerX, centerY - size)
            arrow.lineTo(centerX + size, centerY + size * .65f)
            arrow.lineTo(centerX - size, centerY + size * .65f)
            arrow.close()
            canvas.save()
            canvas.rotate(90f * i, centerX, centerY)
            canvas.drawPath(arrow, paint)
            canvas.restore()
        }
        paint.color = ConsoleColors.panel
        canvas.drawCircle(width / 2f, height / 2f, cell * .19f, paint)
    }

    override fun onInterceptTouchEvent(event: MotionEvent) = true

    override fun onTouchEvent(event: MotionEvent): Boolean {
        when (event.actionMasked) {
            MotionEvent.ACTION_DOWN -> {
                removeCallbacks(releasePulse)
                pointer = event.getPointerId(0)
                update(directionAt(event.getX(0), event.getY(0)))
            }
            MotionEvent.ACTION_MOVE -> {
                val index = event.findPointerIndex(pointer)
                if (index >= 0) update(directionAt(event.getX(index), event.getY(index)))
            }
            MotionEvent.ACTION_UP, MotionEvent.ACTION_POINTER_UP ->
                if (event.getPointerId(event.actionIndex) == pointer) release()
            MotionEvent.ACTION_CANCEL -> release()
        }
        return true
    }

    private fun directionAt(x: Float, y: Float): Int {
        val dx = x - width / 2f
        val dy = y - height / 2f
        val deadZone = width / 9f
        var mask = 0
        if (abs(dx) >= deadZone && abs(dx) >= abs(dy) * .55f) mask = if (dx > 0) 2 else 8
        if (abs(dy) >= deadZone && abs(dy) >= abs(dx) * .55f) mask = mask or (if (dy > 0) 4 else 1)
        return mask
    }

    private fun update(mask: Int) {
        if (mask == directions) return
        val changed = mask xor directions
        for (i in keys.indices) {
            val bit = 1 shl i
            if (changed and bit != 0) onKey(keys[i], mask and bit != 0)
        }
        if (mask and changed != 0) performHapticFeedback(HapticFeedbackConstants.KEYBOARD_TAP)
        directions = mask
        invalidate()
    }

    fun release() {
        pointer = -1
        removeCallbacks(releasePulse)
        update(0)
    }
}
