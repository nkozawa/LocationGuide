package com.nkozawa.locationguide

import android.Manifest
import android.annotation.SuppressLint
import android.content.Intent
import android.content.pm.PackageManager
import android.content.res.ColorStateList
import android.content.res.Configuration
import android.graphics.drawable.RippleDrawable
import android.location.Location
import android.location.LocationListener
import android.location.LocationManager
import android.os.Bundle
import android.provider.Settings
import android.util.TypedValue
import android.view.View
import android.view.WindowManager
import android.widget.ImageView
import android.widget.ScrollView
import android.widget.TextView
import androidx.activity.result.contract.ActivityResultContracts
import androidx.appcompat.app.AlertDialog
import androidx.appcompat.app.AppCompatActivity
import androidx.appcompat.app.AppCompatDelegate
import androidx.core.content.ContextCompat
import androidx.core.view.ViewCompat
import androidx.core.view.WindowCompat
import androidx.core.view.WindowInsetsCompat
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale
import kotlin.math.abs
import kotlin.math.atan2
import kotlin.math.cos
import kotlin.math.roundToInt
import kotlin.math.sin

class MainActivity : AppCompatActivity() {

    private lateinit var locationManager: LocationManager

    // Top bar & Alert
    private lateinit var rootContainer: View
    private lateinit var statusDot: View
    private lateinit var statusText: TextView
    private lateinit var btnThemeToggle: View
    private lateinit var themeIcon: ImageView
    private lateinit var btnLicense: View
    private lateinit var themeLabel: TextView
    private lateinit var alertBanner: View
    private lateinit var alertMessageText: TextView
    private lateinit var btnSettings: TextView

    // Hero Location
    private lateinit var prefectureText: TextView
    private lateinit var municipalityApproxBadge: TextView
    private lateinit var municipalityText: TextView
    private lateinit var roadBadgeContainer: View
    private lateinit var roadIcon: ImageView
    private lateinit var roadText: TextView

    // Driving Telemetry
    private lateinit var speedValueText: TextView
    private lateinit var compassView: CompassView
    private lateinit var headingDirText: TextView
    private lateinit var headingDegText: TextView
    private lateinit var altitudeValueText: TextView

    // Roadside Stations
    private lateinit var stationModeBadge: View
    private lateinit var stationModeIcon: ImageView
    private lateinit var stationModeText: TextView
    private lateinit var stationStatusText: TextView
    private lateinit var stationListContainer: View
    private lateinit var station1NameText: TextView
    private lateinit var station1DistText: TextView
    private lateinit var station1DirArrow: DirectionArrowView
    private lateinit var stationDivider12: View
    private lateinit var station2Row: View
    private lateinit var station2NameText: TextView
    private lateinit var station2DistText: TextView
    private lateinit var station2DirArrow: DirectionArrowView
    private lateinit var stationDivider23: View
    private lateinit var station3Row: View
    private lateinit var station3NameText: TextView
    private lateinit var station3DistText: TextView
    private lateinit var station3DirArrow: DirectionArrowView

    // GPS Footer
    private lateinit var gpsCoordsText: TextView
    private lateinit var gpsMetaText: TextView

    private var isListening = false
    private var activeProviderLabel: String = ""
    private var alertIsPermission = false

    private val timeFormat = SimpleDateFormat("HH:mm:ss", Locale.getDefault())

    private val permissionLauncher =
        registerForActivityResult(ActivityResultContracts.RequestMultiplePermissions()) { grants ->
            if (grants.values.any { it }) {
                startListening()
            } else {
                showPermissionDeniedState()
            }
        }

    private val gpsListener = LocationListener { location -> onLocationFix(location) }

    override fun onCreate(savedInstanceState: Bundle?) {
        applySavedNightMode()
        super.onCreate(savedInstanceState)
        setContentView(R.layout.activity_main)

        // 走行中表示: アプリが表示されている間だけ画面を常時オンにする (許可不要)
        window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)

