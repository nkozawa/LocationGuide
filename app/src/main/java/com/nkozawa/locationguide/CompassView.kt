package com.nkozawa.locationguide

import android.animation.ValueAnimator
import android.content.Context
import android.graphics.Canvas
import android.graphics.Paint
import android.graphics.Path
import android.util.AttributeSet
import android.view.View
import android.view.animation.DecelerateInterpolator
import androidx.core.content.ContextCompat
import kotlin.math.cos
import kotlin.math.min
import kotlin.math.sin

/**
 * 走行方向 (北=0°, 時計回り) を滑らかに描画する軽量コンパスビュー。
 * heading == null (停止・低精度時) はニュートラル表示。
 */
class CompassView @JvmOverloads constructor(
    context: Context,
    attrs: AttributeSet? = null,
    defStyleAttr: Int = 0,
) : View(context, attrs, defStyleAttr) {

    private var displayedDeg: Float = 0f
    private var hasHeading: Boolean = false
    private var animator: ValueAnimator? = null

    private val density = resources.displayMetrics.density

    private val bgPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        style = Paint.Style.FILL
        color = ContextCompat.getColor(context, R.color.compass_ring_bg)
    }

    private val ringPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        style = Paint.Style.STROKE
        strokeWidth = 1.5f * density
        color = ContextCompat.getColor(context, R.color.compass_ring_stroke)
    }

    private val tickPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        style = Paint.Style.STROKE
        strokeWidth = 1.4f * density
        strokeCap = Paint.Cap.ROUND
        color = ContextCompat.getColor(context, R.color.compass_tick)
    }

    private val northPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        style = Paint.Style.FILL
        color = ContextCompat.getColor(context, R.color.compass_north)
    }

    private val pointerPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        style = Paint.Style.FILL
        color = ContextCompat.getColor(context, R.color.compass_pointer)
    }

    private val inactivePaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        style = Paint.Style.STROKE
        strokeWidth = 2f * density
        color = ContextCompat.getColor(context, R.color.compass_pointer_inactive)
    }

    private val arrowPath = Path()

    fun setHeading(headingDeg: Double?, animate: Boolean = true) {
        if (headingDeg == null || !headingDeg.isFinite()) {
            animator?.cancel()
            hasHeading = false
            invalidate()
            return
        }

        val target = ((headingDeg % 360.0) + 360.0).toFloat() % 360f
        if (!hasHeading || !animate) {
            animator?.cancel()
            hasHeading = true
            displayedDeg = target
            invalidate()
            return
        }

        val start = displayedDeg
        var delta = (target - start) % 360f
        if (delta > 180f) delta -= 360f
        if (delta < -180f) delta += 360f

        animator?.cancel()
        animator = ValueAnimator.ofFloat(start, start + delta).apply {
            duration = 280L
            interpolator = DecelerateInterpolator()
            addUpdateListener {
                displayedDeg = ((it.animatedValue as Float) % 360f + 360f) % 360f
                invalidate()
            }
            start()
        }
    }

    override fun onDetachedFromWindow() {
        animator?.cancel()
        super.onDetachedFromWindow()
    }

    override fun onDraw(canvas: Canvas) {
        super.onDraw(canvas)
        val cx = width / 2f
        val cy = height / 2f
        val radius = min(width, height) / 2f - 2f * density
        if (radius <= 0f) return

        // 外枠リング
        canvas.drawCircle(cx, cy, radius, bgPaint)
        canvas.drawCircle(cx, cy, radius, ringPaint)

        // 8方向目盛り (北は赤い三角形マーカー)
        for (i in 0 until 8) {
            if (i == 0) continue
            val rad = Math.toRadians((i * 45 - 90).toDouble())
            val inner = radius * if (i % 2 == 0) 0.78f else 0.85f
            val outer = radius * 0.93f
            canvas.drawLine(
                cx + (cos(rad) * inner).toFloat(),
                cy + (sin(rad) * inner).toFloat(),
                cx + (cos(rad) * outer).toFloat(),
                cy + (sin(rad) * outer).toFloat(),
                tickPaint,
            )
        }

        // 北 (N) マーカー
        val northY = cy - radius * 0.86f
        val dotR = 2.4f * density
        canvas.drawCircle(cx, northY, dotR, northPaint)

        if (!hasHeading) {
            // 停止中: 静かなニュートラル円
            canvas.drawCircle(cx, cy, radius * 0.24f, inactivePaint)
            return
        }

        // 進行方向ポインタ (ナビゲーション矢印)
        canvas.save()
        canvas.rotate(displayedDeg, cx, cy)

        val tipY = cy - radius * 0.56f
        val wingY = cy + radius * 0.42f
        val notchY = cy + radius * 0.18f
        val halfW = radius * 0.34f

        arrowPath.reset()
        arrowPath.moveTo(cx, tipY)
        arrowPath.lineTo(cx + halfW, wingY)
        arrowPath.lineTo(cx, notchY)
        arrowPath.lineTo(cx - halfW, wingY)
        arrowPath.close()
        canvas.drawPath(arrowPath, pointerPaint)

        canvas.restore()
    }
}
