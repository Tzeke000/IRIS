package iris.phone

import android.annotation.SuppressLint
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Intent
import android.content.pm.ServiceInfo
import android.graphics.Bitmap
import android.graphics.Matrix
import android.media.AudioAttributes
import android.media.AudioDeviceCallback
import android.media.AudioDeviceInfo
import android.media.AudioFocusRequest
import android.media.AudioFormat
import android.media.AudioManager
import android.media.AudioRecord
import android.media.AudioTrack
import android.media.MediaRecorder
import android.media.audiofx.AcousticEchoCanceler
import android.net.ConnectivityManager
import android.net.Network
import android.net.wifi.WifiManager
import android.os.Handler
import android.os.Looper
import android.os.PowerManager
import android.os.SystemClock
import android.util.Size
import android.widget.Toast
import androidx.camera.core.CameraSelector
import androidx.camera.core.ImageCapture
import androidx.camera.core.ImageCaptureException
import androidx.camera.core.ImageProxy
import androidx.camera.core.resolutionselector.ResolutionSelector
import androidx.camera.core.resolutionselector.ResolutionStrategy
import androidx.camera.lifecycle.ProcessCameraProvider
import androidx.lifecycle.LifecycleService
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.Response
import okhttp3.WebSocket
import okhttp3.WebSocketListener
import okio.ByteString
import okio.ByteString.Companion.toByteString
import org.json.JSONArray
import org.json.JSONObject
import java.io.ByteArrayOutputStream
import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.LinkedBlockingQueue
import java.util.concurrent.TimeUnit
import kotlin.concurrent.thread
import kotlin.math.sqrt

/**
 * Everything that must outlive the screen: the socket, the mic, my voice, the camera.
 * Wire protocol: apps/iris-phone/gateway/phone_gateway.py. Lives until the app is swiped away (onTaskRemoved).
 */
class TalkService : LifecycleService() {
    @Volatile var micOn = false; private set
    @Volatile var cameraOn = false; private set
    @Volatile var looking = false; private set
    @Volatile var problem: String? = null; private set

