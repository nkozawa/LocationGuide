package com.nkozawa.locationguide

import android.content.Context
import java.nio.ByteBuffer
import java.nio.ByteOrder
import kotlin.math.cos
import kotlin.math.max

/**
 * 四国道路データ (roads.bin) の点-線分距離マッチング → 現在の道路名。
 * ヒステリシス付き (並行道路・立体交叉での flicker 防止)。
 *
 * バイナリ生成: tools/build_roads_binary.py
 * 形式: "ROAD" | u32 version(1) | u32 roadCount | u32 segmentCount | u32 totalVertices
 *       道路毎: u8 class(0=motorway,1=trunk,2=primary,3=secondary)
 *               u16 refLen | ref(UTF-8) | u16 nameLen | name(UTF-8)
 *               u32 vertexCount | vertex×(i32 lonE5, i32 latE5)
 * 調査・検証: docs/route-aware-station-study.md
 *
 * ヒステリシス状態 (currentRoad) は executor の単一スレッドからのみ触る。
 */
class RoadMatcher private constructor(
    private val roads: List<RoadInfo>,
    private val segCoords: IntArray, // セグメント毎4個: lon1E5, lat1E5, lon2E5, lat2E5
) {
    data class RoadInfo(
        val classCode: Int,
        val ref: String,
        val name: String,
        val segStart: Int,
        val segCount: Int,
        val minLon: Double, val minLat: Double,
        val maxLon: Double, val maxLat: Double,
    )

    data class RoadMatch(
        val roadIndex: Int,
        val classCode: Int,
        val ref: String,
        val name: String,
        val distanceKm: Double,
    ) {
        /** 表示名: nameタグ優先。name無くtrunkでrefのみなら「国道N」 */
        val displayName: String?
            get() = when {
                name.isNotEmpty() -> name
                classCode == CLASS_TRUNK && ref.isNotEmpty() -> {
                    val first = ref.substringBefore(';')
                    if (first.isNotEmpty() && first.all { it.isDigit() }) "国道$first" else null
                }
                else -> null
            }
    }

    val roadCount: Int get() = roads.size

    private var currentRoad = -1
    private var currentDistKm = Double.MAX_VALUE

    /**
     * 現在地 (経度, 緯度) に最も近い道路を返す。閾値外は null。
     * ヒステリシス: 前回道路を保持し、「前回が閾値の1.25倍超」または
     * 「新候補が前回距離の半分未満」のときのみ切替える。
     */
    fun match(lon: Double, lat: Double): RoadMatch? {
        val dLat = THRESHOLD_KM / KM_LAT
        val dLon = THRESHOLD_KM / (KM_LON * cos(Math.toRadians(lat)))
        val cosLat = cos(Math.toRadians(lat))

        var bestIdx = -1
        var bestDist = Double.MAX_VALUE
        for (idx in roads.indices) {
            val r = roads[idx]
            if (lon < r.minLon - dLon || lon > r.maxLon + dLon) continue
            if (lat < r.minLat - dLat || lat > r.maxLat + dLat) continue
            val d = nearestIn(idx, lon, lat, cosLat)
            if (d < bestDist) {
                bestDist = d
                bestIdx = idx
            }
        }

        if (bestIdx < 0) {
            // 閾値内マッチなし: currentが遠すぎるならクリア (Grace: 閾値×1.25までは保持)
            if (currentRoad >= 0 && currentDistKm > THRESHOLD_KM * HYST_DROP) {
                currentRoad = -1
                currentDistKm = Double.MAX_VALUE
            }
            return if (currentRoad >= 0) roadMatch(currentRoad, currentDistKm) else null
        }

        if (currentRoad < 0 || bestIdx == currentRoad) {
            currentRoad = bestIdx
            currentDistKm = bestDist
            return roadMatch(bestIdx, bestDist)
        }

        val dCur = nearestIn(currentRoad, lon, lat, cosLat)
        currentDistKm = dCur
        if (dCur > THRESHOLD_KM * HYST_DROP || bestDist < dCur * HYST_SWITCH) {
            currentRoad = bestIdx
            currentDistKm = bestDist
        }
        return roadMatch(currentRoad, currentDistKm)
    }

    private fun nearestIn(roadIdx: Int, lon: Double, lat: Double, cosLat: Double): Double {
        val r = roads[roadIdx]
        var best = Double.MAX_VALUE
        var k = r.segStart * 4
        val end = k + r.segCount * 4
        while (k < end) {
            val x1 = segCoords[k] / SCALE
            val y1 = segCoords[k + 1] / SCALE
            val x2 = segCoords[k + 2] / SCALE
            val y2 = segCoords[k + 3] / SCALE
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
            k += 4
        }
        return best
    }

    private fun roadMatch(roadIdx: Int, distKm: Double): RoadMatch {
        val r = roads[roadIdx]
        return RoadMatch(roadIdx, r.classCode, r.ref, r.name, distKm)
    }

    companion object {
        const val CLASS_MOTORWAY = 0
        const val CLASS_TRUNK = 1
        private const val SCALE = 1e5 // 量子化: 1e-5度 ≈ 1m
        private const val KM_LAT = 110.574
        private const val KM_LON = 111.320
        private const val THRESHOLD_KM = 0.12  // 120m (簡素化tol≈55m + 余裕)
        private const val HYST_SWITCH = 0.5    // 新道路が現在の半分未満で切替
        private const val HYST_DROP = 1.25     // currentが閾値×1.25超でクリア

        fun load(context: Context, assetName: String = "roads.bin"): RoadMatcher {
            val bytes = context.assets.open(assetName).use { it.readBytes() }
            val buf = ByteBuffer.wrap(bytes).order(ByteOrder.LITTLE_ENDIAN)
            val magic = ByteArray(4)
            buf.get(magic)
            require(String(magic, Charsets.US_ASCII) == "ROAD") {
                "invalid magic: ${String(magic, Charsets.US_ASCII)}"
            }
            val version = buf.int
            require(version == 1) { "unsupported version: $version" }
            val roadCount = buf.int
            val segmentCount = buf.int
            buf.int // totalVertices (検証用。ここでは不使用)

            val roads = ArrayList<RoadInfo>(roadCount)
            val segCoords = IntArray(segmentCount * 4)
            var segPtr = 0
            repeat(roadCount) {
                val classCode = buf.get().toInt() and 0xFF
                val refLen = buf.short.toInt() and 0xFFFF
                val refBytes = ByteArray(refLen)
                buf.get(refBytes)
                val nameLen = buf.short.toInt() and 0xFFFF
                val nameBytes = ByteArray(nameLen)
                buf.get(nameBytes)
                val vcount = buf.int
                val flat = IntArray(vcount * 2)
                // 注意: asIntBuffer().get() は位置が元bufに反映されないため使えない
                repeat(vcount * 2) { i -> flat[i] = buf.int }

                val segStart = segPtr
                val segCount = max(0, vcount - 1)
                var minLon = Double.MAX_VALUE
                var minLat = Double.MAX_VALUE
                var maxLon = -Double.MAX_VALUE
                var maxLat = -Double.MAX_VALUE
                var k = 0
                while (k < flat.size) {
                    val x = flat[k] / SCALE
                    val y = flat[k + 1] / SCALE
                    if (x < minLon) minLon = x
                    if (x > maxLon) maxLon = x
                    if (y < minLat) minLat = y
                    if (y > maxLat) maxLat = y
                    k += 2
                }
                for (i in 0 until segCount) {
                    segCoords[segPtr * 4] = flat[i * 2]
                    segCoords[segPtr * 4 + 1] = flat[i * 2 + 1]
                    segCoords[segPtr * 4 + 2] = flat[i * 2 + 2]
                    segCoords[segPtr * 4 + 3] = flat[i * 2 + 3]
                    segPtr++
                }
                roads.add(
                    RoadInfo(
                        classCode,
                        String(refBytes, Charsets.UTF_8),
                        String(nameBytes, Charsets.UTF_8),
                        segStart, segCount,
                        minLon, minLat, maxLon, maxLat,
                    ),
                )
            }
            require(segPtr == segmentCount) {
                "segment count mismatch: $segPtr != $segmentCount"
            }
            return RoadMatcher(roads, segCoords)
        }
    }
}