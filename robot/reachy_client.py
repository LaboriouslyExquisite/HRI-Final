#!/usr/bin/env python3
"""Dr. H3-A1TH robot client: makes the Reachy Mini react to the game server.

Runs on the Reachy Mini (or any machine that can reach its daemon). It connects to the
game server's /ws/robot websocket and turns game events into behaviour:

  * health/mood   -> antenna posture, breathing speed, worried looks
  * health_delta  -> a little celebration on +, a wince on -
  * say           -> speech (ElevenLabs "Dr.H3-A1TH" voice, or local TTS) through the robot speaker
                     + talking head motion
  * gaze          -> look at a station / the players / the dashboard
  * metronome     -> head-bob at 110 bpm during CPR
  * cue           -> instant reactions (CPR press tick, "ouch", EpiPen count)
  * outcome       -> win / lose / time-up / rescue endings

All motion is composed in one 30 Hz control loop with set_target(), so gestures,
gaze, breathing and the metronome blend instead of fighting over goto_target().

    python robot/reachy_client.py                      # server on this machine
    python robot/reachy_client.py --server ws://192.168.8.50:8090/ws/robot
    python robot/reachy_client.py --dry-run            # no robot: print what it would do
"""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import io
import json
import math
import os
import random
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
import uuid
import wave

import numpy as np

try:
    import websockets
except ImportError:  # pragma: no cover
    sys.exit("pip install websockets")

DEG = math.pi / 180.0


# =============================================================================
# Robot wrapper (real SDK or a printing mock)
# =============================================================================
def head_pose(x=0.0, y=0.0, z=0.0, roll=0.0, pitch=0.0, yaw=0.0):
    """4x4 pose; x/y/z in metres, angles in degrees (pitch>0 looks DOWN, yaw>0 looks LEFT)."""
    try:
        from reachy_mini.utils import create_head_pose
        return create_head_pose(x=x, y=y, z=z, roll=roll, pitch=pitch, yaw=yaw, mm=False, degrees=True)
    except Exception:
        from scipy.spatial.transform import Rotation as R
        m = np.eye(4)
        m[:3, :3] = R.from_euler("xyz", [roll, pitch, yaw], degrees=True).as_matrix()
        m[:3, 3] = [x, y, z]
        return m


class MockMini:
    """Stands in for ReachyMini in --dry-run mode."""

    class _Media:
        def play_sound(self, path):
            print(f"[mock] play_sound {os.path.basename(path)}")

    def __init__(self):
        self.media = self._Media()
        self._n = 0

    def set_target(self, head=None, antennas=None, body_yaw=None):
        self._n += 1
        if self._n % 90 == 0:  # every ~3 s
            ypr = np.degrees(np.arctan2(head[1, 0], head[0, 0])) if head is not None else 0
            print(f"[mock] set_target yaw={ypr:5.1f}° antennas={np.degrees(antennas).round(0) if antennas is not None else None}")

    def goto_target(self, head=None, antennas=None, duration=0.5, **kw):
        print(f"[mock] goto_target duration={duration}")

    def enable_motors(self):
        print("[mock] enable_motors")

    def goto_sleep(self):
        print("[mock] goto_sleep")


def connect_robot(args):
    if args.dry_run:
        return MockMini(), "mock"
    from reachy_mini import ReachyMini
    import reachy_mini
    kw = dict(media_backend=args.media_backend)
    if args.robot_host:
        kw.update(host=args.robot_host, connection_mode="network")
        if "REACHY_DAEMON_URL" not in os.environ:
            global DAEMON_URL
            DAEMON_URL = f"http://{args.robot_host}:8000"
    try:
        mini = ReachyMini(**kw)
    except TypeError:  # older SDKs without media_backend/connection_mode
        mini = ReachyMini()
    return mini, getattr(reachy_mini, "__version__", "?")


# =============================================================================
# Speech
# =============================================================================
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _load_dotenv(path: str) -> None:
    """KEY=value lines from .env into the environment (no python-dotenv needed on the robot)."""
    try:
        with open(path) as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    k, v = line.split("=", 1)
                    os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))
    except FileNotFoundError:
        pass


def _eleven_config() -> dict:
    """ElevenLabs settings: key from .env / environment, voice from config.json speech.voices."""
    _load_dotenv(os.path.join(ROOT, ".env"))
    try:
        with open(os.path.join(ROOT, "config.json")) as f:
            speech = json.load(f).get("speech", {})
    except Exception:
        speech = {}
    voices = speech.get("voices", {})
    name = os.environ.get("ELEVENLABS_VOICE", speech.get("voice", "Dr.H3-A1TH"))
    voice_id = os.environ.get("ELEVENLABS_VOICE_ID") or voices.get(name, name)
    return {"key": os.environ.get("ELEVENLABS_API_KEY", "").strip(), "name": name, "voice_id": voice_id,
            "model": os.environ.get("ELEVENLABS_MODEL", speech.get("model", "eleven_v4")),
            # live (unscripted) lines such as Ollama answers: a low-latency model, same voice
            "live_model": os.environ.get("ELEVENLABS_LIVE_MODEL", speech.get("live_model", "eleven_flash_v2_5")),
            "stability": float(speech.get("stability", 0.5)),
            "similarity": float(speech.get("similarity_boost", 0.75)),
            # speech-to-text for spoken Learn questions
            "stt_model": os.environ.get("ELEVENLABS_STT_MODEL", speech.get("stt_model", "scribe_v2")),
            "stt_language": speech.get("stt_language", "en")}


ELEVEN = _eleven_config()


