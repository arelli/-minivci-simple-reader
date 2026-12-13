"""Microphone recording and WAV playback using only Windows built-ins (winmm via ctypes, winsound).
No extra packages needed."""
import array
import ctypes
import math
import os
import tempfile
import threading
import time
import wave

RATE = 16000          # 16 kHz mono 16-bit: ~115 MB per hour, plenty for engine/noise sounds
BUF_SEC = 0.1         # one level reading per 0.1 s
NBUF = 16

WAVE_MAPPER = 0xFFFFFFFF
WHDR_DONE, WHDR_PREPARED = 0x1, 0x2


class WAVEFORMATEX(ctypes.Structure):
    _pack_ = 1
    _fields_ = [("wFormatTag", ctypes.c_ushort), ("nChannels", ctypes.c_ushort), ("nSamplesPerSec", ctypes.c_uint32),
                ("nAvgBytesPerSec", ctypes.c_uint32), ("nBlockAlign", ctypes.c_ushort),
                ("wBitsPerSample", ctypes.c_ushort), ("cbSize", ctypes.c_ushort)]


class WAVEHDR(ctypes.Structure):
    _fields_ = [("lpData", ctypes.c_void_p), ("dwBufferLength", ctypes.c_uint32), ("dwBytesRecorded", ctypes.c_uint32),
                ("dwUser", ctypes.c_size_t), ("dwFlags", ctypes.c_uint32), ("dwLoops", ctypes.c_uint32),
                ("lpNext", ctypes.c_void_p), ("reserved", ctypes.c_size_t)]


def available():
    return os.name == "nt"


def _winmm():
    w = ctypes.WinDLL("winmm")
    H = ctypes.c_void_p
    P = ctypes.POINTER(WAVEHDR)
    w.waveInOpen.argtypes = [ctypes.POINTER(H), ctypes.c_uint, ctypes.POINTER(WAVEFORMATEX), ctypes.c_size_t,
                             ctypes.c_size_t, ctypes.c_uint32]
    for f in ("waveInPrepareHeader", "waveInUnprepareHeader", "waveInAddBuffer"):
        getattr(w, f).argtypes = [H, P, ctypes.c_uint]
    for f in ("waveInStart", "waveInStop", "waveInReset", "waveInClose"):
        getattr(w, f).argtypes = [H]
    for f in ("waveInOpen", "waveInPrepareHeader", "waveInUnprepareHeader", "waveInAddBuffer", "waveInStart",
              "waveInStop", "waveInReset", "waveInClose"):
        getattr(w, f).restype = ctypes.c_uint
    w.waveInGetNumDevs.restype = ctypes.c_uint
    return w


class MicRecorder:
    """Records the default microphone to a WAV file. on_level(t_epoch, dbfs) is called every 0.1 s
    from the audio thread."""

    def __init__(self, path, on_level=None):
        self.path, self.on_level = path, on_level
        self.w = _winmm()
        if self.w.waveInGetNumDevs() == 0:
            raise RuntimeError("No microphone found")
        fmt = WAVEFORMATEX(1, 1, RATE, RATE * 2, 2, 16, 0)
        self.h = ctypes.c_void_p()
        rc = self.w.waveInOpen(ctypes.byref(self.h), WAVE_MAPPER, ctypes.byref(fmt), 0, 0, 0)
        if rc:
            raise RuntimeError("Microphone unavailable (winmm error %d). Check Windows Settings > Privacy & "
                               "security > Microphone > 'Let desktop apps access your microphone'." % rc)
        self.wav = wave.open(path, "wb")
        self.wav.setnchannels(1)
        self.wav.setsampwidth(2)
        self.wav.setframerate(RATE)
        n = int(RATE * BUF_SEC) * 2
        self.bufs = [ctypes.create_string_buffer(n) for _ in range(NBUF)]
        self.hdrs = []
        for b in self.bufs:
            hd = WAVEHDR()
            hd.lpData = ctypes.cast(b, ctypes.c_void_p)
            hd.dwBufferLength = n
            self.w.waveInPrepareHeader(self.h, ctypes.byref(hd), ctypes.sizeof(hd))
            self.w.waveInAddBuffer(self.h, ctypes.byref(hd), ctypes.sizeof(hd))
            self.hdrs.append(hd)
        self.frames = 0
        self.running = True
        self.w.waveInStart(self.h)
        self.t_start = time.time()
        self.th = threading.Thread(target=self._run, daemon=True)
        self.th.start()

    def _take(self, hd):
        data = ctypes.string_at(hd.lpData, hd.dwBytesRecorded)
        if data:
            self.wav.writeframes(data)
            self.frames += len(data) // 2
            if self.on_level:
                a = array.array("h")
                a.frombytes(data[: len(data) // 2 * 2])
                rms = math.sqrt(sum(x * x for x in a) / max(1, len(a)))
                db = 20 * math.log10(max(rms, 1.0) / 32768.0)
                try:
                    self.on_level(self.t_start + self.frames / RATE, round(db, 1))
                except Exception:
                    pass

    def _run(self):
        i = 0
        while self.running:
            hd = self.hdrs[i]
            if hd.dwFlags & WHDR_DONE:
                self._take(hd)
                hd.dwFlags &= ~WHDR_DONE
                hd.dwBytesRecorded = 0
                if self.running:
                    self.w.waveInAddBuffer(self.h, ctypes.byref(hd), ctypes.sizeof(hd))
                i = (i + 1) % NBUF
            else:
                time.sleep(0.01)

    def stop(self):
        if not self.running:
            return
        self.running = False
        self.th.join(1)
        self.w.waveInStop(self.h)
        self.w.waveInReset(self.h)
        time.sleep(0.05)
        for hd in self.hdrs:
            if hd.dwFlags & WHDR_DONE and hd.dwBytesRecorded:
                self._take(hd)
            self.w.waveInUnprepareHeader(self.h, ctypes.byref(hd), ctypes.sizeof(hd))
        self.w.waveInClose(self.h)
        self.wav.close()


class WavPlayer:
    """Plays a WAV from any position (in 60 s chunks) with winsound; stop() is instant."""
    CHUNK = 60.0

    def __init__(self, path):
        import winsound
        self.ws = winsound
        self.path = path
        with wave.open(path, "rb") as w:
            self.rate, self.nframes = w.getframerate(), w.getnframes()
            self.params = w.getparams()
        self.dur = self.nframes / self.rate
        self.until = None
        self._k = 0

    def play_from(self, sec):
        self.stop()
        if sec < 0 or sec >= self.dur:
            return False
        a = int(sec * self.rate)
        n = int(min(self.CHUNK, self.dur - sec) * self.rate)
        self._k ^= 1
        tmp = os.path.join(tempfile.gettempdir(), "obdread_play_%d.wav" % self._k)
        with wave.open(self.path, "rb") as src, wave.open(tmp, "wb") as dst:
            src.setpos(a)
            dst.setparams(self.params)
            dst.writeframes(src.readframes(n))
        self.ws.PlaySound(tmp, self.ws.SND_FILENAME | self.ws.SND_ASYNC | self.ws.SND_NODEFAULT)
        self.until = sec + n / self.rate
        return True

    def stop(self):
        if self.until is not None:
            self.ws.PlaySound(None, 0)
        self.until = None
