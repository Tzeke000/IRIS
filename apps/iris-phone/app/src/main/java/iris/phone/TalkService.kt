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
import android.media.AudioTimestamp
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
import android.util.Log
import android.widget.Toast
import androidx.camera.core.CameraSelector
import androidx.camera.core.ImageCapture
import androidx.camera.core.ImageCaptureException
import androidx.camera.core.ImageProxy
import androidx.camera.core.resolutionselector.ResolutionSelector
import androidx.camera.core.resolutionselector.ResolutionStrategy
import androidx.camera.lifecycle.ProcessCameraProvider
import androidx.lifecycle.LifecycleService
import java.io.ByteArrayOutputStream
import java.nio.ByteBuffer
import java.nio.ByteOrder
import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.LinkedBlockingQueue
import java.util.concurrent.TimeUnit
import kotlin.concurrent.thread
import kotlin.math.sqrt
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.Response
import okhttp3.WebSocket
import okhttp3.WebSocketListener
import okio.Buffer
import okio.ByteString
import okio.ByteString.Companion.toByteString
import org.json.JSONArray
import org.json.JSONObject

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
        thread(name = "iris-voice") { while (running === this) again { playLoop() } }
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
            if (ws === socket) voice.put(bytes.toByteArray())
        }

        override fun onMessage(ws: WebSocket, text: String) {
            if (ws !== socket) return
            val m = JSONObject(text)
            when (m.getString("t")) {
                "cut" -> { cut(); send("cut_ok") }
                "state" -> server = m.getString("v")
                "note" -> { note = m.getString("text"); feedSeq++ }
                "feed" -> { feeds[m.getString("name")] = feedSeq + 1 to m.get("d"); feedSeq++ }
                "ping" -> send("pong", "at" to m.get("at"))
                "echo" -> echoMode = m.getString("mode")
                "pause" -> paused = true
                "resume" -> paused = false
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

    /** Kept on the server, also for the desk mic: the "sounds" feed says what it is now. */
    fun hearSounds(on: Boolean) = send("hear_sounds", "on" to on)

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
            voice.put(WAKE)
            thread(name = "iris-mic") { micLoop() }
            if (!connected) connect()
        }
        notifications.notify(1, notification())
    }

    /**
     * "raw": the mic as untouched as this phone allows; the server takes my echo out. "phone": the setup of the
     * WebRTC/LiveKit Android apps, with the phone's own echo canceller. The server says which.
     */
    @Volatile private var echoMode = "phone"

    private fun micLoop() {
        while (micOn) if (again { capture(echoMode) } == false) return main.post { setMic(false) }.let {}
    }

    /** Android's media service can restart under us (a codec then throws): start the loop over, keep the conversation. */
    private fun <T> again(loop: () -> T): T? = try { loop() } catch (e: IllegalStateException) {
        Log.w("iris", "audio restarts", e)
        SystemClock.sleep(500)
        null
    }

    @SuppressLint("MissingPermission")   // the app only starts this service once RECORD_AUDIO is granted
    private fun capture(mode: String): Boolean {
        val source = when {
            mode == "phone" -> MediaRecorder.AudioSource.VOICE_COMMUNICATION
            audio.getProperty(AudioManager.PROPERTY_SUPPORT_AUDIO_SOURCE_UNPROCESSED) == "true" -> MediaRecorder.AudioSource.UNPROCESSED
            else -> MediaRecorder.AudioSource.VOICE_RECOGNITION
        }
        val rec = AudioRecord(source, 16000, AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT, 16000)
        if (rec.state != AudioRecord.STATE_INITIALIZED) return false
        val own = if (mode == "phone" && AcousticEchoCanceler.isAvailable()) AcousticEchoCanceler.create(rec.audioSessionId) else null
        own?.enabled = true
        val opus = OpusCodec.encoder(16000, 64000)
        val pcm = ByteArray(640)                    // 20 ms
        val clock = StreamClock(16000) { rec.getTimestamp(it, AudioTimestamp.TIMEBASE_MONOTONIC) == AudioRecord.SUCCESS }
        rec.startRecording()
        while (micOn && mode == echoMode && rec.read(pcm, 0, pcm.size) == pcm.size) {
            val captured = clock.next(320) ?: (System.nanoTime() / 1000 - 20_000)
            val ws = socket
            for ((at, packet) in opus.convert(pcm, captured))
                if (ws != null && ws.queueSize() < 8000)
                    ws.send(Buffer().writeByte('a'.code).writeLongLe(at).write(packet).readByteString())
                // else about a second behind: drop, don't pile up
        }
        opus.release()
        own?.release()
        rec.release()
        return true
    }

    /** When each frame of a mic or speaker stream really was in the air, in microseconds. */
    private class StreamClock(private val rate: Int, private val ask: (AudioTimestamp) -> Boolean) {
        private val at = AudioTimestamp()
        private var known = false
        private var frames = 0L

        fun next(n: Int): Long? {
            if (!known || frames % rate == 0L) known = ask(at) || known     // once a second is enough
            return (if (known) (at.nanoTime + (frames - at.framePosition) * 1_000_000_000 / rate) / 1000 else null).also { frames += n }
        }
    }

    // ---- my voice ----
    private val voice = LinkedBlockingQueue<ByteArray>()
    @Volatile private var playing = false
    @Volatile private var paused = false
    private val focus = AudioFocusRequest.Builder(AudioManager.AUDIOFOCUS_GAIN_TRANSIENT_MAY_DUCK).setAudioAttributes(VOICE).build()

    /** Nothing queued plays any more; the speaker's own buffer (80 ms) runs out by itself. */
    private fun cut() {
        voice.clear()
        paused = false
        lastSound = 0
    }

    /** While he is unmuted the speaker stream never stops, it plays silence: a steady clock for the echo canceller. */
    private fun playLoop() {
        val opus = OpusCodec.decoder(RATE)
        val silence = ByteArray(RATE / 50 * 2)
        var track: AudioTrack? = null
        var clock: StreamClock? = null
        while (true) {
            val packet = when {
                paused -> null
                micOn -> voice.poll()
                track == null -> voice.take()
                else -> voice.poll(2, TimeUnit.SECONDS)
            }
            if (packet === END || (packet == null && !micOn && !paused)) {
                track?.release()
                track = null
                audio.abandonAudioFocusRequest(focus)
                playing = false
                main.post(::talkMode)
                if (packet === END) return opus.release()
                continue
            }
            if (track == null) {
                playing = true
                main.post(::talkMode)
                audio.requestAudioFocus(focus)
                track = AudioTrack.Builder().setAudioAttributes(VOICE)
                    .setAudioFormat(AudioFormat.Builder().setSampleRate(RATE).setEncoding(AudioFormat.ENCODING_PCM_16BIT)
                        .setChannelMask(AudioFormat.CHANNEL_OUT_MONO).build())
                    .setBufferSizeInBytes(maxOf(RATE * 2 * 8 / 100, AudioTrack.getMinBufferSize(RATE,
                        AudioFormat.CHANNEL_OUT_MONO, AudioFormat.ENCODING_PCM_16BIT))).build()
                val t = track
                clock = StreamClock(RATE) { t.getTimestamp(it) }
                track.play()
            }
            val speech = packet != null && packet !== WAKE
            // a packet is its number (u32le), then the sound
            for ((number, pcm) in if (speech) opus.convert(packet!!.copyOfRange(4, packet.size),
                ByteBuffer.wrap(packet).order(ByteOrder.LITTLE_ENDIAN).getInt().toLong()) else listOf(0L to silence)) {
                if (speech) {
                    amplitude = loudness(pcm)
                    lastSound = SystemClock.elapsedRealtime()
                }
                val plays = clock!!.next(pcm.size / 2)
                if (speech && plays != null)
                    socket?.send(Buffer().writeByte('p'.code).writeIntLe(number.toInt()).writeLongLe(plays).readByteString())
                if (track != null && track.write(pcm, 0, pcm.size) < 0) {   // Android's audio server restarted
                    track.release()
                    track = null
                }
            }
        }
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
        if (micOn || playing) {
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
        /** name -> (feedSeq when it came, value) */
        val feeds = ConcurrentHashMap<String, Pair<Int, Any>>()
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
        private val WAKE = ByteArray(0)     // unmuted: start the speaker stream
        private val VOICE = AudioAttributes.Builder().setUsage(AudioAttributes.USAGE_VOICE_COMMUNICATION)
            .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH).build()
        private val HEADSETS = setOf(AudioDeviceInfo.TYPE_BLUETOOTH_SCO, AudioDeviceInfo.TYPE_BLE_HEADSET,
            AudioDeviceInfo.TYPE_WIRED_HEADSET, AudioDeviceInfo.TYPE_WIRED_HEADPHONES, AudioDeviceInfo.TYPE_USB_HEADSET)
    }
}
