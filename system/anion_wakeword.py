#!/usr/bin/env python3
"""
anion_wakeword.py — Local wake-word listener using openwakeword.
Reads from an `arecord` subprocess to avoid PyAudio/PortAudio dependency.
When the wake word is detected, it signals the HTTP bridge or triggers the pipeline.
"""

import logging
import subprocess
import time
import urllib.request

import numpy as np
import openwakeword
from openwakeword.model import Model

logging.basicConfig(level=logging.INFO, format="[wakeword] %(message)s")

WAKE_WORD_MODEL = "hey_jarvis_v0.1"
THRESHOLD = 0.5
HTTP_BRIDGE_PORT = 9120

def trigger_wake():
    """Send a trigger to the bridge so it signals the UI to start listening."""
    logging.info("Wake word detected! Triggering Anion...")
    try:
        req = urllib.request.Request(
            f"http://127.0.0.1:{HTTP_BRIDGE_PORT}/api/stt/trigger",
            method="POST"
        )
        urllib.request.urlopen(req, timeout=1)
    except Exception as e:
        logging.error(f"Failed to trigger bridge: {e}")

def main():
    logging.info(f"Loading openwakeword model: {WAKE_WORD_MODEL}...")
    try:
        paths = [p for p in openwakeword.get_pretrained_model_paths() if WAKE_WORD_MODEL in p]
        owwModel = Model(wakeword_model_paths=paths)
    except Exception as e:
        logging.error(f"Failed to load model: {e}")
        return

    logging.info("Starting ALSA arecord stream (16kHz, 16-bit, mono)...")

    # 16000 Hz, 16-bit little-endian, 1 channel, raw format, using PulseAudio
    cmd = ["arecord", "-D", "pulse", "-q", "-f", "S16_LE", "-r", "16000", "-c", "1", "-t", "raw"]

    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)

    chunk_size = 1280  # samples
    bytes_per_sample = 2
    read_size = chunk_size * bytes_per_sample

    logging.info(f"Listening for '{WAKE_WORD_MODEL}'...")

    try:
        while True:
            raw_data = proc.stdout.read(read_size)
            if not raw_data:
                break

            # Convert raw bytes to numpy array
            audio_data = np.frombuffer(raw_data, dtype=np.int16)

            # Predict
            prediction = owwModel.predict(audio_data)

            # Prediction is a dict like {'hey_jarvis_v0.1': 0.8}
            for model_name, score in prediction.items():
                if score > THRESHOLD:
                    trigger_wake()
                    # Reset internal state to avoid rapid re-triggering
                    owwModel.reset()
                    # Sleep briefly to avoid overlapping triggers
                    time.sleep(2.0)

    except KeyboardInterrupt:
        logging.info("Stopping...")
    finally:
        proc.terminate()
        proc.wait()

if __name__ == "__main__":
    main()
