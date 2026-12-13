"use client";

import { useCallback, useEffect, useRef, useState } from "react";

type Props = {
  onAudio: (blob: Blob, filename: string) => void;
  onError: (message: string) => void;
  disabled?: boolean;
};

const MIME_CANDIDATES = ["audio/webm;codecs=opus", "audio/webm", "audio/mp4", "audio/ogg"];
const EXT_BY_MIME: Record<string, string> = {
  "audio/webm": "voice.webm",
  "audio/mp4": "voice.m4a",
  "audio/ogg": "voice.ogg",
};

function pickMime(): string {
  if (typeof MediaRecorder === "undefined") return "";
  if (typeof MediaRecorder.isTypeSupported !== "function") return "";
  for (const candidate of MIME_CANDIDATES) {
    if (MediaRecorder.isTypeSupported(candidate)) return candidate;
  }
  return "";
}

/**
 * Hold to speak. Release to send the voice note.
 * Falls back to a clear error when the browser or device blocks the microphone.
 */
export default function MicButton({ onAudio, onError, disabled }: Props) {
  const [recording, setRecording] = useState(false);
  const [seconds, setSeconds] = useState(0);
  const [supported, setSupported] = useState(true);

  const recorderRef = useRef<MediaRecorder | null>(null);
  const streamRef = useRef<MediaStream | null>(null);
  const chunksRef = useRef<Blob[]>([]);
  const stopRequested = useRef(false);
  const startedAt = useRef(0);

  useEffect(() => {
    const ok =
      typeof navigator !== "undefined" &&
      !!navigator.mediaDevices?.getUserMedia &&
      typeof MediaRecorder !== "undefined";
    setSupported(ok);
  }, []);

  useEffect(() => {
    if (!recording) return;
    const timer = window.setInterval(() => {
      setSeconds(Math.floor((Date.now() - startedAt.current) / 1000));
    }, 250);
    return () => window.clearInterval(timer);
  }, [recording]);

  const release = useCallback(() => {
    streamRef.current?.getTracks().forEach((track) => track.stop());
    streamRef.current = null;
    recorderRef.current = null;
  }, []);

  const stop = useCallback(() => {
    const recorder = recorderRef.current;
    if (!recorder) return;
    if (recorder.state === "recording") {
      try {
        recorder.stop();
      } catch {
        release();
      }
    } else {
      release();
    }
    setRecording(false);
  }, [release]);

  const start = useCallback(async () => {
    if (disabled || recorderRef.current) return;
    if (!supported) {
      onError("Is browser mein microphone support nahi hai. Neeche text mode use karen.");
      return;
    }
    stopRequested.current = false;
    setSeconds(0);

    let stream: MediaStream;
    try {
      stream = await navigator.mediaDevices.getUserMedia({
        audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true },
      });
    } catch {
      onError("Microphone ki ijazat nahi mili. Browser settings mein allow karen, ya text mode use karen.");
      return;
    }

    // The finger may already be lifted while we were waiting for permission.
    if (stopRequested.current) {
      stream.getTracks().forEach((track) => track.stop());
      return;
    }

    const mimeType = pickMime();
    let recorder: MediaRecorder;
    try {
      recorder = mimeType ? new MediaRecorder(stream, { mimeType }) : new MediaRecorder(stream);
    } catch {
      stream.getTracks().forEach((track) => track.stop());
      onError("Recording shuru nahi ho saki. Dobara koshish karen.");
      return;
    }

    chunksRef.current = [];
    streamRef.current = stream;
    recorderRef.current = recorder;
    startedAt.current = Date.now();

    recorder.ondataavailable = (event: BlobEvent) => {
      if (event.data.size > 0) chunksRef.current.push(event.data);
    };

    recorder.onstop = () => {
      const type = recorder.mimeType || mimeType || "audio/webm";
      const base = type.split(";")[0];
      const blob = new Blob(chunksRef.current, { type: base });
      chunksRef.current = [];
      release();

      const heldMs = Date.now() - startedAt.current;
      if (blob.size < 1500 || heldMs < 400) {
        onError("Bohat choti awaz. Button dabaye rakhen aur poora jumla bolen.");
        return;
      }
      onAudio(blob, EXT_BY_MIME[base] ?? "voice.webm");
    };

    recorder.onerror = () => {
      release();
      setRecording(false);
      onError("Recording mein masla aaya. Dobara bolen.");
    };

    recorder.start(200);
    setRecording(true);
  }, [disabled, onAudio, onError, release, supported]);

  const handleDown = useCallback(
    (event: React.PointerEvent<HTMLButtonElement>) => {
      event.preventDefault();
      event.currentTarget.setPointerCapture?.(event.pointerId);
      void start();
    },
    [start]
  );

  const handleUp = useCallback(() => {
    stopRequested.current = true;
    stop();
  }, [stop]);

  return (
    <div className="mic-wrap">
      <button
        type="button"
        className={`mic${recording ? " recording" : ""}`}
        aria-label="Hold to speak"
        disabled={disabled}
        onPointerDown={handleDown}
        onPointerUp={handleUp}
        onPointerCancel={handleUp}
        onPointerLeave={handleUp}
        onContextMenu={(e) => e.preventDefault()}
      >
        <span aria-hidden="true">{recording ? "⏺" : "🎤"}</span>
      </button>

      <p className="mic-hint">
        {recording ? (
          <>
            Sun rahe hain… <span className="rec-time">{seconds}s</span>
          </>
        ) : (
          "Dabaye rakhen aur bolen"
        )}
      </p>
      <p className="mic-hint-urdu urdu">
        {recording ? "بول رہے ہیں…" : "بولنے کے لیے دبائیں"}
      </p>
    </div>
  );
}
