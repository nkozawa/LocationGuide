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
import android.widget.Button
import android.widget.TextView
import androidx.activity.result.contract.ActivityResultContracts
import androidx.appcompat.app.AppCompatActivity
import androidx.core.content.ContextCompat
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale
import java.util.concurrent.Executors

class MainActivity : AppCompatActivity() {

    private lateinit var locationManager: LocationManager
    private lateinit var statusView: TextView
    private lateinit var municipalityView: TextView
    private lateinit var gpsView: TextView
    private lateinit var settingsButton: Button

    private val executor = Executors.newSingleThreadExecutor()

    @Volatile
    private var lookup: MunicipalityLookup? = null

    @Volatile
    private var lastLocation: Location? = null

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
        statusView = findViewById(R.id.statusText)
        municipalityView = findViewById(R.id.municipalityText)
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
        gpsView.text = buildString {
            appendLine(getString(R.string.lat_lon, location.latitude, location.longitude))
            appendLine(getString(R.string.accuracy, location.accuracy))
            appendLine(getString(R.string.altitude, location.altitude))
            appendLine(getString(R.string.speed, location.speed))
            append(getString(R.string.provider_time, location.provider, timeFormat.format(Date(location.time))))
        }
        updateMunicipality(location)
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
                    result.exact -> getString(R.string.municipality_format, result.name, result.code)
                    else -> getString(R.string.municipality_approx, result.name, result.code)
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
