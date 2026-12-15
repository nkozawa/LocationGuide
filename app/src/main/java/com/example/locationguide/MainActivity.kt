package com.example.locationguide

import android.Manifest
import android.annotation.SuppressLint
import android.content.Intent
import android.content.pm.PackageManager
import android.location.Location
import android.location.LocationListener
import android.location.LocationManager
import android.os.Bundle
import android.provider.Settings
import android.view.View
import android.view.WindowManager
import android.widget.Button
import android.widget.TextView
import androidx.activity.result.contract.ActivityResultContracts
import androidx.appcompat.app.AppCompatActivity
import androidx.core.content.ContextCompat
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale
import java.util.concurrent.Executors
import kotlin.math.atan2
import kotlin.math.cos
import kotlin.math.sin

class MainActivity : AppCompatActivity() {

    private lateinit var locationManager: LocationManager
    private lateinit var statusView: TextView
    private lateinit var municipalityView: TextView
    private lateinit var roadView: TextView
    private lateinit var driveView: TextView
    private lateinit var stationModeView: TextView
    private lateinit var station1View: TextView
    private lateinit var station23View: TextView
    private lateinit var gpsView: TextView
    private lateinit var settingsButton: Button

    private val executor = Executors.newSingleThreadExecutor()

    @Volatile
    private var lookup: MunicipalityLookup? = null

    @Volatile
    private var stationLookup: StationLookup? = null

    @Volatile
    private var roadMatcher: RoadMatcher? = null

    @Volatile
    private var lastLocation: Location? = null

    @Volatile
    private var lastHeading: Double? = null

    // heading平滑化用の直近信頼フィックス (GPSリスナー=メインスレッド専用)
    private val headingHistory = ArrayDeque<Double>()

    private val timeFormat = SimpleDateFormat("HH:mm:ss", Locale.getDefault())

    private val permissionLauncher =
        registerForActivityResult(ActivityResultContracts.RequestMultiplePermissions()) { grants ->
            if (grants.values.any { it }) {
                startListening()
            } else {
                statusView.setText(R.string.permission_denied)
            }
        }

    private val gpsListener = LocationListener { location -> onLocationFix(location) }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContentView(R.layout.activity_main)
        // 走行中表示: アプリが表示されている間だけ画面を常時オンにする (許可不要)
        window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
        statusView = findViewById(R.id.statusText)
        municipalityView = findViewById(R.id.municipalityText)
        roadView = findViewById(R.id.roadText)
        driveView = findViewById(R.id.driveText)
        stationModeView = findViewById(R.id.stationModeText)
        station1View = findViewById(R.id.station1Text)
        station23View = findViewById(R.id.station23Text)
        gpsView = findViewById(R.id.gpsText)
        settingsButton = findViewById(R.id.btnSettings)
        locationManager = getSystemService(LocationManager::class.java)

        settingsButton.setOnClickListener {
            startActivity(Intent(Settings.ACTION_LOCATION_SOURCE_SETTINGS))
        }

        executor.execute {
            val loaded = runCatching { MunicipalityLookup.load(this) }
                .onFailure { android.util.Log.e("LocationGuide", "municipality load failed", it) }
                .getOrNull()
            lookup = loaded
            runOnUiThread {
                if (loaded != null) {
                    municipalityView.text =
                        getString(R.string.municipality_loaded, loaded.municipalityCount)
                    // 読み込み完了前に取得済みの位置があれば市町村判定を実行
                    lastLocation?.let { updateMunicipality(it) }
                } else {
                    municipalityView.setText(R.string.municipality_load_failed)
                }
            }
        }

        executor.execute {
            val stations = runCatching { StationLookup.load(this) }
                .onFailure { android.util.Log.e("LocationGuide", "station load failed", it) }
                .getOrNull()
            stationLookup = stations
            runOnUiThread {
                if (stations != null) {
                    station1View.text =
                        getString(R.string.station_loaded, stations.count)
                    lastLocation?.let { updateStations(it, lastHeading) }
                } else {
                    station1View.setText(R.string.station_load_failed)
                }
            }
        }

        executor.execute {
            val matcher = runCatching { RoadMatcher.load(this) }
                .onFailure { android.util.Log.e("LocationGuide", "road load failed", it) }
                .getOrNull()
            roadMatcher = matcher
            if (matcher != null) {
                runOnUiThread { lastLocation?.let { updateRoads(it) } }
            }
            // 読み込み失敗時はroadTextをgoneのまま (道路名は補助情報のため黙って降级)
        }

