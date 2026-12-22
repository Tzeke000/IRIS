// WebRTC's AEC3 (freedesktop webrtc-audio-processing, BSD) for the phone's microphone. Built by build.sh.
// far = what the speaker is about to play, 48 kHz; near = the mic, 16 kHz, cleaned in place. Mono s16, whole 10 ms frames.
#include <webrtc/api/audio/audio_processing.h>
#include <cstdint>
#include <mutex>

using webrtc::AudioProcessing;
using webrtc::StreamConfig;

struct Echo {
  rtc::scoped_refptr<AudioProcessing> apm = webrtc::AudioProcessingBuilder().Create();
};

extern "C" {
Echo* echo_new() {
  auto* e = new Echo;
  AudioProcessing::Config c;
  c.echo_canceller.enabled = true;
  c.echo_canceller.mobile_mode = false;  // AEC3, not the old mobile canceller: it keeps his voice while I talk
  c.high_pass_filter.enabled = true;
  e->apm->ApplyConfig(c);
  return e;
}
void echo_free(Echo* e) { delete e; }
void echo_far(Echo* e, int16_t* pcm, int samples) {
  const StreamConfig f(48000, 1);
  for (int i = 0; i + 480 <= samples; i += 480) e->apm->ProcessReverseStream(pcm + i, f, f, pcm + i);
}
void echo_near(Echo* e, int16_t* pcm, int samples) {
  const StreamConfig f(16000, 1);
  for (int i = 0; i + 160 <= samples; i += 160) {
    e->apm->set_stream_delay_ms(0);  // unknown: AEC3 finds the delay itself
    e->apm->ProcessStream(pcm + i, f, f, pcm + i);
  }
}
}

#ifdef __ANDROID__
#include <jni.h>
template <void (*F)(Echo*, int16_t*, int)>
static void run(JNIEnv* env, jlong e, jbyteArray pcm) {
  jbyte* p = env->GetByteArrayElements(pcm, nullptr);
  F(reinterpret_cast<Echo*>(e), reinterpret_cast<int16_t*>(p), env->GetArrayLength(pcm) / 2);
  env->ReleaseByteArrayElements(pcm, p, 0);
}
extern "C" {
JNIEXPORT jlong JNICALL Java_iris_phone_EchoCanceller_create(JNIEnv*, jobject) { return reinterpret_cast<jlong>(echo_new()); }
JNIEXPORT void JNICALL Java_iris_phone_EchoCanceller_destroy(JNIEnv*, jobject, jlong e) { echo_free(reinterpret_cast<Echo*>(e)); }
JNIEXPORT void JNICALL Java_iris_phone_EchoCanceller_far(JNIEnv* env, jobject, jlong e, jbyteArray pcm) { run<echo_far>(env, e, pcm); }
JNIEXPORT void JNICALL Java_iris_phone_EchoCanceller_near(JNIEnv* env, jobject, jlong e, jbyteArray pcm) { run<echo_near>(env, e, pcm); }
}
#endif
