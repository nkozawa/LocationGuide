package com.example.locationguide

import android.content.Context
import java.nio.ByteBuffer
import java.nio.ByteOrder
import kotlin.math.cos

/**
 * 国土数値情報「行政区域」(N03) の軽量バイナリ (municipalities.bin) からの市町村判定。
 * bboxフィルタ → レイキャスティング point-in-polygon → パッチ表 (既知データ欠損)
 * → 近傍フォールバック (境界からNEAR_MARGIN_KM以内なら最寄りを「近似」として返す)。
 *
 * バイナリ生成: tools/build_national_binary.py
 * 形式: "MUN1" | u32 muniCount | u32 patchCount | u32 totalVertices
 *       市町村毎: i32 code | u16 nameLen | name(UTF-8) | u32 polyCount
 *                 polygon毎: u16 ringCount | ring毎: u32 vertexCount | vertex×(i32 lonE5, i32 latE5)
 *       パッチ: i32 minLonE5, minLatE5, maxLonE5, maxLatE5, i32 code
 * 調査・検証: docs/offline-municipality-study.md
 */
class MunicipalityLookup private constructor(
    private val entries: List<Entry>,
    private val namesByCode: Map<String, String>,
    private val patches: List<GapPatch>,
) {

    data class Entry(
        val code: String,
        val minLon: Double, val minLat: Double,
        val maxLon: Double, val maxLat: Double,
        val polygons: List<List<IntArray>>, // polygon = [outerRing, hole1, ...], ring = [lonE5, latE5, ...] 交互
    )

    data class Result(val code: String?, val name: String?, val exact: Boolean)

    data class GapPatch(
        val minLon: Double, val minLat: Double,
        val maxLon: Double, val maxLat: Double,
        val code: String,
    )

    val municipalityCount: Int get() = namesByCode.size

    fun lookup(lon: Double, lat: Double): Result {
        for (e in entries) {
            if (lon < e.minLon || lon > e.maxLon || lat < e.minLat || lat > e.maxLat) continue
            for (poly in e.polygons) {
                if (pointInRing(lon, lat, poly[0]) && poly.drop(1).none { pointInRing(lon, lat, it) }) {
                    return Result(e.code, namesByCode[e.code], true)
                }
            }
        }
        for (g in patches) {
            if (lon >= g.minLon && lon <= g.maxLon && lat >= g.minLat && lat <= g.maxLat) {
                return Result(g.code, namesByCode[g.code] ?: g.code, false)
            }
        }
        return nearestWithinMargin(lon, lat)
    }

    /**
     * 近傍フォールバック (2026-12-28): ポリゴン外でも境界からNEAR_MARGIN_KM以内なら
     * 最寄りの市町村を近似結果として返す ("近似"バッジ表示)。
     * 理由: 半島の先端など隣接市町村が無い (海側) 海辺の道路で、ポリゴンの沿岸簡素化
     * とGPS誤差により時々「データ範囲外」になる事象への余裕。
     */
    private fun nearestWithinMargin(lon: Double, lat: Double): Result {
        val dLat = NEAR_MARGIN_KM / KM_LAT
        val dLon = NEAR_MARGIN_KM / (KM_LON * cos(Math.toRadians(lat)))
        val cosLat = cos(Math.toRadians(lat))
        var bestCode: String? = null
        var bestDist = Double.MAX_VALUE
        for (e in entries) {
            if (lon < e.minLon - dLon || lon > e.maxLon + dLon ||
                lat < e.minLat - dLat || lat > e.maxLat + dLat) continue
            for (poly in e.polygons) {
                for (ring in poly) {
                    val d = distanceToRing(lon, lat, ring, cosLat)
                    if (d < bestDist) {
                        bestDist = d
                        bestCode = e.code
                    }
                }
            }
        }
        if (bestCode != null && bestDist <= NEAR_MARGIN_KM) {
            return Result(bestCode, namesByCode[bestCode], false)
        }
        return Result(null, null, false)
    }

    /** 点-polyline最小距離 (km)。座標はequirectangular近似 (RoadMatcherと同じ式)。 */
    private fun distanceToRing(lon: Double, lat: Double, ring: IntArray, cosLat: Double): Double {
        val n = ring.size / 2
        var best = Double.MAX_VALUE
        var i = 0
        while (i < n - 1) {
            val x1 = ring[2 * i] / SCALE; val y1 = ring[2 * i + 1] / SCALE
            val x2 = ring[2 * (i + 1)] / SCALE; val y2 = ring[2 * (i + 1) + 1] / SCALE
            val ax = (x1 - lon) * KM_LON * cosLat
            val ay = (y1 - lat) * KM_LAT
            val bx = (x2 - lon) * KM_LON * cosLat
            val by = (y2 - lat) * KM_LAT
            val dx = bx - ax
            val dy = by - ay
            val d = if (dx == 0.0 && dy == 0.0) {
                Math.hypot(ax, ay)
            } else {
                var t = -(ax * dx + ay * dy) / (dx * dx + dy * dy)
                if (t < 0.0) t = 0.0
                if (t > 1.0) t = 1.0
                Math.hypot(ax + t * dx, ay + t * dy)
            }
            if (d < best) best = d
            i++
        }
        return best
    }

    private fun pointInRing(lon: Double, lat: Double, ring: IntArray): Boolean {
        var inside = false
        val n = ring.size / 2
        var i = 0
        while (i < n - 1) {
            val x1 = ring[2 * i] / SCALE; val y1 = ring[2 * i + 1] / SCALE
            val x2 = ring[2 * (i + 1)] / SCALE; val y2 = ring[2 * (i + 1) + 1] / SCALE
            if ((y1 > lat) != (y2 > lat)) {
                val xCross = x1 + (lat - y1) * (x2 - x1) / (y2 - y1)
                if (lon < xCross) inside = !inside
            }
            i++
        }
        return inside
    }

    companion object {
        private const val SCALE = 1e5 // 量子化: 1e-5度 ≈ 1m
        private const val MAGIC = "MUN1"
        private const val NEAR_MARGIN_KM = 0.5 // 近傍フォールバック余裕 (沿岸簡素化+GPS誤差)
        private const val KM_LAT = 110.574
        private const val KM_LON = 111.320

        fun load(context: Context, assetName: String = "municipalities.bin"): MunicipalityLookup {
            val bytes = context.assets.open(assetName).use { it.readBytes() }
            val buf = ByteBuffer.wrap(bytes).order(ByteOrder.LITTLE_ENDIAN)
            val magic = ByteArray(4)
            buf.get(magic)
            require(String(magic, Charsets.US_ASCII) == MAGIC) { "invalid magic: ${String(magic)}" }
            val muniCount = buf.int
            val patchCount = buf.int
            buf.int // totalVertices (検証用。ここでは不使用)

            val names = HashMap<String, String>(muniCount)
            val entries = ArrayList<Entry>(muniCount)
            repeat(muniCount) {
                val code = buf.int.toString().padStart(5, '0')
                val nameLen = buf.short.toInt() and 0xFFFF
                val nameBytes = ByteArray(nameLen)
                buf.get(nameBytes)
                val name = String(nameBytes, Charsets.UTF_8)
                names[code] = name
                val polyCount = buf.int
                val polygons = ArrayList<List<IntArray>>(polyCount)
                var minLon = Double.MAX_VALUE; var minLat = Double.MAX_VALUE
                var maxLon = -Double.MAX_VALUE; var maxLat = -Double.MAX_VALUE
                repeat(polyCount) {
                    val ringCount = buf.short.toInt() and 0xFFFF
                    val rings = ArrayList<IntArray>(ringCount)
                    repeat(ringCount) {
                        val vcount = buf.int
                        val flat = IntArray(vcount * 2)
                        // 注意: asIntBuffer().get() は位置が元bufに反映されないため使えない
                        repeat(vcount * 2) { i -> flat[i] = buf.int }
                        rings.add(flat)
                        var k = 0
                        while (k < flat.size) {
                            val x = flat[k] / SCALE; val y = flat[k + 1] / SCALE
                            if (x < minLon) minLon = x
                            if (x > maxLon) maxLon = x
                            if (y < minLat) minLat = y
                            if (y > maxLat) maxLat = y
                            k += 2
                        }
                    }
                    polygons.add(rings)
                }
                entries.add(Entry(code, minLon, minLat, maxLon, maxLat, polygons))
            }

            val patches = ArrayList<GapPatch>(patchCount)
            repeat(patchCount) {
                patches.add(
                    GapPatch(
                        buf.int / SCALE, buf.int / SCALE, buf.int / SCALE, buf.int / SCALE,
                        buf.int.toString().padStart(5, '0'),
                    )
                )
            }
            return MunicipalityLookup(entries, names, patches)
        }
    }
}
