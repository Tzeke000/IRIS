package iris.phone

import android.media.MediaCodec
import android.media.MediaFormat
import java.nio.ByteBuffer
import java.nio.ByteOrder

/** Android's own Opus codec, used synchronously: one 20 ms piece in, whatever is ready out. Mono.
 * Each piece carries a number (its time, or its place in the stream) that comes out with it. */
class OpusCodec private constructor(private val codec: MediaCodec) {
    private val info = MediaCodec.BufferInfo()

    fun convert(input: ByteArray, tag: Long): List<Pair<Long, ByteArray>> {
        val at = codec.dequeueInputBuffer(20_000)
        if (at >= 0) {
            codec.getInputBuffer(at)!!.run { clear(); put(input) }
            codec.queueInputBuffer(at, 0, input.size, tag, 0)
        }
        val out = ArrayList<Pair<Long, ByteArray>>()
        while (true) {
            val i = codec.dequeueOutputBuffer(info, if (out.isEmpty()) 10_000 else 0)
            if (i == MediaCodec.INFO_TRY_AGAIN_LATER) return out
            if (i < 0) continue                                     // format change
            if (info.flags and MediaCodec.BUFFER_FLAG_CODEC_CONFIG == 0 && info.size > 0)
                out += info.presentationTimeUs to ByteArray(info.size).also { codec.getOutputBuffer(i)!!.run { position(info.offset); get(it) } }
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