        bindViews()
        setupSystemBarsAndInsets()
        setupThemeToggle()

        locationManager = getSystemService(LocationManager::class.java)

        btnSettings.setOnClickListener {
            if (alertIsPermission) {
                requestLocationPermissionIfNeeded()
            } else {
                startActivity(Intent(Settings.ACTION_LOCATION_SOURCE_SETTINGS))
            }
        }

        // プロセスキャッシュからの即座復元 + 初回ロード起動
        registerCacheCallbacks()
        LocationGuideCache.ensureLoaded(this)
        restoreCachedState()

        requestLocationPermissionIfNeeded()
    }

    override fun onResume() {
        super.onResume()
        // 位置情報設定画面から戻った際に自動で測位を再開
        if (!isListening && hasLocationPermission()) {
            startListening()
        }
    }

    override fun onDestroy() {
        super.onDestroy()
        LocationGuideCache.onMunicipalityReady = null
        LocationGuideCache.onStationReady = null
        LocationGuideCache.onRoadReady = null
        LocationGuideCache.onGeoidReady = null
        if (isListening) {
            runCatching { locationManager.removeUpdates(gpsListener) }
            isListening = false
        }
    }

    private fun bindViews() {
        rootContainer = findViewById(R.id.rootContainer)
        statusDot = findViewById(R.id.statusDot)
        statusText = findViewById(R.id.statusText)
        btnThemeToggle = findViewById(R.id.btnThemeToggle)
        themeIcon = findViewById(R.id.themeIcon)

        btnLicense = findViewById(R.id.btnLicense)
        btnLicense.setOnClickListener { showLicenseDialog() }
        themeLabel = findViewById(R.id.themeLabel)
        alertBanner = findViewById(R.id.alertBanner)
        alertMessageText = findViewById(R.id.alertMessageText)
        btnSettings = findViewById(R.id.btnSettings)

        prefectureText = findViewById(R.id.prefectureText)
        municipalityApproxBadge = findViewById(R.id.municipalityApproxBadge)
        municipalityText = findViewById(R.id.municipalityText)
        roadBadgeContainer = findViewById(R.id.roadBadgeContainer)
        roadIcon = findViewById(R.id.roadIcon)
        roadText = findViewById(R.id.roadText)

        speedValueText = findViewById(R.id.speedValueText)
        compassView = findViewById(R.id.compassView)
        headingDirText = findViewById(R.id.headingDirText)
        headingDegText = findViewById(R.id.headingDegText)
        altitudeValueText = findViewById(R.id.altitudeValueText)

        stationModeBadge = findViewById(R.id.stationModeBadge)
        stationModeIcon = findViewById(R.id.stationModeIcon)
        stationModeText = findViewById(R.id.stationModeText)
        stationStatusText = findViewById(R.id.stationStatusText)
        stationListContainer = findViewById(R.id.stationListContainer)
        station1NameText = findViewById(R.id.station1NameText)
        station1DistText = findViewById(R.id.station1DistText)
        station1DirArrow = findViewById(R.id.station1DirArrow)
        stationDivider12 = findViewById(R.id.stationDivider12)
        station2Row = findViewById(R.id.station2Row)
        station2NameText = findViewById(R.id.station2NameText)
        station2DistText = findViewById(R.id.station2DistText)
        station2DirArrow = findViewById(R.id.station2DirArrow)
        stationDivider23 = findViewById(R.id.stationDivider23)
        station3Row = findViewById(R.id.station3Row)
        station3NameText = findViewById(R.id.station3NameText)
        station3DistText = findViewById(R.id.station3DistText)
        station3DirArrow = findViewById(R.id.station3DirArrow)

        // モードバッジ = 手動トグル (最寄り ⇄ 進行方向)。リップルはバッジのピル形状でマスク
        val highlight = TypedValue()
        theme.resolveAttribute(android.R.attr.colorControlHighlight, highlight, true)
        stationModeBadge.foreground = RippleDrawable(
            ColorStateList.valueOf(highlight.data), null, stationModeBadge.background,
        )
        stationModeBadge.setOnClickListener {
            LocationGuideCache.stationModeAhead = !LocationGuideCache.stationModeAhead
            renderStationModeBadge()
            val loc = LocationGuideCache.lastLocation
            if (loc != null) {
                updateStations(loc, LocationGuideCache.lastHeading)
            }
        }

        gpsCoordsText = findViewById(R.id.gpsCoordsText)
        gpsMetaText = findViewById(R.id.gpsMetaText)
    }

    private fun setupSystemBarsAndInsets() {
        val isNight = isNightModeActive()
        val controller = WindowCompat.getInsetsController(window, window.decorView)
        controller.isAppearanceLightStatusBars = !isNight
        controller.isAppearanceLightNavigationBars = !isNight

        val baseLeft = rootContainer.paddingLeft
        val baseTop = rootContainer.paddingTop
        val baseRight = rootContainer.paddingRight
        val baseBottom = rootContainer.paddingBottom

        ViewCompat.setOnApplyWindowInsetsListener(rootContainer) { view, insets ->
            val bars = insets.getInsets(
                WindowInsetsCompat.Type.systemBars() or WindowInsetsCompat.Type.displayCutout(),
            )
            view.setPadding(
                baseLeft + bars.left,
                baseTop + bars.top,
                baseRight + bars.right,
                baseBottom + bars.bottom,
            )
            insets
        }
    }

    private fun applySavedNightMode() {
        val prefs = getSharedPreferences(PREFS_NAME, MODE_PRIVATE)
        val saved = prefs.getInt(KEY_NIGHT_MODE, AppCompatDelegate.MODE_NIGHT_FOLLOW_SYSTEM)
        if (AppCompatDelegate.getDefaultNightMode() != saved) {
            AppCompatDelegate.setDefaultNightMode(saved)
        }
    }

    private fun isNightModeActive(): Boolean {
        val uiMode = resources.configuration.uiMode and Configuration.UI_MODE_NIGHT_MASK
        return uiMode == Configuration.UI_MODE_NIGHT_YES
    }

    private fun setupThemeToggle() {
        val isNight = isNightModeActive()
        if (isNight) {
            themeIcon.setImageResource(R.drawable.ic_sun)
            themeLabel.setText(R.string.theme_day)
        } else {
            themeIcon.setImageResource(R.drawable.ic_moon)
            themeLabel.setText(R.string.theme_night)
        }

        btnThemeToggle.setOnClickListener {
            val nextMode = if (isNightModeActive()) {
                AppCompatDelegate.MODE_NIGHT_NO
            } else {
                AppCompatDelegate.MODE_NIGHT_YES
            }
            getSharedPreferences(PREFS_NAME, MODE_PRIVATE)
                .edit()
                .putInt(KEY_NIGHT_MODE, nextMode)
                .apply()
            AppCompatDelegate.setDefaultNightMode(nextMode)
        }
    }

    /** ライセンスとクレジット表示: アプリコード情報 + assets/credits.txt をダイアログで表示 */
    private fun showLicenseDialog() {
        val credits = assets.open("credits.txt").use { it.readBytes().toString(Charsets.UTF_8) }
        val body = getString(R.string.license_dialog_header) + credits
        val textView = TextView(this).apply {
            text = body
            setTextIsSelectable(true)
            textSize = 12f
            val pad = (20 * resources.displayMetrics.density).toInt()
            setPadding(pad, pad / 2, pad, pad / 2)
        }
        AlertDialog.Builder(this)
            .setTitle(R.string.license_dialog_title)
            .setView(ScrollView(this).apply { addView(textView) })
            .setPositiveButton(R.string.close, null)
            .show()
    }

    private fun registerCacheCallbacks() {
        LocationGuideCache.onMunicipalityReady = {
            runOnUiThread {
                if (isDestroyed) return@runOnUiThread
                val loc = LocationGuideCache.lastLocation
                if (loc != null && LocationGuideCache.municipalityLookup != null) {
                    updateMunicipality(loc)
                } else {
                    renderMunicipalityIdleState()
                }
            }
        }
        LocationGuideCache.onStationReady = {
            runOnUiThread {
                if (isDestroyed) return@runOnUiThread
                val loc = LocationGuideCache.lastLocation
                if (loc != null && LocationGuideCache.stationLookup != null) {
                    updateStations(loc, LocationGuideCache.lastHeading)
                } else {
                    renderStationIdleState()
                }
            }
        }
        LocationGuideCache.onRoadReady = {
            runOnUiThread {
                if (isDestroyed) return@runOnUiThread
                val loc = LocationGuideCache.lastLocation
                if (loc != null && LocationGuideCache.roadMatcher != null) {
                    updateRoads(loc)
                }
            }
        }
        LocationGuideCache.onGeoidReady = {
            runOnUiThread {
                if (isDestroyed) return@runOnUiThread
                val loc = LocationGuideCache.lastLocation
                if (loc != null) {
                    renderDriveInfo(loc, LocationGuideCache.lastHeading, animateCompass = false)
                }
            }
        }
    }

    private fun restoreCachedState() {
        setStatusDotColor(R.color.status_waiting)

        val loc = LocationGuideCache.lastLocation
        val heading = LocationGuideCache.lastHeading
        if (loc != null) {
            // 回転後は新しい TextView なのでデッドバンド基準をリセットして再表示させる
            LocationGuideCache.lastAltitudeShownM = null
            renderDriveInfo(loc, heading, animateCompass = false)
            renderGpsFooter(loc)
        } else {
            compassView.setHeading(null, animate = false)
            headingDirText.setText(R.string.value_placeholder)
            headingDegText.visibility = View.GONE
        }

        val muni = LocationGuideCache.lastMunicipality
        if (muni != null) {
            renderMunicipality(muni)
        } else {
            renderMunicipalityIdleState()
        }

        renderRoad(LocationGuideCache.lastRoadMatch)

        val stations = LocationGuideCache.lastStations
        if (stations != null) {
            renderStations(stations, animateArrows = false)
        } else {
            renderStationIdleState()
        }
    }

    private fun renderMunicipalityIdleState() {
        prefectureText.visibility = View.GONE
        municipalityApproxBadge.visibility = View.GONE
        when (LocationGuideCache.municipalityState) {
            LocationGuideCache.LoadState.LOADED -> municipalityText.setText(R.string.municipality_ready)
            LocationGuideCache.LoadState.FAILED -> municipalityText.setText(R.string.municipality_load_failed)
            else -> municipalityText.setText(R.string.municipality_loading)
        }
    }

    private fun renderStationIdleState() {
        stationModeBadge.visibility = View.GONE
        stationListContainer.visibility = View.GONE
        stationStatusText.visibility = View.VISIBLE
        val loaded = LocationGuideCache.stationLookup
        when {
            loaded != null -> stationStatusText.text = getString(R.string.station_loaded, loaded.count)
            LocationGuideCache.stationState == LocationGuideCache.LoadState.FAILED ->
                stationStatusText.setText(R.string.station_load_failed)
            else -> stationStatusText.setText(R.string.station_loading)
        }
    }

    private fun hasLocationPermission(): Boolean {
        val fine = ContextCompat.checkSelfPermission(
            this,
            Manifest.permission.ACCESS_FINE_LOCATION,
        ) == PackageManager.PERMISSION_GRANTED
        val coarse = ContextCompat.checkSelfPermission(
            this,
            Manifest.permission.ACCESS_COARSE_LOCATION,
        ) == PackageManager.PERMISSION_GRANTED
        return fine || coarse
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

    private fun showPermissionDeniedState() {
        setStatusDotColor(R.color.status_error)
        statusText.setText(R.string.permission_denied)
        alertIsPermission = true
        alertMessageText.setText(R.string.permission_denied)
        btnSettings.setText(R.string.grant_permission)
        alertBanner.visibility = View.VISIBLE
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
            setStatusDotColor(R.color.status_error)
            statusText.setText(R.string.gps_disabled)
            alertIsPermission = false
            alertMessageText.setText(R.string.gps_disabled)
            btnSettings.setText(R.string.open_location_settings)
            alertBanner.visibility = View.VISIBLE
            isListening = false
            return
        }

        alertBanner.visibility = View.GONE
        activeProviderLabel = providers.joinToString("・") { formatProviderName(it) }
        if (LocationGuideCache.lastLocation != null) {
            setStatusDotColor(R.color.status_active)
            statusText.text = getString(R.string.status_active, activeProviderLabel)
        } else {
            setStatusDotColor(R.color.status_waiting)
            statusText.text = getString(R.string.status_listening, activeProviderLabel)
        }

        isListening = true
        for (provider in providers) {
            runCatching {
                locationManager.requestLocationUpdates(provider, 1000L, 0f, gpsListener)
            }
            val lastKnown = runCatching { locationManager.getLastKnownLocation(provider) }.getOrNull()
            if (lastKnown != null) {
                val cached = LocationGuideCache.lastLocation
                if (cached == null || lastKnown.time >= cached.time) {
                    onLocationFix(lastKnown)
                }
            }
        }
    }

    private fun onLocationFix(location: Location) {
        LocationGuideCache.lastLocation = location
        val heading = smoothHeading(location)
        LocationGuideCache.lastHeading = heading
        LocationGuideCache.lastAltitudeSmoothed = smoothAltitude(location)

        setStatusDotColor(R.color.status_active)
        val providerLabel = activeProviderLabel.ifEmpty { formatProviderName(location.provider) }
        statusText.text = getString(R.string.status_active, providerLabel)

        renderDriveInfo(location, heading, animateCompass = true)
        renderGpsFooter(location)
        updateMunicipality(location)
        updateStations(location, heading)
        updateRoads(location)
    }

    private fun renderDriveInfo(location: Location, headingDeg: Double?, animateCompass: Boolean) {
        speedValueText.text = if (location.speed >= 0f) {
            String.format(Locale.US, "%.0f", location.speed * 3.6)
        } else {
            getString(R.string.value_placeholder)
        }

        // 標高 = 平滑化済みGPS楕体高 − ジオイド高N (海抜)、表示は1mデッドバンド。
        // ジオイド読込中・データなしは "--"、読込失敗・範囲外は非補正値 (楕体高) にフォールバック。
        val smoothedAlt = LocationGuideCache.lastAltitudeSmoothed
        val n = smoothedAlt?.let {
            LocationGuideCache.geoidLookup?.geoidHeight(location.longitude, location.latitude)
        }
        val correctedAlt = when {
            smoothedAlt == null -> null
            n != null -> smoothedAlt - n
            LocationGuideCache.geoidState == LocationGuideCache.LoadState.IDLE ||
                LocationGuideCache.geoidState == LocationGuideCache.LoadState.LOADING -> null
            else -> smoothedAlt
        }
        val shownAlt = LocationGuideCache.lastAltitudeShownM
        when {
            correctedAlt == null -> {
                altitudeValueText.text = getString(R.string.value_placeholder)
                LocationGuideCache.lastAltitudeShownM = null
            }
            shownAlt == null || abs(correctedAlt - shownAlt) >= 1.0 -> {
                altitudeValueText.text = String.format(Locale.US, "%.0f", correctedAlt)
                LocationGuideCache.lastAltitudeShownM = correctedAlt
            }
            // デッドバンド内: 表示を維持 (GPS高度ノイズによる jitter 防止)
        }

        compassView.setHeading(headingDeg, animate = animateCompass)
        if (headingDeg != null) {
            headingDirText.text = headingJapanese(headingDeg)
            headingDegText.text = getString(R.string.heading_deg_format, headingDeg)
            headingDegText.visibility = View.VISIBLE
        } else {
            headingDirText.setText(R.string.value_placeholder)
            headingDegText.visibility = View.GONE
        }
    }

    private fun renderGpsFooter(location: Location) {
        val latDir = if (location.latitude >= 0) "N" else "S"
        val lonDir = if (location.longitude >= 0) "E" else "W"
        gpsCoordsText.text = getString(
            R.string.gps_coords_format,
            abs(location.latitude),
            latDir,
            abs(location.longitude),
            lonDir,
        )
        gpsMetaText.text = getString(
            R.string.gps_meta_format,
            location.accuracy,
            formatProviderName(location.provider),
            timeFormat.format(Date(location.time)),
        )
        gpsMetaText.visibility = View.VISIBLE
    }

    private fun updateMunicipality(location: Location) {
        val current = LocationGuideCache.municipalityLookup
        if (current == null) {
            renderMunicipalityIdleState()
            return
        }
        LocationGuideCache.executor.execute {
            val result = current.lookup(location.longitude, location.latitude)
            runOnUiThread {
                if (isDestroyed) return@runOnUiThread
                LocationGuideCache.lastMunicipality = result
                renderMunicipality(result)
            }
        }
    }

    private fun renderMunicipality(result: MunicipalityLookup.Result) {
        if (result.code == null || result.name == null) {
            prefectureText.visibility = View.GONE
            municipalityApproxBadge.visibility = View.GONE
            municipalityText.setText(R.string.municipality_none)
            return
        }
        val pref = Prefectures.fromMunicipalityCode(result.code)
        if (pref != null) {
            prefectureText.text = pref
            prefectureText.visibility = View.VISIBLE
        } else {
            prefectureText.visibility = View.GONE
        }
        municipalityText.text = result.name
        municipalityApproxBadge.visibility = if (result.exact) View.GONE else View.VISIBLE
    }

    private fun updateStations(location: Location, headingDeg: Double?) {
        val current = LocationGuideCache.stationLookup
        if (current == null) {
            renderStationIdleState()
            return
        }
        val mode = if (LocationGuideCache.stationModeAhead) {
            StationLookup.Mode.AHEAD
        } else {
            StationLookup.Mode.NEAREST
        }
        LocationGuideCache.executor.execute {
            val results = current.query(location.longitude, location.latitude, headingDeg, mode)
            runOnUiThread {
                if (isDestroyed) return@runOnUiThread
                LocationGuideCache.lastStations = results
                renderStations(results)
            }
        }
    }

    private fun renderStations(
        results: List<StationLookup.Candidate>,
        animateArrows: Boolean = true,
    ) {
        renderStationModeBadge()
        if (results.isEmpty()) {
            stationListContainer.visibility = View.GONE
            stationStatusText.visibility = View.VISIBLE
            stationStatusText.text = when {
                LocationGuideCache.stationModeAhead && LocationGuideCache.lastHeading == null ->
                    getString(R.string.station_ahead_no_direction)
                LocationGuideCache.stationModeAhead ->
                    getString(R.string.station_none_ahead)
                else -> getString(R.string.station_none, StationLookup.RADIUS_KM)
            }
            return
        }

        stationStatusText.visibility = View.GONE
        stationListContainer.visibility = View.VISIBLE

        val s1 = results[0]
        station1NameText.text = s1.station.name
        station1DistText.text = getString(R.string.station_dist_num, s1.distanceKm)
        setStationDir(station1DirArrow, s1, primary = true, animate = animateArrows)

        if (results.size >= 2) {
            val s2 = results[1]
            stationDivider12.visibility = View.VISIBLE
            station2Row.visibility = View.VISIBLE
            station2NameText.text = s2.station.name
            station2DistText.text = getString(R.string.station_dist_km, s2.distanceKm)
            setStationDir(station2DirArrow, s2, primary = false, animate = animateArrows)
        } else {
            stationDivider12.visibility = View.GONE
            station2Row.visibility = View.GONE
        }

        if (results.size >= 3) {
            val s3 = results[2]
            stationDivider23.visibility = View.VISIBLE
            station3Row.visibility = View.VISIBLE
            station3NameText.text = s3.station.name
            station3DistText.text = getString(R.string.station_dist_km, s3.distanceKm)
            setStationDir(station3DirArrow, s3, primary = false, animate = animateArrows)
        } else {
            stationDivider23.visibility = View.GONE
            station3Row.visibility = View.GONE
        }
    }

    /** モードバッジの描画 (タップで最寄り ⇄ 進行方向 を手動切替するトグル) */
    private fun renderStationModeBadge() {
        if (LocationGuideCache.stationModeAhead) {
            stationModeBadge.setBackgroundResource(R.drawable.bg_badge_mode_ahead)
            stationModeIcon.setImageResource(R.drawable.ic_ahead)
            stationModeText.setText(R.string.station_ahead)
        } else {
            stationModeBadge.setBackgroundResource(R.drawable.bg_badge_mode_nearest)
            stationModeIcon.setImageResource(R.drawable.ic_nearest)
            stationModeText.setText(R.string.station_nearest)
        }
        stationModeBadge.visibility = View.VISIBLE
        stationModeBadge.contentDescription = getString(R.string.station_mode_toggle_desc)
    }

    /** heading基準の相対方角を円形矢印バッジで表示 (|角|≤5°は真上固定、heading不可時は非表示) */
    private fun setStationDir(
        view: DirectionArrowView,
        candidate: StationLookup.Candidate,
        primary: Boolean,
        animate: Boolean,
    ) {
        val rel = candidate.relBearingDeg
        view.setDirection(rel, primary = primary, animate = animate)
        if (rel != null) {
            val deg = abs(rel).roundToInt()
            view.contentDescription = when {
                deg <= 5 -> getString(R.string.station_dir_ahead)
                rel > 0 -> getString(R.string.station_dir_right, deg)
                else -> getString(R.string.station_dir_left, deg)
            }
        } else {
            view.contentDescription = null
        }
    }

    private fun updateRoads(location: Location) {
        val current = LocationGuideCache.roadMatcher ?: return
        LocationGuideCache.executor.execute {
            val match = current.match(location.longitude, location.latitude)
            runOnUiThread {
                if (isDestroyed) return@runOnUiThread
                LocationGuideCache.lastRoadMatch = match
                renderRoad(match)
            }
        }
    }

    private fun renderRoad(match: RoadMatcher.RoadMatch?) {
        val name = match?.displayName
        if (name == null) {
            roadBadgeContainer.visibility = View.GONE
            return
        }
        when (match.classCode) {
            RoadMatcher.CLASS_MOTORWAY -> {
                roadBadgeContainer.setBackgroundResource(R.drawable.bg_badge_motorway)
                roadIcon.setImageResource(R.drawable.ic_road_motorway)
            }
            RoadMatcher.CLASS_TRUNK -> {
                roadBadgeContainer.setBackgroundResource(R.drawable.bg_badge_trunk)
                roadIcon.setImageResource(R.drawable.ic_road_national)
            }
            else -> {
                roadBadgeContainer.setBackgroundResource(R.drawable.bg_badge_road)
                roadIcon.setImageResource(R.drawable.ic_road_general)
            }
        }
        roadText.text = name
        roadBadgeContainer.visibility = View.VISIBLE
    }

    /**
     * heading平滑化: 直近の信頼フィックスの円移動平均。
     * GPS bearingは低速・停止時無効 (速度>=3m/s, 精度<=100m, bearingが有限値が信頼条件)。
     * 条件を満たさないフィックスでも最後の既知方角を保持する (信号停止時の表示など)。
     * 走行再開時は履歴を再構築してすぐに新しい方向へ追従する。
     * 信頼フィックスが一度もない場合は null (最寄モード)。
     */
    private fun smoothHeading(location: Location): Double? {
        val history = LocationGuideCache.headingHistory
        val reliable = location.hasBearing() &&
            location.speed >= 3.0 &&
            location.accuracy <= 100.0 &&
            location.bearing.isFinite()
        if (reliable) {
            if (LocationGuideCache.headingStale) {
                // 停止・glitch後: 新しいbearingから再構築 (信号で曲げた後の平均ズレ防止)
                history.clear()
                LocationGuideCache.headingStale = false
            }
            history.addLast(location.bearing.toDouble())
            while (history.size > 5) history.removeFirst()
        } else {
            LocationGuideCache.headingStale = true
        }
        if (history.isEmpty()) return null
        var sinSum = 0.0
        var cosSum = 0.0
        for (b in history) {
            sinSum += sin(Math.toRadians(b))
            cosSum += cos(Math.toRadians(b))
        }
        return (Math.toDegrees(atan2(sinSum, cosSum)) + 360.0) % 360.0
    }

    /**
     * 標高平滑化: 直近の信頼フィックスの算術平均。
     * GPS高度は水平よりノイズが大 (鉛直精度は約2倍悪く、徒歩ではフィックスごとに
     * ±5-15m ばらつくため) ので生値ではなく平均を表示する。
     * 信頼条件: hasAltitude && accuracy<=100m。速度条件は設けない
     * (停止・徒歩でも高度は有効なため)。
     * プレースホルダ除外: GPS未定位時、位置プロバイダは alt=0.0 (座標 0,0 や
     * 過小な精度を伴う) のダミーフィックスを返すことがある。これを平滑化に
     * 混ぜると 海抜 = 0 − ジオイド高 ≈ −36m のような誤表示になるため除外する。
     */
    private fun smoothAltitude(location: Location): Double? {
        val history = LocationGuideCache.altitudeHistory
        val placeholder = location.altitude == 0.0 ||
            (location.latitude == 0.0 && location.longitude == 0.0) ||
            (location.hasVerticalAccuracy() && location.verticalAccuracyMeters > 100.0)
        if (location.hasAltitude() && location.accuracy <= 100.0 && location.altitude.isFinite() &&
            !placeholder) {
            history.addLast(location.altitude)
            while (history.size > 5) history.removeFirst()
        }
        if (history.isEmpty()) return null
        var sum = 0.0
        for (h in history) sum += h
        return sum / history.size
    }

    /** 進行方向 (北=0) の8方位ラベル */
    private fun headingJapanese(deg: Double): String {
        val labels = arrayOf("北", "北東", "東", "南東", "南", "南西", "西", "北西")
        val idx = (((deg / 45.0).roundToInt() % 8) + 8) % 8
        return labels[idx]
    }

    private fun formatProviderName(provider: String?): String = when (provider) {
        LocationManager.GPS_PROVIDER -> getString(R.string.provider_gps)
        LocationManager.NETWORK_PROVIDER -> getString(R.string.provider_network)
        else -> provider?.uppercase(Locale.US) ?: "GPS"
    }

    private fun setStatusDotColor(colorRes: Int) {
        statusDot.backgroundTintList = ColorStateList.valueOf(ContextCompat.getColor(this, colorRes))
    }

    companion object {
        private const val PREFS_NAME = "location_guide_prefs"
        private const val KEY_NIGHT_MODE = "night_mode"
    }
}