class Listener:
    """Hold-to-talk on the robot mic: records between listen on/off, then ElevenLabs Scribe transcribes."""

    MAX_SECONDS = 15.0
    MIN_SECONDS = 0.4

    def __init__(self, mini):
        self.mini = mini
        self.on = False
        self.chunks: list = []
        self.thread = None
        self.started = 0.0

    def start(self) -> bool:
        if self.on:
            return True
        try:
            self.mini.media.start_recording()
        except Exception as e:
            print(f"[listen] could not start the mic: {e}")
            return False
        self.chunks, self.on, self.started = [], True, time.monotonic()
        self.thread = threading.Thread(target=self._pull, daemon=True)
        self.thread.start()
        print("[listen] recording")
        return True

    def _pull(self):
        while self.on and time.monotonic() - self.started < self.MAX_SECONDS:
            try:
                s = self.mini.media.get_audio_sample()
            except Exception:
                s = None
            if s is None:
                time.sleep(0.01)
                continue
            self.chunks.append(np.asarray(s, dtype=np.float32))
        self.on = False

    def stop(self) -> bytes | None:
        """Stop recording; returns 16-bit mono WAV bytes, or None if nothing usable was heard."""
        self.on = False
        if self.thread:
            self.thread.join(timeout=1.0)
        try:
            self.mini.media.stop_recording()
        except Exception:
            pass
        if not self.chunks:
            return None
        audio = np.concatenate([c.reshape(len(c), -1) for c in self.chunks]).mean(axis=1)
        try:
            rate = int(self.mini.media.get_input_audio_samplerate())
        except Exception:
            rate = 16000
        seconds = len(audio) / rate
        print(f"[listen] stopped: {seconds:.1f}s of audio")
        if seconds < self.MIN_SECONDS:
            return None
        return self.to_wav(audio, rate)

    @staticmethod
    def to_wav(audio, rate: int) -> bytes:
        peak = float(np.max(np.abs(audio))) or 1.0
        pcm = (audio / max(peak, 0.05) * 0.9 * 32767).astype("<i2")   # normalise quiet mics
        buf = io.BytesIO()
        with wave.open(buf, "wb") as w:
            w.setnchannels(1); w.setsampwidth(2); w.setframerate(rate)
            w.writeframes(pcm.tobytes())
        return buf.getvalue()

    # ------------------------------------------------------------ hands-free
    # Continuous listening with a simple energy voice-activity detector: an utterance starts when
    # the level rises well above the room's noise floor and ends after a short silence. While
    # busy() is true (robot talking, sound effect, waiting for an answer, game running) audio is
    # dropped so the robot never transcribes itself.
    PRE_ROLL = 0.4        # s of audio kept before the trigger, so first syllables aren't cut
    START_HOLD = 0.15     # s above threshold to count as speech
    END_SILENCE = 0.9     # s of quiet that ends an utterance
    MIN_SPEECH = 0.5      # s; shorter blips are ignored

    def start_auto(self, busy, on_utterance) -> bool:
        if getattr(self, "auto", False):
            return True
        if self.on:
            self.stop()
        try:
            self.mini.media.start_recording()
        except Exception as e:
            print(f"[listen] could not start the mic: {e}")
            return False
        self.auto, self.busy, self.on_utterance = True, busy, on_utterance
        threading.Thread(target=self._auto_loop, daemon=True).start()
        print("[listen] hands-free on")
        return True

    def stop_auto(self):
        if getattr(self, "auto", False):
            self.auto = False
            print("[listen] hands-free off")

    def _auto_loop(self):
        try:
            rate = int(self.mini.media.get_input_audio_samplerate())
        except Exception:
            rate = 16000
        debug = bool(os.environ.get("DRH3_VAD_DEBUG"))
        floor, pre, utt = 0.004, [], []
        loud = silent = 0.0
        speaking = False
        last_dbg = time.monotonic()
        while self.auto:
            try:
                s = self.mini.media.get_audio_sample()
            except Exception:
                s = None
            if s is None:
                time.sleep(0.01)
                continue
            x = np.asarray(s, dtype=np.float32)
            x = x.reshape(len(x), -1).mean(axis=1)
            if not len(x):
                continue
            dt = len(x) / rate
            level = float(np.sqrt(np.mean(x * x)))
            if self.busy():
                pre, utt, loud, silent, speaking = [], [], 0.0, 0.0, False
                self.in_speech = False
                continue
            start_thr = max(0.012, floor * 3.5)
            end_thr = max(0.008, floor * 2.0)
            if debug and time.monotonic() - last_dbg > 0.5:
                print(f"[vad] level={level:.4f} floor={floor:.4f} start>{start_thr:.4f} speaking={speaking}")
                last_dbg = time.monotonic()
            if not speaking:
                pre.append(x)
                while sum(len(c) for c in pre) / rate > self.PRE_ROLL:
                    pre.pop(0)
                if level > start_thr:
                    loud += dt
                    if loud >= self.START_HOLD:
                        speaking, utt, silent = True, list(pre), 0.0
                        self.in_speech = True
                else:
                    loud = 0.0
                    floor = 0.97 * floor + 0.03 * level      # track the room's background level
                continue
            utt.append(x)
            silent = silent + dt if level < end_thr else 0.0
            total = sum(len(c) for c in utt) / rate
            if silent >= self.END_SILENCE or total >= self.MAX_SECONDS:
                speaking, loud, pre = False, 0.0, []
                self.in_speech = False
                if total - silent >= self.MIN_SPEECH:
                    audio = np.concatenate(utt)
                    print(f"[listen] heard {total - silent:.1f}s of speech")
                    wav = self.to_wav(audio, rate)
                    if debug:
                        with open("/tmp/drh3_last_utterance.wav", "wb") as f:
                            f.write(wav)
                        np.save("/tmp/drh3_last_utterance_raw.npy", audio)
                    self.on_utterance(wav)
                utt = []
        try:
            self.mini.media.stop_recording()
        except Exception:
            pass

    @staticmethod
    def transcribe(wav_bytes: bytes) -> str:
        """ElevenLabs speech-to-text (plain urllib multipart, no SDK needed)."""
        if not ELEVEN["key"]:
            raise RuntimeError("no ELEVENLABS_API_KEY for speech-to-text")
        boundary = uuid.uuid4().hex
        parts = []
        for name, value in (("model_id", ELEVEN["stt_model"]), ("language_code", ELEVEN["stt_language"]),
                            ("tag_audio_events", "false")):
            if value:
                parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'.encode())
        parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="question.wav"\r\n'
                     f"Content-Type: audio/wav\r\n\r\n".encode() + wav_bytes + b"\r\n")
        parts.append(f"--{boundary}--\r\n".encode())
        req = urllib.request.Request(
            "https://api.elevenlabs.io/v1/speech-to-text", data=b"".join(parts), method="POST",
            headers={"xi-api-key": ELEVEN["key"], "Content-Type": f"multipart/form-data; boundary={boundary}"})
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.loads(r.read()).get("text", "").strip()


# Trigger phrase "Hey H3". Scribe writes it as "Hey H3", "Hey H three", "Hey Age three", "HH3", ...
# Trigger phrase "Hey H3". Scribe writes it as "Hey H3", "Hey H three", "Hey Age three", "HH3",
# and in a noisy room very often as "Page three"; kids also just say "Hey Reachy" ("Richie", "Ricci").
_H3 = (r"(?:(?:h|hh|age|aitch|each|edge|eight|8)\s*(?:3|three|tree)"
       r"|page\s*(?:3|three)"
       r"|reachy|reachie|reechy|richie|ritchie|richy|ricci)\b")
_WAKE = re.compile(
    r"^(?:(?:um|uh|so|okay|ok)\s+)?(?:(?:hey|hi|hay|heh|a|okay|ok|dr|doctor)\s+)?" + _H3 + r"\s*")
_WAKE_MID = re.compile(r"\b(?:hey|hi|hay|okay|ok|dr|doctor)\s+" + _H3 + r"\s*")


