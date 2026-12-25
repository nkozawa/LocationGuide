package com.example.locationguide

import android.content.Context
import android.location.Location
import java.util.concurrent.Executors
import java.util.concurrent.atomic.AtomicBoolean

/**
 * 画面回転・昼夜テーマ切替時に大容量アセット (municipalities.bin / roads.bin /
 * michinoeki.csv / geoid.bin) の再読み込みと直近表示状態の喪失を防ぐプロセスメモリキャッシュ。
 *
 * RoadMatcher のヒステリシス状態は単一スレッドの executor からのみアクセスする。
 */
object LocationGuideCache {

    enum class LoadState { IDLE, LOADING, LOADED, FAILED }

    val executor = Executors.newSingleThreadExecutor()

    private val loadStarted = AtomicBoolean(false)

    @Volatile var municipalityState = LoadState.IDLE
    @Volatile var municipalityLookup: MunicipalityLookup? = null

    @Volatile var stationState = LoadState.IDLE
    @Volatile var stationLookup: StationLookup? = null

    @Volatile var roadState = LoadState.IDLE
    @Volatile var roadMatcher: RoadMatcher? = null

    @Volatile var geoidState = LoadState.IDLE
    @Volatile var geoidLookup: GeoidLookup? = null

    @Volatile var onMunicipalityReady: (() -> Unit)? = null
    @Volatile var onStationReady: (() -> Unit)? = null
    @Volatile var onRoadReady: (() -> Unit)? = null
    @Volatile var onGeoidReady: (() -> Unit)? = null

    // 直近の表示状態 (メインスレッドで読み書き)
    var lastLocation: Location? = null
    var lastHeading: Double? = null
    val headingHistory = ArrayDeque<Double>()
    var headingStale = false // 前回の信頼フィックス以降に非信頼フィックスがあったか (走行再開時の履歴再構築用)
    val altitudeHistory = ArrayDeque<Double>() // 直近5信頼フィックスの生楕体高 (標高平滑化用)
    var lastAltitudeSmoothed: Double? = null // altitudeHistory の移動平均 (生楕体高, メインスレッド)
    var lastAltitudeShownM: Double? = null // 直前に表示した標高 (海抜, 1mデッドバンド用, メインスレッド)
    var lastMunicipality: MunicipalityLookup.Result? = null
    var lastRoadMatch: RoadMatcher.RoadMatch? = null
    var lastStations: List<StationLookup.Candidate>? = null
    var stationModeAhead = false // 道の駅表示モード (true=進行方向, false=最寄り)。バッジタップで手動切替

    fun ensureLoaded(context: Context) {
        if (!loadStarted.compareAndSet(false, true)) return
        val appContext = context.applicationContext

        municipalityState = LoadState.LOADING
        stationState = LoadState.LOADING
        roadState = LoadState.LOADING
        geoidState = LoadState.LOADING

        executor.execute {
            val loaded = runCatching { MunicipalityLookup.load(appContext) }
                .onFailure { android.util.Log.e("LocationGuide", "municipality load failed", it) }
                .getOrNull()
            municipalityLookup = loaded
            municipalityState = if (loaded != null) LoadState.LOADED else LoadState.FAILED
            onMunicipalityReady?.invoke()
        }

        executor.execute {
            val loaded = runCatching { StationLookup.load(appContext) }
                .onFailure { android.util.Log.e("LocationGuide", "station load failed", it) }
                .getOrNull()
            stationLookup = loaded
            stationState = if (loaded != null) LoadState.LOADED else LoadState.FAILED
            onStationReady?.invoke()
        }

        executor.execute {
            val loaded = runCatching { RoadMatcher.load(appContext) }
                .onFailure { android.util.Log.e("LocationGuide", "road load failed", it) }
                .getOrNull()
            roadMatcher = loaded
            roadState = if (loaded != null) LoadState.LOADED else LoadState.FAILED
            onRoadReady?.invoke()
        }

        executor.execute {
            val loaded = runCatching { GeoidLookup.load(appContext) }
                .onFailure { android.util.Log.e("LocationGuide", "geoid load failed", it) }
                .getOrNull()
            geoidLookup = loaded
            geoidState = if (loaded != null) LoadState.LOADED else LoadState.FAILED
            onGeoidReady?.invoke()
        }
    }
}
