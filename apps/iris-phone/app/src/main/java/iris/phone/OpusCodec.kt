package iris.phone

import android.media.MediaCodec
import android.media.MediaFormat
import okio.ByteString
import okio.ByteString.Companion.toByteString
import java.nio.ByteBuffer
import java.nio.ByteOrder

/** Android's own Opus codec, used synchronously: one 20 ms piece in, whatever is ready out. Mono. */
class OpusCodec private constructor(private val codec: MediaCodec) {
    private val info = MediaCodec.BufferInfo()
    private var pts = 0L

    fun convert(input: ByteArray): List<ByteArray> {
        val at = codec.dequeueInputBuffer(20_000)
        if (at >= 0) {
            codec.getInputBuffer(at)!!.run { clear(); put(input) }
            codec.queueInputBuffer(at, 0, input.size, pts, 0)
            pts += 20_000
        }
        val out = ArrayList<ByteArray>()
        while (true) {
            val i = codec.dequeueOutputBuffer(info, if (out.isEmpty()) 10_000 else 0)
            if (i == MediaCodec.INFO_TRY_AGAIN_LATER) return out
            if (i < 0) continue                                     // format change
            if (info.flags and MediaCodec.BUFFER_FLAG_CODEC_CONFIG == 0 && info.size > 0)
                out += ByteArray(info.size).also { codec.getOutputBuffer(i)!!.run { position(info.offset); get(it) } }
            codec.releaseOutputBuffer(i, false)
        }
    }

    fun release() = codec.release()

    companion object {
        private const val OPUS = MediaFormat.MIMETYPE_AUDIO_OPUS

        fun encoder(rate: Int, bitrate: Int) = OpusCodec(MediaCodec.createEncoderByType(OPUS).apply {
            val f = MediaFormat.createAudioFormat(OPUS, rate, 1).apply { setInteger(MediaFormat.KEY_BIT_RATE, bitrate) }
            configure(f, null, null, MediaCodec.CONFIGURE_FLAG_ENCODE)
            start()
        })

        fun decoder(rate: Int) = OpusCodec(MediaCodec.createDecoderByType(OPUS).apply {
            fun le(size: Int) = ByteBuffer.allocate(size).order(ByteOrder.LITTLE_ENDIAN)
            val head = le(19).put("OpusHead".toByteArray()).put(1).put(1).putShort(0).putInt(rate).putShort(0).put(0)
            val f = MediaFormat.createAudioFormat(OPUS, rate, 1)
            f.setByteBuffer("csd-0", head.apply { flip() })
            f.setByteBuffer("csd-1", le(8).apply { putLong(0); flip() })                 // pre-skip, ns
            f.setByteBuffer("csd-2", le(8).apply { putLong(80_000_000); flip() })        // seek pre-roll, ns
            configure(f, null, null, 0)
            start()
        })
    }
}

/** Packets per message, and the framing: {u16le length, packet}* (gateway/opus.py). */
const val PACK = 3

fun pack(packets: List<ByteArray>): ByteString {
    val b = ByteBuffer.allocate(1 + packets.sumOf { it.size + 2 }).order(ByteOrder.LITTLE_ENDIAN).put('a'.code.toByte())
    packets.forEach { b.putShort(it.size.toShort()).put(it) }
    return b.array().toByteString()
}

fun unpack(body: ByteArray): List<ByteArray> {
    val b = ByteBuffer.wrap(body).order(ByteOrder.LITTLE_ENDIAN)
    return buildList { while (b.remaining() > 2) add(ByteArray(b.short.toInt() and 0xffff).also(b::get)) }
}
