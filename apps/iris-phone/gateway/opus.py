"""libopus (system library) through ctypes: mono, 20 ms packets, 24-32 kbps - her phone has no data plan."""
import ctypes as C

import numpy as np

_lib = C.CDLL("libopus.so.0")
_lib.opus_encoder_create.restype = _lib.opus_decoder_create.restype = C.c_void_p
_lib.opus_encoder_destroy.argtypes = _lib.opus_decoder_destroy.argtypes = [C.c_void_p]
_lib.opus_encode_float.argtypes = [C.c_void_p, C.c_void_p, C.c_int, C.c_char_p, C.c_int32]
_lib.opus_decode_float.argtypes = [C.c_void_p, C.c_char_p, C.c_int32, C.c_void_p, C.c_int, C.c_int]
_lib.opus_encoder_ctl.argtypes = [C.c_void_p, C.c_int]     # variadic: the request's value follows
VOIP, SET_BITRATE = 2048, 4002


class Encoder:
    def __init__(self, sr: int, bitrate: int):
        self.frame = sr // 50
        self._p = _lib.opus_encoder_create(sr, 1, VOIP, C.byref(C.c_int()))
        _lib.opus_encoder_ctl(self._p, SET_BITRATE, C.c_int(bitrate))

    def __call__(self, pcm: np.ndarray) -> bytes:
        pcm = np.ascontiguousarray(pcm, np.float32)
        assert pcm.size == self.frame
        out = C.create_string_buffer(1275)
        n = _lib.opus_encode_float(self._p, pcm.ctypes.data, self.frame, out, len(out))
        if n < 0:
            raise ValueError(f"opus encode error {n}")
        return out.raw[:n]

    def __del__(self):
        _lib.opus_encoder_destroy(self._p)


class Decoder:
    def __init__(self, sr: int):
        self.frame = sr // 50
        self._p = _lib.opus_decoder_create(sr, 1, C.byref(C.c_int()))

    def __call__(self, packet: bytes) -> np.ndarray:
        pcm = np.empty(self.frame, np.float32)
        n = _lib.opus_decode_float(self._p, packet, len(packet), pcm.ctypes.data, self.frame, 0)
        if n < 0:
            raise ValueError(f"opus decode error {n}")
        return pcm[:n]

    def __del__(self):
        _lib.opus_decoder_destroy(self._p)


def pack(packets: list) -> bytes:
    """Several packets per message: at 24 kbps the TCP/WireGuard headers of one message each would cost more than the sound."""
    return b"".join(len(p).to_bytes(2, "little") + p for p in packets)


def unpack(body: bytes) -> list:
    out, i = [], 0
    while i < len(body):
        n = int.from_bytes(body[i:i + 2], "little")
        out.append(body[i + 2:i + 2 + n])
        i += 2 + n
    return out