def split_wake(text: str) -> tuple[bool, str]:
    """(said the trigger phrase?, the rest of the sentence = the question)."""
    norm = re.sub(r"([a-z])(\d)", r"\1 \2", text.lower())
    norm = re.sub(r"[^a-z0-9' ]+", " ", norm)
    norm = re.sub(r"\s+", " ", norm).strip()
    m = _WAKE.match(norm)
    if not m:
        # in a noisy room the trigger often lands mid-clip ("... okay, hey H3, how do clots work?");
        # mid-sentence it needs the greeting word, and the last trigger wins
        hits = list(_WAKE_MID.finditer(norm))
        if not hits:
            return False, ""
        m = hits[-1]
    # keep the original casing/punctuation of the question part
    words_skipped = len(norm[:m.end()].split())
    orig = re.sub(r"([A-Za-z])(\d)", r"\1 \2", text)
    rest = re.split(r"\s+", re.sub(r"[-,.!?;:]+", lambda k: k.group(0) + " ", orig).strip())
    question = " ".join(rest[words_skipped:]).lstrip(" ,.!?;:-").strip()
    question = re.sub(r"\s+([,.!?;:])", r"\1", question)
    return True, question[:1].upper() + question[1:]


DAEMON_URL = os.environ.get("REACHY_DAEMON_URL", "http://localhost:8000")


def daemon_owns_speaker() -> bool:
    """True when the Reachy daemon holds the audio device (Reachy Mini Wireless)."""
    import urllib.request
    try:
        with urllib.request.urlopen(f"{DAEMON_URL}/api/media/status", timeout=3) as r:
            st = json.loads(r.read())
        return bool(st.get("available")) and not st.get("released") and not st.get("no_media")
    except Exception:
        return False