    private val main = Handler(Looper.getMainLooper())
    private val audio by lazy { getSystemService(AudioManager::class.java) }
    private val notifications by lazy { getSystemService(NotificationManager::class.java) }
    private val wake by lazy {
        getSystemService(PowerManager::class.java).newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "iris:talk")
            .apply { setReferenceCounted(false) }
    }
    @Suppress("DEPRECATION")   // the replacement (LOW_LATENCY) only works while the app is on screen
    private val wifi by lazy {
        getSystemService(WifiManager::class.java).createWifiLock(WifiManager.WIFI_MODE_FULL_HIGH_PERF, "iris:talk")
            .apply { setReferenceCounted(false) }
    }

    // ---- lifecycle ----
    override fun onCreate() {
        super.onCreate()
        running = this
        notifications.createNotificationChannel(NotificationChannel("talk", "Talking with Iris", NotificationManager.IMPORTANCE_LOW))
        getSystemService(ConnectivityManager::class.java).registerDefaultNetworkCallback(network)   // also makes the first connection
        audio.addOnModeChangedListener(mainExecutor, phoneCall)
        audio.registerAudioDeviceCallback(devices, main)
        thread(name = "iris-voice") { playLoop() }
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        super.onStartCommand(intent, flags, startId)
        when (intent?.action) {
            "mute" -> toggleMic()
            "show" -> notifications.notify(1, notification())   // Android 13 lets the notification be swiped off: put it back
            else -> foreground()
        }
        return START_NOT_STICKY
    }

    override fun onTaskRemoved(rootIntent: Intent?) = stopSelf()

    override fun onDestroy() {
        running = null
        micOn = false
        getSystemService(ConnectivityManager::class.java).unregisterNetworkCallback(network)
        audio.removeOnModeChangedListener(phoneCall)
        audio.unregisterAudioDeviceCallback(devices)
        main.removeCallbacksAndMessages(null)
        socket?.cancel()
        socket = null
        connected = false
        cut()
        voice.put(END)
        wake.release()
        wifi.release()
        feeds.clear()
        note = null
        super.onDestroy()       // the lifecycle ends here, which closes the camera
    }

    /** Only from the visible app: that is when Android grants mic and camera for the service's whole life. */
    private fun foreground() {
        var types = ServiceInfo.FOREGROUND_SERVICE_TYPE_MICROPHONE or ServiceInfo.FOREGROUND_SERVICE_TYPE_MEDIA_PLAYBACK
        if (cameraOn) types = types or ServiceInfo.FOREGROUND_SERVICE_TYPE_CAMERA
        startForeground(1, notification(), types)
    }

    private fun notification(): Notification {
        fun service(action: String) = PendingIntent.getService(this, 0,
            Intent(this, TalkService::class.java).setAction(action), PendingIntent.FLAG_IMMUTABLE)
        return Notification.Builder(this, "talk")
            .setSmallIcon(R.drawable.ic_notify)
            .setContentTitle(when {
                looking -> "Iris is looking through the camera"
                !connected -> "Offline, reconnecting"
                micOn -> "Iris is listening"
                else -> "Muted"
            })
            .setContentText(if (cameraOn) "Camera allowed" else null)
            .setContentIntent(PendingIntent.getActivity(this, 0, Intent(this, MainActivity::class.java), PendingIntent.FLAG_IMMUTABLE))
            .setDeleteIntent(service("show"))
            .addAction(Notification.Action.Builder(null, if (micOn) "Mute" else "Unmute", service("mute")).build())
            .setOngoing(true)
            .setForegroundServiceBehavior(Notification.FOREGROUND_SERVICE_IMMEDIATE)
            .build()
    }

    // ---- connection ----
    private val http = OkHttpClient.Builder().pingInterval(5, TimeUnit.SECONDS).build()
    @Volatile private var socket: WebSocket? = null
    @Volatile private var connected = false
    private var retryMs = 1000L

    private val network = object : ConnectivityManager.NetworkCallback() {
        override fun onAvailable(network: Network) { main.post(::connect) }   // a new network: the old socket is dead
    }

    fun connect() {
        main.removeCallbacks(::connect)
        val code = getSharedPreferences("pair", MODE_PRIVATE).getString("code", null) ?: return
        socket?.cancel()
        socket = http.newWebSocket(Request.Builder().url("http://${code.substringBefore('/')}/phone")
            .header("Authorization", "Bearer ${code.substringAfter('/')}").build(), listener)
    }

    private val listener = object : WebSocketListener() {
        override fun onOpen(ws: WebSocket, response: Response) = main.current(ws) {
            connected = true
            retryMs = 1000
            problem = null
            send("mic", "on" to micOn)              // the gateway starts every connection muted: tell it where we are
            send("camera", "on" to cameraOn)
            sendWatch()
            notifications.notify(1, notification())
        }

        override fun onMessage(ws: WebSocket, bytes: ByteString) {
            if (ws === socket) unpack(bytes.toByteArray()).forEach(voice::put)
        }

        override fun onMessage(ws: WebSocket, text: String) {
            if (ws !== socket) return
            val m = JSONObject(text)
            when (m.getString("t")) {
                "cut" -> { cut(); send("cut_ok") }
                "state" -> server = m.getString("v")
                "note" -> { note = m.getString("text"); feedSeq++ }
                "feed" -> { feeds[m.getString("name")] = m.get("d"); feedSeq++ }
                "frame" -> main.post { look(m.getString("facing")) }
            }
        }

        override fun onClosing(ws: WebSocket, code: Int, reason: String) { ws.close(1000, null); lost(ws, null) }
        override fun onFailure(ws: WebSocket, t: Throwable, response: Response?) = lost(ws, response)

        private fun lost(ws: WebSocket, response: Response?) = main.current(ws) {
            socket = null
            connected = false
            problem = if (response?.code == 401) "Pairing code refused" else null
            cut()
            notifications.notify(1, notification())
            main.postDelayed(::connect, retryMs)
            retryMs = (retryMs * 2).coerceAtMost(15000)
        }
    }

    /** Run on the main thread, unless a newer socket has taken over meanwhile. */
    private fun Handler.current(ws: WebSocket, block: () -> Unit) { post { if (ws === socket) block() } }

    private fun send(t: String, vararg fields: Pair<String, Any>) =
        socket?.send(JSONObject(mapOf("t" to t, *fields)).toString()) ?: false

    fun sendChat(text: String): Boolean {
        note = null
        return connected && send("chat", "text" to text)
    }

    fun sendWatch() { send("watch", "what" to JSONArray(watching)) }

    // ---- my ears: open for as long as he is unmuted, also while I speak ----
    fun toggleMic() = setMic(!micOn)

    @SuppressLint("WakelockTimeout")
    private fun setMic(on: Boolean) {
        micOn = on
        if (on) { wake.acquire(); wifi.acquire() } else { wake.acquire(120_000); wifi.release() }   // stay up for the answer
        talkMode()
        send("mic", "on" to on)
        if (on) {
            thread(name = "iris-mic") { micLoop() }
            if (!connected) connect()
        }
        notifications.notify(1, notification())
    }

    @SuppressLint("MissingPermission")   // the app only starts this service once RECORD_AUDIO is granted
    private fun micLoop() {
        val rec = AudioRecord(MediaRecorder.AudioSource.VOICE_COMMUNICATION, 16000, AudioFormat.CHANNEL_IN_MONO,
            AudioFormat.ENCODING_PCM_16BIT, 16000)
        if (rec.state != AudioRecord.STATE_INITIALIZED) {
            main.post { setMic(false) }
            return
        }
        val echo = if (AcousticEchoCanceler.isAvailable()) AcousticEchoCanceler.create(rec.audioSessionId) else null
        echo?.enabled = true
        rec.startRecording()
        val opus = OpusCodec.encoder(16000, 24000)
        val pcm = ByteArray(640)                    // 20 ms
        val packets = ArrayList<ByteArray>()
        while (micOn && rec.read(pcm, 0, pcm.size) == pcm.size) {
            packets += opus.convert(pcm)
            if (packets.size < PACK) continue
            val ws = socket
            if (ws != null && ws.queueSize() < 4000) ws.send(pack(packets))   // over a second behind: drop, don't pile up
            packets.clear()
        }
        opus.release()
        echo?.release()
        rec.release()
    }

    // ---- my voice ----
    private val voice = LinkedBlockingQueue<ByteArray>()
    private val trackLock = Any()
    private var track: AudioTrack? = null

    private val focus = AudioFocusRequest.Builder(AudioManager.AUDIOFOCUS_GAIN_TRANSIENT_MAY_DUCK).setAudioAttributes(VOICE).build()

    private fun cut() {
        voice.clear()
        synchronized(trackLock) { track?.run { pause(); flush() } }   // also makes a blocked write() return
        lastSound = 0
    }

    private fun playLoop() {
        val opus = OpusCodec.decoder(RATE)
        while (true) {
            val packet = voice.poll(5, TimeUnit.SECONDS)
            if (packet == null || packet === END) {
                val old = synchronized(trackLock) { track.also { track = null } }
                if (old != null) {
                    old.release()
                    audio.abandonAudioFocusRequest(focus)
                    main.post(::talkMode)
                }
                if (packet == null) continue
                opus.release()
                return
            }
            val t = track ?: newTrack()
            if (t.playState != AudioTrack.PLAYSTATE_PLAYING) synchronized(trackLock) { t.play() }
            for (pcm in opus.convert(packet)) {
                amplitude = loudness(pcm)
                lastSound = SystemClock.elapsedRealtime()
                t.write(pcm, 0, pcm.size)
            }
        }
    }

    private fun newTrack(): AudioTrack {
        val t = AudioTrack.Builder().setAudioAttributes(VOICE)
            .setAudioFormat(AudioFormat.Builder().setSampleRate(RATE).setEncoding(AudioFormat.ENCODING_PCM_16BIT)
                .setChannelMask(AudioFormat.CHANNEL_OUT_MONO).build())
            .setBufferSizeInBytes(RATE * 2 * 3 / 10).build()
        t.setStartThresholdInFrames(RATE / 20)     // the default waits for a full buffer, so a short "mm" would never play
        synchronized(trackLock) { track = t }
        audio.requestAudioFocus(focus)
        main.post(::talkMode)
        return t
    }

    private fun loudness(pcm: ByteArray): Float {
        var sum = 0.0
        for (i in 0 until pcm.size - 1 step 2) {
            val s = (pcm[i + 1].toInt() shl 8) or (pcm[i].toInt() and 255)
            sum += s.toDouble() * s
        }
        return (sqrt(sum * 2 / pcm.size.coerceAtLeast(1)) / 6000).toFloat().coerceAtMost(1f)
    }

    // ---- routing: call mode (what the phone's echo canceller needs) only while we actually talk ----
    private fun talkMode() {
        if (micOn || track != null) {
            audio.mode = AudioManager.MODE_IN_COMMUNICATION
            val out = audio.availableCommunicationDevices
            (out.firstOrNull { it.type in HEADSETS } ?: out.firstOrNull { it.type == AudioDeviceInfo.TYPE_BUILTIN_SPEAKER })
                ?.let(audio::setCommunicationDevice)
        } else {
            audio.clearCommunicationDevice()
            audio.mode = AudioManager.MODE_NORMAL
        }
    }

    private val devices = object : AudioDeviceCallback() {
        override fun onAudioDevicesAdded(added: Array<out AudioDeviceInfo>) = talkMode()
        override fun onAudioDevicesRemoved(removed: Array<out AudioDeviceInfo>) = talkMode()
    }

    private val phoneCall = AudioManager.OnModeChangedListener { mode ->
        if (micOn && (mode == AudioManager.MODE_RINGTONE || mode == AudioManager.MODE_IN_CALL)) setMic(false)
    }

    // ---- camera: one picture per request, never stored ----
    fun setCamera(on: Boolean) {
        cameraOn = on
        foreground()
        send("camera", "on" to on)
    }

    private fun look(facing: String) {
        if (!cameraOn || looking) { send("no_frame", "why" to "camera is off or busy"); return }
        showLooking(true)
        Toast.makeText(this, "Iris is looking through the camera", Toast.LENGTH_SHORT).show()
        val provider = ProcessCameraProvider.getInstance(this)
        provider.addListener({
            fun done(why: String?) {
                provider.get().unbindAll()
                showLooking(false)
                if (why != null) send("no_frame", "why" to why)
            }
            val capture = ImageCapture.Builder()
                .setCaptureMode(ImageCapture.CAPTURE_MODE_MAXIMIZE_QUALITY)    // waits for focus and exposure
                .setResolutionSelector(ResolutionSelector.Builder().setResolutionStrategy(
                    ResolutionStrategy(Size(1280, 960), ResolutionStrategy.FALLBACK_RULE_CLOSEST_HIGHER_THEN_LOWER)).build())
                .build()
            try {
                provider.get().bindToLifecycle(this,
                    if (facing == "front") CameraSelector.DEFAULT_FRONT_CAMERA else CameraSelector.DEFAULT_BACK_CAMERA, capture)
            } catch (e: IllegalArgumentException) {
                return@addListener done("no $facing camera")
            }
            capture.takePicture(mainExecutor, object : ImageCapture.OnImageCapturedCallback() {
                override fun onCaptureSuccess(image: ImageProxy) {
                    val raw = image.toBitmap()
                    val upright = Matrix().apply { postRotate(image.imageInfo.rotationDegrees.toFloat()) }
                    image.close()
                    val jpeg = ByteArrayOutputStream().apply { write('j'.code) }
                    Bitmap.createBitmap(raw, 0, 0, raw.width, raw.height, upright, true)
                        .compress(Bitmap.CompressFormat.JPEG, 80, jpeg)
                    if (cameraOn) socket?.send(jpeg.toByteArray().toByteString())
                    done(null)
                }
                override fun onError(e: ImageCaptureException) = done(e.message ?: "camera error")
            })
        }, mainExecutor)
    }

    private fun showLooking(on: Boolean) {
        looking = on
        notifications.notify(1, notification())
    }

    companion object {
        /** What the screen shows; it polls these while it is visible. */
        @Volatile var running: TalkService? = null; private set
        @Volatile var note: String? = null; private set
        @Volatile var feedSeq = 0; private set
        val feeds = ConcurrentHashMap<String, Any>()
        /** The feeds the visible screen needs; empty while nobody is looking, so the gateway sends nothing. */
        @Volatile var watching: List<String> = emptyList()
            set(names) { field = names; running?.sendWatch() }
        @Volatile var amplitude = 0f; private set
        @Volatile private var lastSound = 0L
        @Volatile private var server = "idle"

        fun state(): String {
            val s = running
            return when {
                s?.connected != true -> "offline"
                SystemClock.elapsedRealtime() - lastSound < 400 -> "speaking"
                server == "thinking" -> "thinking"
                s.micOn -> "listening"
                else -> "muted"
            }
        }

        private const val RATE = 48000
        private val END = ByteArray(0)
        private val VOICE = AudioAttributes.Builder().setUsage(AudioAttributes.USAGE_VOICE_COMMUNICATION)
            .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH).build()
        private val HEADSETS = setOf(AudioDeviceInfo.TYPE_BLUETOOTH_SCO, AudioDeviceInfo.TYPE_BLE_HEADSET,
            AudioDeviceInfo.TYPE_WIRED_HEADSET, AudioDeviceInfo.TYPE_WIRED_HEADPHONES, AudioDeviceInfo.TYPE_USB_HEADSET)
    }
}
