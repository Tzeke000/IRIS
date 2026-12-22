package iris.phone

/** WebRTC's AEC3 (echo/echo.cpp): far() hears what the speaker is about to play, near() cleans the mic in place. */
class EchoCanceller {
    private var handle = create()

    @Synchronized fun far(pcm48k: ByteArray) { if (handle != 0L) far(handle, pcm48k) }
    @Synchronized fun near(pcm16k: ByteArray) { if (handle != 0L) near(handle, pcm16k) }
    @Synchronized fun release() { destroy(handle); handle = 0 }

    private external fun create(): Long
    private external fun destroy(handle: Long)
    private external fun far(handle: Long, pcm: ByteArray)
    private external fun near(handle: Long, pcm: ByteArray)

    private companion object { init { System.loadLibrary("echo") } }
}