def daemon_play(sound: str) -> bool:
    """Play through the Reachy daemon, which owns the speaker on Reachy Mini Wireless.

    A built-in asset name (e.g. "wake_up.wav") is played directly; a local file is
    uploaded first (POST /api/media/sounds/upload) and then played by its daemon path.
    """
    import urllib.request
    import uuid
    try:
        target = sound
        if os.path.isabs(sound) and os.path.exists(sound):
            boundary = uuid.uuid4().hex
            name = "drh3_" + os.path.basename(sound)
            with open(sound, "rb") as f:
                data = f.read()
            body = (f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"{name}\"\r\n"
                    f"Content-Type: audio/wav\r\n\r\n").encode() + data + f"\r\n--{boundary}--\r\n".encode()
            req = urllib.request.Request(f"{DAEMON_URL}/api/media/sounds/upload", data=body, method="POST",
                                         headers={"Content-Type": f"multipart/form-data; boundary={boundary}"})
            with urllib.request.urlopen(req, timeout=10) as r:
                target = json.loads(r.read()).get("path", name)
        req = urllib.request.Request(f"{DAEMON_URL}/api/media/play_sound", method="POST",
                                     data=json.dumps({"file": target}).encode(),
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status == 200
    except Exception as e:
        print(f"[voice] daemon play_sound failed ({e})")
        return False


class Voice:
    """Text-to-speech to a wav file, played through the Reachy speaker."""

    def __init__(self, mini, enabled=True, voice_model=None):
        self.mini = mini
        self.tmp = tempfile.mkdtemp(prefix="drh3_tts_")
        self.engine = "none"
        self.voice_model = voice_model or os.environ.get("PIPER_MODEL")
        self.alsa_device = os.environ.get("DRH3_ALSA_DEVICE", "plughw:0,0")
        self.local = "none"   # offline engine, also the fallback if ElevenLabs fails
        self.use_daemon = daemon_owns_speaker()
        print(f"[voice] speaker: {'Reachy daemon ' + DAEMON_URL if self.use_daemon else 'SDK / aplay ' + self.alsa_device}")
        if enabled:
            if shutil.which("espeak-ng"):
                self.engine = "espeak-ng"
            elif shutil.which("piper") and self.voice_model and os.path.exists(self.voice_model):
                self.engine = "piper"
            elif shutil.which("espeak"):
                self.engine = "espeak"
            elif shutil.which("pico2wave"):
                self.engine = "pico2wave"
            self.local = self.engine
            if ELEVEN["key"]:
                self.engine = "elevenlabs"
        self.lock = threading.Lock()
        self.n = 0
        self.cache = os.path.join(ROOT, "audio_cache")

    # ---- ElevenLabs ---------------------------------------------------------
    def _eleven(self, text: str, live: bool = False) -> str:
        """ElevenLabs TTS as a cached 22 kHz wav (each line is generated only once)."""
        os.makedirs(self.cache, exist_ok=True)
        model = ELEVEN["live_model"] if live else ELEVEN["model"]
        tag = f"{ELEVEN['voice_id']}|{model}|{ELEVEN['stability']}|{ELEVEN['similarity']}|{text}"
        out = os.path.join(self.cache, "el_" + hashlib.sha1(tag.encode()).hexdigest()[:16] + ".wav")
        if os.path.exists(out):
            return out
        body = json.dumps({"text": text, "model_id": model,
                           "voice_settings": {"stability": ELEVEN["stability"],
                                              "similarity_boost": ELEVEN["similarity"]}}).encode()
        req = urllib.request.Request(
            f"https://api.elevenlabs.io/v1/text-to-speech/{ELEVEN['voice_id']}"
            # live lines: the streaming endpoint returns the same audio ~0.5 s sooner
            f"{'/stream' if live else ''}?output_format=pcm_22050",
            data=body, method="POST",
            headers={"xi-api-key": ELEVEN["key"], "Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=20) as r:
            pcm = r.read()
        if len(pcm) < 1000:
            raise RuntimeError("ElevenLabs returned almost no audio")
        tmp = out + f".{os.getpid()}.tmp"
        with wave.open(tmp, "wb") as w:
            w.setnchannels(1); w.setsampwidth(2); w.setframerate(22050)
            w.writeframes(pcm[: len(pcm) // 2 * 2])
        os.replace(tmp, out)
        return out

    def synth(self, text: str, live: bool = False) -> str | None:
        self.n += 1
        out = os.path.join(self.tmp, f"line{self.n % 8}.wav")
        engine = self.engine
        if engine == "elevenlabs":
            try:
                return self._eleven(text, live)
            except Exception as e:
                print(f"[voice] ElevenLabs failed ({e}); using {self.local} for this line")
                engine = self.local
        try:
            if engine == "piper":
                subprocess.run(["piper", "--model", self.voice_model, "--output_file", out],
                               input=text.encode(), check=True, capture_output=True, timeout=20)
            elif engine in ("espeak-ng", "espeak"):
                # slightly high pitch + quick rate = friendly robot doctor
                subprocess.run([engine, "-v", "en-us", "-s", "165", "-p", "60", "-w", out, text],
                               check=True, capture_output=True, timeout=20)
            elif engine == "pico2wave":
                subprocess.run(["pico2wave", "-l", "en-US", "-w", out, text], check=True,
                               capture_output=True, timeout=20)
            else:
                return None
            return out
        except Exception as e:  # pragma: no cover
            print("[voice] synth failed:", e)
            return None

    @staticmethod
    def wav_seconds(path: str) -> float:
        try:
            with wave.open(path) as w:
                return w.getnframes() / float(w.getframerate())
        except Exception:
            return 0.0

    def play(self, path: str) -> bool:
        # Reachy Mini Wireless: the daemon holds the speaker, so it must play our files
        if self.use_daemon:
            if daemon_play(path):
                print(f"[voice] played {os.path.basename(path)} via daemon")
                return True
        # Otherwise the SDK speaker first: the SDK holds the ALSA device open,
        # so a separate aplay on it fails with "Device or resource busy".
        try:
            if getattr(self.mini.media, "audio", True) is not None:
                self.mini.media.play_sound(path)
                return True
        except Exception as e:
            print(f"[voice] media.play_sound failed ({e}); trying the daemon")
        # Reachy Mini Wireless: the daemon holds the speaker, so ask it to play the file
        if daemon_play(path):
            return True
        command = ["aplay", "-D", self.alsa_device, path]
        print(f"[voice] playback command: {command}")
        try:
            process = subprocess.Popen(
                command,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                text=True,
            )
        except OSError as exc:
            print(f"[voice] playback failed to start: {exc}")
            return False
        threading.Thread(
            target=self._log_playback_result,
            args=(process, path),
            daemon=True,
        ).start()
        return True

    @staticmethod
    def _log_playback_result(process, path: str) -> None:
        try:
            _, stderr = process.communicate()
        except OSError as exc:
            print(f"[voice] playback monitoring failed for {os.path.basename(path)}: {exc}")
            return
        if process.returncode:
            detail = (stderr or "").strip()
            suffix = f": {detail}" if detail else ""
            print(
                f"[voice] aplay failed for {os.path.basename(path)} "
                f"(exit {process.returncode}){suffix}"
            )

    def say(self, text: str, live: bool = False) -> float:
        """Synthesize and start playing; returns the real duration (s), 0 if no TTS."""
        with self.lock:
            path = self.synth(text, live)
            if not path:
                return 0.0
            if not self.play(path):
                return 0.0
            return self.wav_seconds(path)

    def sound(self, name: str) -> None:
        """Built-in Reachy sound (wake_up.wav, dance1.wav, confused1.wav, count.wav, ...)."""
        if self.use_daemon or getattr(self.mini.media, "audio", True) is None:   # daemon owns the speaker
            daemon_play(name)
            return
        try:
            self.mini.media.play_sound(name)
        except Exception as e:
            print(f"[voice] sound {name} failed: {e}")


class Sfx:
    """Event sound effects (welcome jingle, chimes, fanfare) from ElevenLabs sound generation.

    Generated once from the prompts in config.json "sfx" and cached in audio_cache/. While an
    effect plays, `until` holds its end time so the robot's next spoken line waits for it.
    """

    def __init__(self, voice: Voice):
        self.voice = voice
        try:
            with open(os.path.join(ROOT, "config.json")) as f:
                cfg = json.load(f).get("sfx", {})
        except Exception:
            cfg = {}
        self.enabled = bool(cfg.get("enabled", True)) and voice.engine != "none"
        self.gain = float(cfg.get("gain", 0.8))
        self.sounds = cfg.get("sounds", {})
        self.files: dict[str, str] = {}
        self.until = 0.0   # time.monotonic() when the current effect ends

    def _path(self, name: str) -> str:
        s = self.sounds[name]
        tag = f"{s.get('prompt')}|{s.get('seconds')}|{self.gain}"
        return os.path.join(self.voice.cache, f"sfx_{name}_" + hashlib.sha1(tag.encode()).hexdigest()[:12] + ".wav")

    def _generate(self, name: str) -> str:
        out = self._path(name)
        if os.path.exists(out):
            return out
        s = self.sounds[name]
        body = {"text": s["prompt"], "prompt_influence": 0.5}
        if s.get("seconds"):
            body["duration_seconds"] = float(s["seconds"])
        req = urllib.request.Request(
            "https://api.elevenlabs.io/v1/sound-generation?output_format=pcm_22050",
            data=json.dumps(body).encode(), method="POST",
            headers={"xi-api-key": ELEVEN["key"], "Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=60) as r:
            raw = r.read()
        # sound generation returns interleaved stereo; mix down to mono like the voice
        a = np.frombuffer(raw[: len(raw) // 4 * 4], dtype="<i2").astype(np.float32).reshape(-1, 2)
        if len(a) < 2205:
            raise RuntimeError("ElevenLabs returned almost no audio")
        mono = np.clip(a.mean(axis=1) * self.gain, -32768, 32767).astype("<i2")
        os.makedirs(self.voice.cache, exist_ok=True)
        tmp = out + f".{os.getpid()}.tmp"
        with wave.open(tmp, "wb") as w:
            w.setnchannels(1); w.setsampwidth(2); w.setframerate(22050)
            w.writeframes(mono.tobytes())
        os.replace(tmp, out)
        return out

    def prepare(self) -> None:
        """Generate any missing effects in the background so the first game has them ready."""
        if not (self.enabled and ELEVEN["key"]):
            return

        def work():
            for name in self.sounds:
                try:
                    self.files[name] = self._generate(name)
                except Exception as e:
                    print(f"[sfx] {name}: generation failed ({e}); using fallback")
            print(f"[sfx] ready: {', '.join(sorted(self.files)) or 'none'}")

        threading.Thread(target=work, daemon=True).start()

    def play(self, name: str) -> None:
        """Play an effect now (or its built-in fallback). Never blocks the caller."""
        s = self.sounds.get(name)
        if not s or not self.enabled:
            return
        path = self.files.get(name)
        if path and os.path.exists(path):
            self.until = time.monotonic() + Voice.wav_seconds(path)
            self.voice.play(path)
        elif s.get("fallback"):
            self.voice.sound(s["fallback"])

    def wait(self) -> float:
        """Sleep until the current effect has finished; returns seconds waited."""
        left = self.until - time.monotonic()
        if left > 0:
            time.sleep(left)
            return left
        return 0.0


# =============================================================================
# Behaviour: one control loop that blends everything
# =============================================================================
def env(tau: float, dur: float) -> float:
    """Smooth 0 -> 1 -> 0 envelope over a gesture."""
    if tau <= 0 or tau >= dur:
        return 0.0
    return math.sin(math.pi * tau / dur) ** 2


# gesture name -> (duration s, function(tau) -> dict of offsets)
#   keys: roll, pitch, yaw (deg), z (m), ant (deg added to both), ant_split (deg, + right / - left)
def _g_nod(t):        return {"pitch": 10 * math.sin(2 * math.pi * 2.0 * t)}
def _g_shake(t):      return {"yaw": 14 * math.sin(2 * math.pi * 2.4 * t)}
def _g_tilt(t):       return {"roll": 16 * env(t, 1.4), "ant_split": 20 * env(t, 1.4)}
def _g_celebrate(t):  return {"pitch": -10 * env(t, 2.0), "z": 0.008 * abs(math.sin(2 * math.pi * 2 * t)),
                              "ant": 25 * env(t, 2.0), "ant_split": 40 * math.sin(2 * math.pi * 3 * t)}
def _g_perk(t):       return {"pitch": -6 * env(t, 0.9), "ant": 30 * env(t, 0.9)}
def _g_wince(t):      return {"pitch": -8 * env(t, 0.8), "roll": 8 * math.sin(2 * math.pi * 3 * t) * env(t, 0.8),
                              "ant": -55 * env(t, 0.8)}
def _g_worried(t):    return {"roll": 7 * math.sin(2 * math.pi * 0.9 * t), "pitch": 5 * env(t, 1.8),
                              "ant": -35 * env(t, 1.8)}
def _g_scan(t):       return {"yaw": 28 * math.sin(2 * math.pi * t / 2.6)}
def _g_bow(t):        return {"pitch": 18 * env(t, 1.8), "ant": -40 * env(t, 1.8)}
def _g_count(t):      return {"pitch": 7 * max(0.0, math.sin(2 * math.pi * 1.0 * t)), "ant_split": 0}
def _g_wake(t):       return {"pitch": -8 * env(t, 1.6), "roll": 12 * env(t, 0.8), "ant": 30 * env(t, 1.6)}
def _g_sad(t):        return {"pitch": 22 * min(1.0, t / 1.2), "ant": -70 * min(1.0, t / 1.2)}
def _g_look(t):       return {}


GESTURES = {
    "nod": (1.0, _g_nod), "shake": (1.25, _g_shake), "tilt": (1.4, _g_tilt), "celebrate": (2.0, _g_celebrate),
    "perk": (0.9, _g_perk), "wince": (0.8, _g_wince), "worried": (1.8, _g_worried), "scan": (2.6, _g_scan),
    "bow": (1.8, _g_bow), "count": (3.0, _g_count), "wake": (1.6, _g_wake), "sad": (4.0, _g_sad),
    "look": (0.1, _g_look),
}

MOOD_ANTENNAS = {  # base angle (deg), sway amplitude (deg), sway frequency (Hz)
    "calm": (15, 8, 0.35),
    "concerned": (-10, 6, 0.8),
    "urgent": (-35, 5, 3.5),
}


class HeadGuard:
    """Keeps every head pose lifted clear of the body and inside what the robot can reach.

    The head sits `lift_mm` above the SDK's neutral height and never goes below it. Tilting
    (pitch down, roll) adds a little more lift, because a tilted head dips its rim toward the
    body. Lifting shrinks how far the head can tilt, so each pose is checked with the SDK's own
    inverse kinematics; if it is out of reach the tilt is eased back toward level until it fits.
    """

    SCALES = (1.0, 0.85, 0.7, 0.55, 0.4, 0.25, 0.1, 0.0)

    def __init__(self, cfg_robot: dict | None = None):
        self.kin = None
        try:
            from reachy_mini.kinematics.analytical_kinematics import AnalyticalKinematics
            self.kin = AnalyticalKinematics(automatic_body_yaw=True)
        except Exception:
            pass   # mock / no SDK: clamps and lift still apply
        self.configure(cfg_robot or {})

    def configure(self, cfg_robot: dict):
        s = cfg_robot.get("head_safety", {})
        self.lift = float(s.get("lift_mm", 10)) / 1000
        self.tilt_lift = float(s.get("tilt_lift_mm_per_deg", 0.12)) / 1000
        self.max_extra = float(s.get("max_extra_lift_mm", 8)) / 1000
        self.max_pitch_down = float(s.get("max_pitch_down_deg", 22))
        self.max_pitch_up = float(s.get("max_pitch_up_deg", 25))
        self.max_roll = float(s.get("max_roll_deg", 20))

    def reachable(self, pose) -> bool:
        if self.kin is None:
            return True
        try:
            return bool(np.all(np.isfinite(self.kin.ik(pose))))
        except Exception:
            return False

    def pose(self, dz=0.0, roll=0.0, pitch=0.0, yaw=0.0):
        """Safe 4x4 head pose. dz is extra lift in metres (negative values are ignored)."""
        pitch = max(-self.max_pitch_up, min(self.max_pitch_down, pitch))
        roll = max(-self.max_roll, min(self.max_roll, roll))
        extra = max(0.0, min(self.max_extra, dz))
        for k in self.SCALES:
            p, r = pitch * k, roll * k
            z = self.lift + extra + self.tilt_lift * (max(p, 0.0) + abs(r))
            pose = head_pose(z=z, roll=r, pitch=p, yaw=yaw)
            if self.reachable(pose):
                return pose
        return head_pose(z=self.lift, yaw=max(-30.0, min(30.0, yaw)))


class Behaviour:
    def __init__(self, mini, voice: Voice, cfg_robot: dict, hz: int = 30):
        self.mini, self.voice = mini, voice
        self.hz = hz
        self.gaze_table = {}
        self.max_yaw = 25.0
        self.guard = HeadGuard()
        self.apply_config(cfg_robot or {})
        self.lock = threading.Lock()
        self.t0 = time.monotonic()
        # state
        self.phase = "IDLE"
        self.mood = "calm"
        self.health = 60.0
        self.paused = False
        self.gaze_target = (0.0, 0.0)      # yaw, pitch (deg, pitch>0 = down)
        self.gaze_now = [0.0, 0.0]
        self.gestures: list[tuple[str, float]] = []   # (name, start time)
        self.talk_until = 0.0
        self.metro_on, self.metro_bpm, self.metro_t0 = False, 110, 0.0
        self.tick_until = 0.0
        self.ant_now = np.array([0.0, 0.0])
        self.running = True
        self.errors = 0

    def apply_config(self, cfg_robot: dict):
        tbl = cfg_robot.get("station_gaze_deg", {})
        # config uses yaw>0 = robot's left, pitch>0 = UP (intuitive); SDK pitch>0 = down
        self.gaze_table = {k: (float(v.get("yaw", 0)), -float(v.get("pitch", 0))) for k, v in tbl.items()}
        self.max_yaw = float(cfg_robot.get("max_body_yaw_deg", 25)) + 30.0  # head can add ~30° on top
        self.hz = int(cfg_robot.get("control_hz", self.hz))
        self.guard.configure(cfg_robot)

    # ---------------------------------------------------------------- triggers
    def now(self):
        return time.monotonic() - self.t0

    def gesture(self, name: str):
        if name not in GESTURES:
            return
        with self.lock:
            # replace any running copy of the same gesture; keep at most 2 overlays
            self.gestures = [g for g in self.gestures if g[0] != name][-1:] + [(name, self.now())]

    def look(self, target):
        if isinstance(target, (list, tuple)):
            yaw, pitch = float(target[0]), -float(target[1])
        else:
            yaw, pitch = self.gaze_table.get(target or "players", self.gaze_table.get("players", (0.0, 0.0)))
        yaw = max(-self.max_yaw, min(self.max_yaw, yaw))
        with self.lock:
            self.gaze_target = (yaw, pitch)

    def talk(self, seconds: float):
        with self.lock:
            self.talk_until = max(self.talk_until, self.now() + seconds)

    def metronome(self, on: bool, bpm: float = 110):
        with self.lock:
            self.metro_on, self.metro_bpm, self.metro_t0 = on, float(bpm or 110), self.now()

    def tick(self):
        with self.lock:
            self.tick_until = self.now() + 0.12

    # ---------------------------------------------------------------- control loop
    def compose(self, t: float):
        with self.lock:
            gaze_t, gestures = self.gaze_target, list(self.gestures)
            mood, health, phase, paused = self.mood, self.health, self.phase, self.paused
            talking = t < self.talk_until
            metro = self.metro_on and not paused
            tick = t < self.tick_until
        # smooth gaze (first-order filter, ~0.35 s time constant)
        a = 1.0 - math.exp(-1.0 / (self.hz * 0.35))
        self.gaze_now[0] += (gaze_t[0] - self.gaze_now[0]) * a
        self.gaze_now[1] += (gaze_t[1] - self.gaze_now[1]) * a
        roll, pitch, yaw, z = 0.0, self.gaze_now[1], self.gaze_now[0], 0.0
        ant, split = 0.0, 0.0

        active = phase not in ("IDLE", "END")
        # breathing: faster and shallower as health drops
        h = max(0.0, min(100.0, health)) / 100.0
        br_f = 0.22 + (1.0 - h) * 0.55 if active else 0.18
        z += 0.002 * (1 + math.sin(2 * math.pi * br_f * t))   # breathing only rises above the lift
        # mood antennas
        base, amp, f = MOOD_ANTENNAS.get(mood, MOOD_ANTENNAS["calm"]) if active else (5, 6, 0.2)
        ant += base + amp * math.sin(2 * math.pi * f * t)
        if mood == "urgent" and active:
            pitch += 3.0                                   # leans in, anxious
            yaw += 1.5 * math.sin(2 * math.pi * 1.7 * t)   # small restless look
        if phase == "IDLE":
            yaw += 10 * math.sin(2 * math.pi * t / 9.0)    # idle look-around
        # talking: quick small bobs + antenna flicks
        if talking:
            pitch += 2.2 * math.sin(2 * math.pi * 4.1 * t) * (0.6 + 0.4 * math.sin(2 * math.pi * 0.7 * t))
            roll += 1.5 * math.sin(2 * math.pi * 1.3 * t)
            split += 6 * math.sin(2 * math.pi * 2.3 * t)
        # CPR metronome: sharp downward head-bob on every beat
        if metro:
            ph = ((t - self.metro_t0) * self.metro_bpm / 60.0) % 1.0
            bob = math.exp(-ph * 9.0)
            pitch += 7 * bob
            ant += 12 * bob
        if tick:
            split += 15
        # gesture overlays
        keep = []
        for name, t_start in gestures:
            dur, fn = GESTURES[name]
            tau = t - t_start
            if tau < dur:
                keep.append((name, t_start))
                o = fn(tau)
                roll += o.get("roll", 0); pitch += o.get("pitch", 0); yaw += o.get("yaw", 0)
                z += o.get("z", 0); ant += o.get("ant", 0); split += o.get("ant_split", 0)
        with self.lock:
            self.gestures = [g for g in self.gestures if g in keep or g[1] > t]
        if paused:
            roll *= 0.3
        # safety: yaw clamp here; lift, tilt limits and reachability in HeadGuard
        yaw = max(-self.max_yaw, min(self.max_yaw, yaw))
        right = max(-80, min(80, ant + split)) * DEG
        left = max(-80, min(80, ant - split)) * DEG
        target = np.array([right, left])
        self.ant_now += (target - self.ant_now) * min(1.0, a * 2.5)
        return self.guard.pose(dz=z, roll=roll, pitch=pitch, yaw=yaw), self.ant_now.copy()

    def loop(self):
        period = 1.0 / self.hz
        nxt = time.monotonic()
        while self.running:
            t = self.now()
            try:
                head, ant = self.compose(t)
                self.mini.set_target(head=head, antennas=ant)
                self.errors = 0
            except Exception as e:
                self.errors += 1
                if self.errors in (1, 50, 500):
                    print(f"[robot] set_target error ({self.errors}): {e}")
            nxt += period
            time.sleep(max(0.0, nxt - time.monotonic()))
            if time.monotonic() - nxt > 0.5:
                nxt = time.monotonic()


# =============================================================================
# Game protocol
# =============================================================================
OUTCOME_REACTION = {
    "win": ("nod", None),              # calm "good job", no cheering
    "lose": ("sad", "go_sleep.wav"),
    "timeup": ("worried", "impatient1.wav"),
    "rescue": ("nod", None),
}


class Client:
    def __init__(self, args, mini, sdk_version):
        self.args = args
        self.mini = mini
        self.voice = Voice(mini, enabled=not args.no_audio, voice_model=args.piper_model)
        self.sfx = Sfx(self.voice)
        self.sfx.prepare()
        self.beh = Behaviour(mini, self.voice, {})
        self.listener = Listener(mini)
        self.listen_block_until = 0.0      # monotonic; hands-free ignores the mic until then
        self.armed_until = 0.0             # after a bare "Hey H3": the next utterance is the question
        self.handsfree_on = False          # dashboard hands-free switch (wake word always listening)
        self.button_shot = False           # dashboard "Hey H3" button: listen for ONE question, then mic off
        self.sdk_version = sdk_version
        self.ws = None
        self.loop = None

    def mic_log(self, level: str, msg: str):
        """Mic events for the dashboard Log tab (level: ok / info / warn / error)."""
        if self.loop:
            asyncio.run_coroutine_threadsafe(self.send({"type": "listen_log", "level": level, "msg": msg}), self.loop)

    async def send(self, obj):
        if self.ws is not None:
            try:
                await self.ws.send(json.dumps(obj))
            except Exception:
                pass

    def _speak_thread(self, line_id, text, est, live=False):
        if self.voice.engine == "elevenlabs" and self.sfx.until > time.monotonic():
            self.voice.synth(text, live)    # fetch/cache the line while the sound effect is still playing
        waited = self.sfx.wait()      # never talk over the welcome jingle / chimes
        dur = self.voice.say(text, live)    # cached now, so this starts immediately
        if dur > 0:
            self.beh.talk(dur)
            if self.loop:
                # duration includes the effect we waited for, so the game doesn't move on early
                asyncio.run_coroutine_threadsafe(
                    self.send({"type": "speech", "id": line_id, "duration": round(dur + waited, 2)}), self.loop)

    def _heard_thread(self):
        result = {"type": "heard", "text": "", "error": None}
        try:
            wav = self.listener.stop()
            if wav is None:
                result["error"] = "I didn't catch that. Hold the button while you speak."
            else:
                t0 = time.monotonic()
                result["text"] = Listener.transcribe(wav)
                print(f"[listen] transcribed in {time.monotonic() - t0:.1f}s: {result['text']!r}")
                if not result["text"]:
                    result["error"] = "I couldn't hear any words. Try again a bit louder."
        except Exception as e:
            print(f"[listen] transcription failed: {e}")
            self.mic_log("warn", f"Speech-to-text failed: {e}")
            result["error"] = f"Speech-to-text failed: {e}"
        if self.loop:
            asyncio.run_coroutine_threadsafe(self.send(result), self.loop)

    # ------------------------------------------------------------ hands-free "Hey H3"
    ARMED_SECONDS = 8.0          # after "Hey H3" alone, how long the robot waits for the question
    BUTTON_SECONDS = 10.0        # after the dashboard button, how long to wait for the student to start talking
    ANSWER_WAIT = 25.0           # max time to stay quiet while Ollama answers

    def _listen_busy(self) -> bool:
        now = time.monotonic()
        b = self.beh
        return (now < self.listen_block_until or now < self.sfx.until
                or b.now() < b.talk_until + 0.6)          # robot is (or just was) talking
        # (also listens mid-game: "Hey H3" questions pause the round while Reachy answers)

    def _on_utterance(self, wav: bytes):
        self.listen_block_until = time.monotonic() + self.ANSWER_WAIT   # don't stack utterances
        button = self.button_shot                        # speech started inside the button window
        armed = button or time.monotonic() < self.armed_until   # judged when speech ended, not after transcription
        if button:
            self.button_shot = False
            self._end_button_listen()                    # one question per tap: mic off again
        threading.Thread(target=self._auto_heard_thread, args=(wav, armed, button), daemon=True).start()

    def _end_button_listen(self):
        if not self.handsfree_on:
            self.listener.stop_auto()

    def _button_timeout(self):
        if self.button_shot and getattr(self.listener, "in_speech", False):
            threading.Timer(1.0, self._button_timeout).start()   # still talking: wait for the end
            return
        if self.button_shot and time.monotonic() >= self.armed_until:
            self.button_shot = False
            self.armed_until = 0.0
            self._end_button_listen()
            print("[listen] button: no question heard, mic off")
            self.mic_log("info", "No question heard after the button. Tap it again to ask.")

    def _auto_heard_thread(self, wav: bytes, armed: bool, button: bool = False):
        try:
            text = Listener.transcribe(wav)
        except Exception as e:
            print(f"[listen] transcription failed: {e}")
            self.mic_log("warn", f"Speech-to-text failed: {e}")
            self.listen_block_until = 0.0
            if button and self.loop:
                asyncio.run_coroutine_threadsafe(self.send(
                    {"type": "heard", "text": "", "error": "I couldn't understand that. Tap the button and ask again."}), self.loop)
            return
        woke, question = split_wake(text)
        print(f"[listen] heard {text!r} wake={woke} armed={armed} button={button}")
        if button and len(question.split()) < 2:
            question = text.strip()                  # button already woke it; "Hey H3" not needed
        if not woke and armed:
            question = text.strip()
        if not woke and not armed:
            self.mic_log("ok", f"Heard (no “Hey H3”, ignored): {text[:200]!r}" if text else "Heard sound, no words")
            self.listen_block_until = 0.0            # not for us: keep listening
            return
        self.mic_log("ok", f"Heard: {text[:200]!r}")
        if len(question.split()) < 2 and button:
            self.listen_block_until = 0.0
            if self.loop:
                asyncio.run_coroutine_threadsafe(self.send(
                    {"type": "heard", "text": "", "error": "I didn't catch a question. Tap the button and ask again."}), self.loop)
            return
        if len(question.split()) < 2:
            # just "Hey H3": perk up and wait for the question
            self.armed_until = time.monotonic() + self.ARMED_SECONDS
            self.listen_block_until = 0.0
            self.beh.look("players")
            self.beh.gesture("perk")
            if self.loop:
                asyncio.run_coroutine_threadsafe(self.send({"type": "heard", "text": "", "wake": True}), self.loop)
            return
        self.armed_until = 0.0
        self.beh.look("players")
        self.beh.gesture("nod")
        if self.loop:
            asyncio.run_coroutine_threadsafe(
                self.send({"type": "heard", "text": question, "auto": True}), self.loop)

    def handle(self, m: dict):
        typ = m.get("type")
        b = self.beh
        if typ == "config":
            b.apply_config(m.get("robot", {}))
            b.metro_bpm = m.get("metronome_bpm", b.metro_bpm)
        elif typ == "say":
            text, gaze, gesture = m.get("text", ""), m.get("gaze"), m.get("gesture")
            speaker = m.get("speaker", "robot")
            print(f"[speech] command id={m.get('id', 'unknown')} speaker={speaker} chars={len(text)}")
            if m.get("id") == "education":
                self.listen_block_until = 0.0    # the answer is here; talk_until now keeps the mic quiet
            if gaze:
                b.look(gaze)
            if gesture:
                b.gesture(gesture)
            if text:
                est = float(m.get("duration", 2.0))
                if speaker in ("robot", "both") and self.voice.engine != "none":
                    if self.sfx.until <= time.monotonic():
                        b.talk(est)   # start moving immediately; refined when the wav is ready
                    threading.Thread(target=self._speak_thread, args=(m.get("id"), text, est, bool(m.get("live"))), daemon=True).start()
                else:
                    b.talk(est)   # the dashboard speaks; robot still "talks" with its body
        elif typ == "gesture":
            if m.get("gaze"):
                b.look(m["gaze"])
            b.gesture(m.get("name", "nod"))
        elif typ == "gaze":
            b.look(m.get("target", "players"))
        elif typ == "listen_release":
            self.listen_block_until = 0.0
        elif typ == "listen_auto":
            self.handsfree_on = bool(m.get("on"))
            if m.get("on"):
                ok = self.listener.start_auto(self._listen_busy, self._on_utterance)
                self.mic_log("info" if ok else "error",
                             "Hands-free listening on (Reachy mic)" if ok else "Could not start Reachy's microphone")
            else:
                self.listener.stop_auto()
                ok = False
            if self.loop:
                asyncio.run_coroutine_threadsafe(self.send({"type": "listen_auto", "on": ok}), self.loop)
        elif typ == "listen_arm":
            # dashboard "Hey H3" button: the next thing said into the robot mic is the question
            # Without the hands-free switch, the mic is on only for this one question.
            ok = self.listener.start_auto(self._listen_busy, self._on_utterance)
            if ok:
                self.button_shot = True
                self.armed_until = time.monotonic() + self.BUTTON_SECONDS
                self.listen_block_until = 0.0
                threading.Timer(self.BUTTON_SECONDS + 0.5, self._button_timeout).start()
                print("[listen] button: listening for one question")
                b.look("players")
                b.gesture("perk")
            if self.loop:
                asyncio.run_coroutine_threadsafe(self.send(
                    {"type": "heard", "text": "", "wake": True} if ok else
                    {"type": "heard", "text": "", "error": "The robot microphone is not available."}), self.loop)
        elif typ == "listen":
            if getattr(self.listener, "auto", False):
                pass                       # hands-free is on; the button is not used
            elif m.get("on"):
                b.look("players")
                b.gesture("perk")          # visibly "listening"
                if not self.listener.start() and self.loop:
                    asyncio.run_coroutine_threadsafe(self.send(
                        {"type": "heard", "text": "", "error": "The robot microphone is not available."}), self.loop)
            elif self.listener.on or self.listener.chunks:
                threading.Thread(target=self._heard_thread, daemon=True).start()
        elif typ == "metronome":
            b.metronome(bool(m.get("on")), m.get("bpm", 110))
        elif typ == "cue":
            name = m.get("name")
            if name == "cpr_press":
                b.tick()
            elif name == "ouch":
                b.gesture("wince")
                self.voice.sound("confused1.wav")
            elif name == "count_start":
                b.gesture("count")
                self.voice.sound("count.wav")
        elif typ == "mood":
            prev = b.mood
            b.mood = m.get("mood", "calm")
            b.health = float(m.get("health", b.health))
            if ["calm", "concerned", "urgent"].index(b.mood) > ["calm", "concerned", "urgent"].index(prev):
                b.gesture("worried")
        elif typ == "health_delta":
            d = float(m.get("delta", 0))
            b.health = float(m.get("health", b.health))
            if d >= 5:
                b.gesture("celebrate")
            elif d > 0:
                b.gesture("perk")
            elif d < 0:
                b.gesture("wince")
        elif typ == "state":
            b.health = float(m.get("health", b.health))
            b.mood = m.get("mood", b.mood)
            b.phase = m.get("phase", b.phase)
            b.paused = bool(m.get("paused", False))
        elif typ == "phase":
            b.phase = m.get("phase", b.phase)
            if b.phase in ("INTRO", "DEBRIEF", "STORY"):
                b.look("players")
            elif b.phase == "PRACTICE":       # story mode: one-minute practice round
                self.sfx.play("challenge")
            elif b.phase == "ACTIVE":         # every condition is live now
                self.sfx.play("challenge")
            elif b.phase == "BRIEF":          # older sequential server
                b.look("players")
                b.metronome(False)
                self.sfx.play("challenge")
            elif b.phase == "SUCCESS":
                self.sfx.play("success")
        elif typ == "sfx":                    # e.g. a condition treated
            self.sfx.play(m.get("name", "success"))
        elif typ == "pause":
            b.paused = bool(m.get("on"))
            if b.paused:
                b.look("dashboard")
                b.metronome(False)
        elif typ == "reset":                     # operator stopped the game
            b.metronome(False)
            b.phase, b.mood, b.health, b.paused = "IDLE", "calm", 60.0, False
            with b.lock:
                b.gestures = []
            b.look("players")
        elif typ == "start":
            b.phase = "INTRO"
            b.mood, b.health = "calm", 60.0
            b.look("players")
            b.gesture("wake")
            if self.sfx.enabled:
                self.sfx.play("welcome")
            else:
                self.voice.sound("wake_up.wav")
        elif typ == "outcome":
            g, snd = OUTCOME_REACTION.get(m.get("outcome"), ("nod", None))
            b.metronome(False)
            b.look("players")
            b.gesture(g)
            if self.sfx.enabled and m.get("outcome") in self.sfx.sounds:
                self.sfx.play(m.get("outcome"))
            elif snd:
                self.voice.sound(snd)
        elif typ in ("end", "reset"):
            b.metronome(False)
            b.phase = "END" if typ == "end" else "IDLE"
            b.mood = "calm"
            b.look("players")
        elif typ == "ping":
            return {"type": "pong", "sent": m.get("sent")}
        return None

    async def run(self):
        self.loop = asyncio.get_running_loop()
        threading.Thread(target=self.beh.loop, daemon=True).start()
        backoff = 1.0
        while True:
            try:
                async with websockets.connect(self.args.server, ping_interval=10, ping_timeout=10,
                                              max_size=2 ** 20) as ws:
                    self.ws = ws
                    backoff = 1.0
                    print(f"[client] connected to {self.args.server}")
                    await self.send({"type": "hello", "name": os.uname().nodename if hasattr(os, "uname") else "reachy",
                                     "sdk": self.sdk_version, "tts": self.voice.engine,
                                     "dry_run": bool(self.args.dry_run), "host": self.args.robot_host or "localhost"})
                    async for raw in ws:
                        try:
                            msg = json.loads(raw)
                        except ValueError:
                            continue
                        if self.args.verbose and msg.get("type") not in ("state",):
                            print("[game]", msg)
                        reply = self.handle(msg)
                        if reply:
                            await self.send(reply)
            except (OSError, websockets.exceptions.WebSocketException) as e:
                print(f"[client] server not reachable ({e.__class__.__name__}); retrying in {backoff:.0f}s")
            finally:
                self.ws = None
                self.beh.metronome(False)
            await asyncio.sleep(backoff)
            backoff = min(5.0, backoff * 1.5)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--server", default=os.environ.get("DRH3_SERVER", "ws://localhost:8090/ws/robot"))
    ap.add_argument("--robot-host", default=os.environ.get("REACHY_HOST"),
                    help="daemon host if not running on the robot itself (e.g. 192.168.8.122)")
    ap.add_argument("--media-backend", default=os.environ.get("REACHY_MEDIA", "default"),
                    help="default | no_media | local | webrtc ...")
    ap.add_argument("--piper-model", default=None, help="optional .onnx voice for piper TTS")
    ap.add_argument("--no-audio", action="store_true", help="no robot speech (dashboard speaks)")
    ap.add_argument("--dry-run", action="store_true", help="no robot: print actions instead")
    ap.add_argument("--verbose", "-v", action="store_true")
    args = ap.parse_args()

    # Only one client may drive the robot: two would send conflicting head targets and shake it.
    if not args.dry_run:
        import fcntl
        _lock = open(os.path.join(tempfile.gettempdir(), "drh3_robot_client.lock"), "w")
        try:
            fcntl.flock(_lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            sys.exit("[client] another robot client is already running; stop it first (pkill -f reachy_client.py)")
    mini, ver = connect_robot(args)
    print(f"[client] robot ready (sdk {ver}); voice engine: ", end="")
    client = Client(args, mini, ver)
    print(client.voice.engine + (f" (voice {ELEVEN['name']} = {ELEVEN['voice_id']}, fallback {client.voice.local})"
                                 if client.voice.engine == "elevenlabs" else ""))
    try:
        if hasattr(mini, "enable_motors"):
            mini.enable_motors()
        mini.goto_target(head=client.beh.guard.pose(), antennas=np.deg2rad([10, 10]), duration=1.5)
        time.sleep(1.6)
    except Exception as e:
        print("[client] could not move to start pose:", e)
    try:
        asyncio.run(client.run())
    except KeyboardInterrupt:
        pass
    finally:
        client.beh.running = False
        time.sleep(0.1)
        try:
            mini.goto_target(head=client.beh.guard.pose(), antennas=np.deg2rad([0, 0]), duration=1.0)
            time.sleep(1.0)
        except Exception:
            pass
        print("[client] bye")
        sys.stdout.flush()
        os._exit(0)   # SDK background threads can keep the interpreter alive


if __name__ == "__main__":
    main()
