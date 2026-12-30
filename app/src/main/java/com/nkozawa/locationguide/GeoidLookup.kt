package com.nkozawa.locationguide

import android.content.Context
import java.nio.ByteBuffer
import java.nio.ByteOrder

/**
 * EGM2008 (GeographicLib egm2008-5 grid, WGS84楕円体基準) のジオイド高 N 引き。
 * GPS楕体高 (Location.getAltitude = WGS84楕円体面からの高さ) を正高度 (海抜) に
 * 換算するために使う: 海抜標高 = 楕体高 − N
 *
 * バイナリ生成: tools/build_geoid_egm.py
 * 形式 (リトルエンディアン):
 *   "GEOI" | u32 version(1) | u32 width(列/経度) | u32 height(行/緯度)
 *   | f64 lonMin | f64 latMin | f64 dLon | f64 dLat
 *   | i16 ジオイド高(cm) [height][width] row-major
 *     (row0=latMin=南, col0=lonMin=西; nodata=-32768)
 * 出典・ライセンス: assets/credits.txt (EGM2008 public domain + GeographicLib MIT)
 * 注: 2026-12-24 に GSI「日本のジオイド2011」から置換 (測量法申請不要化)。
 *
 * リサンプル+量子化による誤差 ~0.5m 未満 (表示は1m単位)。補間方式是二線形補間。
 */
class GeoidLookup private constructor(
    private val heightsCm: ShortArray,
    private val width: Int,
    private val height: Int,
    private val lonMin: Double,
    private val latMin: Double,
    private val dLon: Double,
    private val dLat: Double,
) {
    /**
     * (経度, 緯度) におけるジオイド高 N (メートル)。
     * 範囲外またはノータデータ corners の場合は null (呼び出し側は非補正値にフォールバック)。
     */
    fun geoidHeight(lon: Double, lat: Double): Double? {
        if (lon < lonMin || lon > lonMin + dLon * (width - 1)) return null
        if (lat < latMin || lat > latMin + dLat * (height - 1)) return null
        val fx = (lon - lonMin) / dLon
        val fy = (lat - latMin) / dLat
        val ix = fx.toInt().coerceAtMost(width - 2)
        val iy = fy.toInt().coerceAtMost(height - 2)
        val x = fx - ix
        val y = fy - iy
        val q00 = heightsCm[iy * width + ix]
        val q01 = heightsCm[iy * width + ix + 1]
        val q10 = heightsCm[(iy + 1) * width + ix]
        val q11 = heightsCm[(iy + 1) * width + ix + 1]
        if (q00 == NODATA || q01 == NODATA || q10 == NODATA || q11 == NODATA) {
            return null
        }
        val cm = q00 * (1 - x) * (1 - y) + q01 * x * (1 - y) +
            q10 * (1 - x) * y + q11 * x * y
        return cm / 100.0
    }

    companion object {
        private const val NODATA: Short = Short.MIN_VALUE

        fun load(context: Context, assetName: String = "geoid.bin"): GeoidLookup {
            val bytes = context.assets.open(assetName).use { it.readBytes() }
            val buf = ByteBuffer.wrap(bytes).order(ByteOrder.LITTLE_ENDIAN)
            val magic = ByteArray(4)
            buf.get(magic)
            require(String(magic, Charsets.US_ASCII) == "GEOI") {
                "invalid magic: ${String(magic, Charsets.US_ASCII)}"
            }
            val version = buf.int
            require(version == 1) { "unsupported version: $version" }
            val width = buf.int
            val height = buf.int
            val lonMin = buf.double
            val latMin = buf.double
            val dLon = buf.double
            val dLat = buf.double
            val n = width * height
            val heights = ShortArray(n)
            for (i in 0 until n) heights[i] = buf.short
            return GeoidLookup(heights, width, height, lonMin, latMin, dLon, dLat)
        }
    }
}