        requestLocationPermissionIfNeeded()
    }

    private fun requestLocationPermissionIfNeeded() {
        val perms = arrayOf(
            Manifest.permission.ACCESS_FINE_LOCATION,
            Manifest.permission.ACCESS_COARSE_LOCATION,
        )
        val granted = perms.all {
            ContextCompat.checkSelfPermission(this, it) == PackageManager.PERMISSION_GRANTED
        }
        if (granted) {
            startListening()
        } else {
            permissionLauncher.launch(perms)
        }
    }

    @SuppressLint("MissingPermission")
    private fun startListening() {
        val providers = buildList {
            if (locationManager.isProviderEnabled(LocationManager.GPS_PROVIDER)) {
                add(LocationManager.GPS_PROVIDER)
            }
            if (locationManager.isProviderEnabled(LocationManager.NETWORK_PROVIDER)) {
                add(LocationManager.NETWORK_PROVIDER)
            }
        }

        if (providers.isEmpty()) {
            statusView.setText(R.string.gps_disabled)
            settingsButton.visibility = Button.VISIBLE
            return
        }

        settingsButton.visibility = Button.GONE
        statusView.text = getString(R.string.provider_list, providers.joinToString())

        for (provider in providers) {
            runCatching {
                locationManager.requestLocationUpdates(provider, 1000L, 0f, gpsListener)
            }
            val lastKnown = runCatching { locationManager.getLastKnownLocation(provider) }.getOrNull()
            if (lastKnown != null) {
                onLocationFix(lastKnown)
            }
        }
    }

    private fun onLocationFix(location: Location) {
        lastLocation = location
        val heading = smoothHeading(location)
        lastHeading = heading
        driveView.text = formatDriveInfo(location, heading)
        gpsView.text = buildString {
            appendLine(getString(R.string.lat_lon, location.latitude, location.longitude))
            appendLine(getString(R.string.accuracy, location.accuracy))
            append(getString(R.string.provider_time, location.provider, timeFormat.format(Date(location.time))))
        }
        updateMunicipality(location)
        updateStations(location, heading)
        updateRoads(location)
    }

    private fun updateMunicipality(location: Location) {
        val current = lookup
        if (current == null) {
            municipalityView.setText(R.string.municipality_loading)
            return
        }
        executor.execute {
            val result = current.lookup(location.longitude, location.latitude)
            runOnUiThread {
                municipalityView.text = when {
                    result.code == null -> getString(R.string.municipality_none)
                    result.exact -> getString(R.string.municipality_format, result.name)
                    else -> getString(R.string.municipality_approx, result.name)
                }
            }
        }
    }

    private fun updateStations(location: Location, headingDeg: Double?) {
        val current = stationLookup
        if (current == null) {
            station1View.setText(R.string.station_loading)
            return
        }
        executor.execute {
            val results = current.query(location.longitude, location.latitude, headingDeg)
            runOnUiThread { renderStations(results) }
        }
    }

    /**
     * heading平滑化: 直近の信頼フィックスの円移動平均。
     * GPS bearingは低速・停止時無効 (速度>=3m/s, 精度<=100m, bearingfinite が信頼条件)。
     * 条件を満たさないフィックスは履歴をクリアし、null (最寄モード) にフォールバック。
     */
    private fun smoothHeading(location: Location): Double? {
        val reliable = location.hasBearing() &&
            location.speed >= 3.0 &&
            location.accuracy <= 100.0 &&
            location.bearing.isFinite()
        if (reliable) {
            headingHistory.addLast(location.bearing.toDouble())
            while (headingHistory.size > 5) headingHistory.removeFirst()
        } else {
            headingHistory.clear()
        }
        if (headingHistory.isEmpty()) return null
        var sinSum = 0.0
        var cosSum = 0.0
        for (b in headingHistory) {
            sinSum += sin(Math.toRadians(b))
            cosSum += cos(Math.toRadians(b))
        }
        return (Math.toDegrees(atan2(sinSum, cosSum)) + 360.0) % 360.0
    }

    private fun formatDriveInfo(location: Location, headingDeg: Double?): String {
        val speed = if (location.speed >= 0) {
            getString(R.string.drive_speed, location.speed * 3.6)
        } else {
            getString(R.string.drive_speed_na)
        }
        val alt = getString(R.string.drive_alt, location.altitude)
        val head = if (headingDeg != null) {
            getString(R.string.drive_heading, headingArrow(headingDeg), headingDeg)
        } else {
            ""
        }
        return "$speed  $alt$head"
    }

    /** 進行方向 (北=0) の8方向矢印 */
    private fun headingArrow(deg: Double): String {
        val arrows = arrayOf("↑", "↗", "→", "↘", "↓", "↙", "←", "↖")
        val idx = (((Math.round(deg / 45.0) % 8) + 8) % 8).toInt()
        return arrows[idx]
    }

    private fun renderStations(results: List<StationLookup.Candidate>) {
        if (results.isEmpty()) {
            stationModeView.text = ""
            station1View.text = getString(R.string.station_none, StationLookup.RADIUS_KM)
            station23View.text = ""
            return
        }
        stationModeView.setText(
            if (results.all { it.ahead }) R.string.station_ahead else R.string.station_nearest
        )
        val first = results.first()
        station1View.text =
            getString(R.string.station_line1, first.station.name, first.distanceKm)
        station23View.text = buildString {
            results.drop(1).forEachIndexed { i, c ->
                appendLine(getString(R.string.station_line, i + 2, c.station.name, c.distanceKm))
            }
        }.trimEnd()
    }

    private fun updateRoads(location: Location) {
        val current = roadMatcher
        if (current == null) return
        executor.execute {
            val match = current.match(location.longitude, location.latitude)
            runOnUiThread {
                val name = match?.displayName
                if (name != null) {
                    roadView.text = name
                    roadView.visibility = View.VISIBLE
                } else {
                    roadView.visibility = View.GONE
                }
            }
        }
    }

    override fun onDestroy() {
        super.onDestroy()
        runCatching { locationManager.removeUpdates(gpsListener) }
        executor.shutdown()
    }
}
