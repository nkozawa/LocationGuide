package com.nkozawa.locationguide

import android.content.Context
import kotlin.math.abs
import kotlin.math.asin
import kotlin.math.atan2
import kotlin.math.cos
import kotlin.math.sin
import kotlin.math.sqrt

/**
 * 道の駅点データ (assets/michinoeki.csv: name,lon,lat) の検索。
 * 生成: tools/export_michinoeki_assets.py (Wikidata CC0, 座標重複排除済み)
 * 最近傍探索 + headingコリードによる「先」フィルタ (docs/route-aware-station-study.md 方法A)。
 */
class StationLookup private constructor(
    private val stations: List<Station>,
) {
    data class Station(val name: String, val lon: Double, val lat: Double)

    data class Candidate(
        val station: Station,
        val distanceKm: Double,
        val forwardKm: Double, // heading方向への射影距離 (負=後方)
        val ahead: Boolean,
        val relBearingDeg: Double?, // heading基準の符号付き相方角 (-180..180, 右正/左負)。heading不可時null
    )

    val count: Int get() = stations.size

    /** 表示モード (ユーザーがバッジタップで手動選択) */
    enum class Mode {
        /** 最寄り距離順 */
        NEAREST,

        /** 進行方向コリード内を進行方向距離順 */
        AHEAD,
    }

    companion object {
        const val CONE_DEG = 45.0   // 「先」コリードの半角
        const val RADIUS_KM = 30.0  // 探索半径 (山間部の空白対策。道の駅は平均間隔が広い)
        const val LIMIT = 3         // 表示駅数

        fun load(context: Context): StationLookup? {
            return runCatching {
                val stations = ArrayList<Station>(1300)
                context.assets.open("michinoeki.csv").bufferedReader().use { br ->
                    var first = true
                    br.forEachLine { line ->
                        if (first) {
                            first = false
                            return@forEachLine
                        }
                        if (line.isBlank()) return@forEachLine
                        val parts = line.split(",")
                        if (parts.size < 3) return@forEachLine
                        val lon = parts[1].trim().toDoubleOrNull() ?: return@forEachLine
                        val lat = parts[2].trim().toDoubleOrNull() ?: return@forEachLine
                        stations.add(Station(parts[0].trim(), lon, lat))
                    }
                }
                StationLookup(stations)
            }.getOrNull()
        }

        private fun haversineKm(
            lat1: Double, lon1: Double, lat2: Double, lon2: Double,
        ): Double {
            val r = 6371.0088
            val dLat = Math.toRadians(lat2 - lat1)
            val dLon = Math.toRadians(lon2 - lon1)
            val a = sin(dLat / 2) * sin(dLat / 2) +
                cos(Math.toRadians(lat1)) * cos(Math.toRadians(lat2)) *
                sin(dLon / 2) * sin(dLon / 2)
            return 2 * r * asin(sqrt(a))
        }

        /** 始点→終点の順方位角 (北=0, 東=90) */
        private fun bearingDeg(
            lat1: Double, lon1: Double, lat2: Double, lon2: Double,
        ): Double {
            val dLon = Math.toRadians(lon2 - lon1)
            val y = sin(dLon) * cos(Math.toRadians(lat2))
            val x = cos(Math.toRadians(lat1)) * sin(Math.toRadians(lat2)) -
                sin(Math.toRadians(lat1)) * cos(Math.toRadians(lat2)) * cos(dLon)
            return (Math.toDegrees(atan2(y, x)) + 360.0) % 360.0
        }

        private fun angleDiffDeg(a: Double, b: Double): Double {
            val d = abs(a - b) % 360.0
            return if (d > 180.0) 360.0 - d else d
        }
    }

    /**
     * @param headingDeg 走行方向 (北=0, 東=90)。AHEADモードではnullだと候補なしになる。
     * @param mode 表示モード (手動選択)。NEAREST=最寄距離順、AHEAD=コリード内を進行方向距離順。
     * 2026-12-24以降は自動フォールバックなし (モードに応じた結果のみ返す。空ならUI側がメッセージ表示)。
     */
    fun query(
        lon: Double,
        lat: Double,
        headingDeg: Double?,
        mode: Mode,
        coneDeg: Double = CONE_DEG,
        radiusKm: Double = RADIUS_KM,
        limit: Int = LIMIT,
    ): List<Candidate> {
        val candidates = ArrayList<Candidate>(32)
        for (s in stations) {
            val d = haversineKm(lat, lon, s.lat, s.lon)
            if (d > radiusKm) continue
            val bearing = bearingDeg(lat, lon, s.lat, s.lon)
            val diff = if (headingDeg != null) {
                angleDiffDeg(bearing, headingDeg)
            } else {
                360.0
            }
            val rel = if (headingDeg != null) {
                // 符号付き相方角 (-180..180): 右が正, 左が負
                ((bearing - headingDeg + 540.0) % 360.0) - 180.0
            } else {
                null
            }
            candidates.add(
                Candidate(
                    station = s,
                    distanceKm = d,
                    forwardKm = d * cos(Math.toRadians(diff)),
                    ahead = headingDeg != null && diff <= coneDeg,
                    relBearingDeg = rel,
                ),
            )
        }
        return when (mode) {
            Mode.AHEAD -> candidates.filter { it.ahead }.sortedBy { it.forwardKm }.take(limit)
            Mode.NEAREST -> candidates.sortedBy { it.distanceKm }.take(limit)
        }
    }
}