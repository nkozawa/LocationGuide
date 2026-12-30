package com.nkozawa.locationguide

import android.animation.ValueAnimator
import android.content.Context
import android.graphics.Canvas
import android.graphics.CornerPathEffect
import android.graphics.Paint
import android.graphics.Path
import android.util.AttributeSet
import android.view.View
import android.view.animation.DecelerateInterpolator
import androidx.core.content.ContextCompat
import kotlin.math.abs
import kotlin.math.min

/**
 * 自車の進行方向を真上 (0°) として、目的の道の駅がある相対方角 (-180..+180°) を
 * 高コントラストな円形矢印バッジで直感的に表示するビュー。
 *
 * - 前方 (|角度| ≤ 45°): エメラルドグリーン (1駅目は塗りつぶし強調)
 * - 左右 (45° < |角度| ≤ 120°): ルートブルー
 * - 後方 (|角度| > 120°): 落ち着いたスレートグレー
 */
class DirectionArrowView @JvmOverloads constructor(
    context: Context,
    attrs: AttributeSet? = null,
    defStyleAttr: Int = 0,
) : View(context, attrs, defStyleAttr) {

    private val density = resources.displayMetrics.density

    private var displayedDeg: Float = 0f
    private var hasAngle: Boolean = false
    private var isPrimary: Boolean = false
    private var zone: Zone = Zone.AHEAD
    private var animator: ValueAnimator? = null

    private enum class Zone { AHEAD, SIDE, BEHIND }

    private val bgPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        style = Paint.Style.FILL
    }

    private val strokePaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        style = Paint.Style.STROKE
        strokeWidth = 1.2f * density
    }

    private val arrowPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        style = Paint.Style.FILL
        pathEffect = CornerPathEffect(1.2f * density)
    }

    private val topTickPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        style = Paint.Style.FILL
    }

    private val arrowPath = Path()

    /**
     * @param relBearingDeg 進行方向基準の相対方角 (-180..+180, 右正 / 左負)。null なら非表示。
     * @param primary 1駅目スポットライト用の高強調スタイルを使うか。
     * @param animate 角度変化を滑らかにアニメーションするか。
     */
    fun setDirection(relBearingDeg: Double?, primary: Boolean, animate: Boolean = true) {
        if (relBearingDeg == null || !relBearingDeg.isFinite()) {
            animator?.cancel()
            hasAngle = false
            visibility = GONE
            return
        }

        val wasHidden = visibility != VISIBLE || !hasAngle
        visibility = VISIBLE
        isPrimary = primary

        val absDeg = abs(relBearingDeg)
        zone = when {
            absDeg <= 45.0 -> Zone.AHEAD
            absDeg <= 120.0 -> Zone.SIDE
            else -> Zone.BEHIND
        }
        applyZoneColors()

        // |角度| <= 5° は直進として真上 (0°) にスナップし、微細なブレを防止
        val target = if (absDeg <= 5.0) 0f else relBearingDeg.toFloat()

        if (wasHidden || !animate) {
            animator?.cancel()
            hasAngle = true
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
            duration = 260L
            interpolator = DecelerateInterpolator()
            addUpdateListener {
                displayedDeg = it.animatedValue as Float
                invalidate()
            }
            start()
        }
    }

    private fun applyZoneColors() {
        when (zone) {
            Zone.AHEAD -> {
                if (isPrimary) {
                    bgPaint.color = ContextCompat.getColor(context, R.color.dir_ahead_primary_bg)
                    strokePaint.color = bgPaint.color
                    arrowPaint.color = ContextCompat.getColor(context, R.color.dir_ahead_primary_fg)
                    topTickPaint.color = 0x66FFFFFF
                } else {
                    bgPaint.color = ContextCompat.getColor(context, R.color.dir_ahead_bg)
                    strokePaint.color = ContextCompat.getColor(context, R.color.dir_ahead_stroke)
                    arrowPaint.color = ContextCompat.getColor(context, R.color.dir_ahead_fg)
                    topTickPaint.color = strokePaint.color
                }
            }
            Zone.SIDE -> {
                if (isPrimary) {
                    bgPaint.color = ContextCompat.getColor(context, R.color.dir_side_primary_bg)
                    strokePaint.color = bgPaint.color
                    arrowPaint.color = ContextCompat.getColor(context, R.color.dir_side_primary_fg)
                    topTickPaint.color = 0x66FFFFFF
                } else {
                    bgPaint.color = ContextCompat.getColor(context, R.color.dir_side_bg)
                    strokePaint.color = ContextCompat.getColor(context, R.color.dir_side_stroke)
                    arrowPaint.color = ContextCompat.getColor(context, R.color.dir_side_fg)
                    topTickPaint.color = strokePaint.color
                }
            }
            Zone.BEHIND -> {
                bgPaint.color = ContextCompat.getColor(context, R.color.dir_behind_bg)
                strokePaint.color = ContextCompat.getColor(context, R.color.dir_behind_stroke)
                arrowPaint.color = ContextCompat.getColor(context, R.color.dir_behind_fg)
                topTickPaint.color = strokePaint.color
            }
        }
    }

    override fun onDetachedFromWindow() {
        animator?.cancel()
        super.onDetachedFromWindow()
    }

    override fun onDraw(canvas: Canvas) {
        super.onDraw(canvas)
        if (!hasAngle) return

        val cx = width / 2f
        val cy = height / 2f
        val radius = min(width, height) / 2f - 1.2f * density
        if (radius <= 0f) return

        // 円形バッジ本体
        canvas.drawCircle(cx, cy, radius, bgPaint)
        canvas.drawCircle(cx, cy, radius, strokePaint)

        // 12時方向の小さな進行基準点 (上が自車の進行方向であることを直感化)
        canvas.drawCircle(cx, cy - radius * 0.84f, 1.3f * density, topTickPaint)

        // 太めで視認性の高い進行矢印 (真上=0°から相対方角へ回転)
        canvas.save()
        canvas.rotate(displayedDeg, cx, cy)

        val tipY = cy - radius * 0.56f
        val headBaseY = cy - radius * 0.02f
        val tailY = cy + radius * 0.50f
        val headHalfW = radius * 0.44f
        val stemHalfW = radius * 0.17f

        arrowPath.reset()
        arrowPath.moveTo(cx, tipY)
        arrowPath.lineTo(cx + headHalfW, headBaseY)
        arrowPath.lineTo(cx + stemHalfW, headBaseY)
        arrowPath.lineTo(cx + stemHalfW, tailY)
        arrowPath.lineTo(cx - stemHalfW, tailY)
        arrowPath.lineTo(cx - stemHalfW, headBaseY)
        arrowPath.lineTo(cx - headHalfW, headBaseY)
        arrowPath.close()

        canvas.drawPath(arrowPath, arrowPaint)
        canvas.restore()
    }
}
