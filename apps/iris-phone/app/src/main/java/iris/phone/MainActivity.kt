package iris.phone

import android.Manifest.permission.BLUETOOTH_CONNECT
import android.Manifest.permission.CAMERA
import android.Manifest.permission.POST_NOTIFICATIONS
import android.Manifest.permission.RECORD_AUDIO
import android.annotation.SuppressLint
import android.app.Activity
import android.content.Intent
import android.content.pm.PackageManager.PERMISSION_GRANTED
import android.net.Uri
import android.os.Bundle
import android.os.PowerManager
import android.provider.Settings
import android.webkit.JavascriptInterface
import android.webkit.RenderProcessGoneDetail
import android.webkit.WebResourceRequest
import android.webkit.WebView
import android.webkit.WebViewClient
import androidx.webkit.WebViewAssetLoader
import org.json.JSONObject

/** The screen: a WebView showing the bundled page (apps/ava-control/src/phone). Everything that lasts is in TalkService. */
class MainActivity : Activity() {
    private var pageGone = false
    private val prefs by lazy { getSharedPreferences("pair", MODE_PRIVATE) }
    private val web by lazy { WebView(this) }
    private var wanted = emptyList<String>()
    private var askedFor: String? = null

    @SuppressLint("SetJavaScriptEnabled")    // only our own bundled page ever loads in it
    override fun onCreate(saved: Bundle?) {
        super.onCreate(saved)
        web.setBackgroundColor(getColor(R.color.bg))
        web.settings.javaScriptEnabled = true
        web.settings.domStorageEnabled = true
        web.addJavascriptInterface(Bridge(), "IrisPhone")
        val assets = WebViewAssetLoader.Builder()
            .addPathHandler("/", WebViewAssetLoader.AssetsPathHandler(this)).build()
        web.webViewClient = object : WebViewClient() {
            override fun shouldInterceptRequest(v: WebView, r: WebResourceRequest) = assets.shouldInterceptRequest(r.url)
            override fun shouldOverrideUrlLoading(v: WebView, r: WebResourceRequest) = true
            /** Android may kill the page's process to get memory back. Unhandled, that takes the conversation down with it. */
            override fun onRenderProcessGone(v: WebView, d: RenderProcessGoneDetail): Boolean {
                pageGone = true
                if (hasWindowFocus()) recreate()
                return true
            }
        }
        setContentView(web)
        web.loadUrl("https://${WebViewAssetLoader.DEFAULT_DOMAIN}/phone.html")
        if (prefs.contains("code")) askForAll()
    }

    /** The service must start while I am on screen: only then does Android let it keep the mic and camera later. */
    override fun onResume() {
        super.onResume()
        if (pageGone) return recreate()
        web.onResume()
        TalkService.watching = wanted
        if (prefs.contains("code") && has(RECORD_AUDIO)) startForegroundService(Intent(this, TalkService::class.java))
    }

    override fun onPause() {
        super.onPause()
        web.onPause()
        TalkService.watching = emptyList()
    }

    override fun onDestroy() {
        web.destroy()
        super.onDestroy()
    }

    /** What the page may do (window.IrisPhone in PhoneApp.tsx). Calls arrive on a WebView thread. */
    inner class Bridge {
        @JavascriptInterface
        fun poll(): String {
            val s = TalkService.running
            return JSONObject(mapOf("state" to TalkService.state(), "amp" to TalkService.amplitude, "mic" to (s?.micOn == true),
                "camera" to (s?.cameraOn == true), "looking" to (s?.looking == true), "paired" to prefs.contains("code"),
                "micAllowed" to has(RECORD_AUDIO), "problem" to (s?.problem ?: JSONObject.NULL),
                "note" to (TalkService.note ?: JSONObject.NULL), "seq" to TalkService.feedSeq)).toString()
        }

        /** Only what came after `after`: the brain map alone is a megabyte, too much to hand over at every change. */
        @JavascriptInterface
        fun feeds(after: Int) = JSONObject(TalkService.feeds.filterValues { it.first > after }.mapValues { it.value.second }).toString()

        @JavascriptInterface
        fun watch(names: String) = runOnUiThread {
            wanted = names.split(",")
            TalkService.watching = wanted
        }

        @JavascriptInterface
        fun toggleMic() = runOnUiThread { if (has(RECORD_AUDIO)) TalkService.running?.toggleMic() else tapped(RECORD_AUDIO) }

        @JavascriptInterface
        fun camera(on: Boolean) = runOnUiThread { if (has(CAMERA)) TalkService.running?.setCamera(on) else tapped(CAMERA) }

        @JavascriptInterface
        fun chat(text: String) = TalkService.running?.sendChat(text) == true

        @JavascriptInterface
        fun hearSounds(on: Boolean) { TalkService.running?.hearSounds(on) }

        @JavascriptInterface
        fun pair(code: String): Boolean {
            if (!Regex("[^/\\s]+:\\d+/\\S+").matches(code)) return false
            prefs.edit().putString("code", code).commit()
            runOnUiThread {
                TalkService.running?.connect()
                askForAll()
            }
            return true
        }
    }

    private fun askForAll() = ask(RECORD_AUDIO, POST_NOTIFICATIONS, BLUETOOTH_CONNECT)

    private fun has(p: String) = checkSelfPermission(p) == PERMISSION_GRANTED

    private fun ask(vararg p: String) {
        p.filterNot(::has).takeIf { it.isNotEmpty() }?.let { requestPermissions(it.toTypedArray(), 0) }
    }

    /** He tapped a button that needs `p`. After two refusals Android shows no dialog any more: then its settings page is the only way. */
    private fun tapped(p: String) {
        askedFor = p.takeUnless(::shouldShowRequestPermissionRationale)
        ask(p)
    }

    /** Back belongs to the page first (an inner screen goes to Talk); from Talk it leaves the app. */
    @Deprecated("the callback that replaces it needs Android 13")
    override fun onBackPressed() {
        val leave = Runnable { super.onBackPressed() }
        web.postDelayed(leave, 700)             // a page that hangs must not hold him here
        web.evaluateJavascript("window.irisBack?.()") {
            web.removeCallbacks(leave)
            if (it != "true") leave.run()
        }
    }

    /** onResume follows the permission dialog and starts the service. */
    @SuppressLint("BatteryLife")    // Samsung puts idle apps to sleep; this is the system's own "let it run" question
    override fun onRequestPermissionsResult(code: Int, permissions: Array<out String>, results: IntArray) {
        val p = askedFor
        askedFor = null
        if (p != null && p in permissions && !has(p) && !shouldShowRequestPermissionRationale(p))
            startActivity(Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, Uri.parse("package:$packageName")))
        if (CAMERA in permissions && has(CAMERA)) TalkService.running?.setCamera(true)
        if (RECORD_AUDIO in permissions && has(RECORD_AUDIO) && !getSystemService(PowerManager::class.java).isIgnoringBatteryOptimizations(packageName))
            startActivity(Intent(Settings.ACTION_REQUEST_IGNORE_BATTERY_OPTIMIZATIONS, Uri.parse("package:$packageName")))
    }
}
