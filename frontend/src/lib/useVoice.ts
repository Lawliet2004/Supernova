import { useCallback, useEffect, useRef, useState } from "react";

export type RecorderState = "idle" | "recording" | "unsupported" | "denied";

/** Push-to-talk recorder built on MediaRecorder. */
export function useRecorder(maxSeconds = 60) {
  const [state, setState] = useState<RecorderState>(() =>
    typeof window !== "undefined" && "MediaRecorder" in window && navigator.mediaDevices
      ? "idle"
      : "unsupported",
  );
  const recRef = useRef<MediaRecorder | null>(null);
  const resolveRef = useRef<((b: Blob | null) => void) | null>(null);
  const timerRef = useRef<number | null>(null);

  const stop = useCallback((): Promise<Blob | null> => {
    const rec = recRef.current;
    if (!rec || rec.state === "inactive") return Promise.resolve(null);
    return new Promise((resolve) => {
      resolveRef.current = resolve;
      rec.stop();
    });
  }, []);

  const start = useCallback(async () => {
    if (state === "unsupported") return;
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      const mime = ["audio/webm;codecs=opus", "audio/webm", "audio/mp4"].find((m) =>
        MediaRecorder.isTypeSupported(m),
      );
      const rec = new MediaRecorder(stream, mime ? { mimeType: mime } : undefined);
      const chunks: Blob[] = [];
      rec.ondataavailable = (e) => e.data.size && chunks.push(e.data);
      rec.onstop = () => {
        stream.getTracks().forEach((t) => t.stop());
        if (timerRef.current) window.clearTimeout(timerRef.current);
        setState("idle");
        const blob = chunks.length ? new Blob(chunks, { type: rec.mimeType || "audio/webm" }) : null;
        resolveRef.current?.(blob);
        resolveRef.current = null;
      };
      recRef.current = rec;
      rec.start();
      setState("recording");
      timerRef.current = window.setTimeout(() => void stop(), maxSeconds * 1000);
    } catch {
      setState("denied");
    }
  }, [state, stop, maxSeconds]);

  useEffect(() => () => void stop(), [stop]);

  return { state, start, stop };
}

/** Plays one audio clip at a time; any new clip or explicit cancel interrupts the old one. */
export function usePlayer() {
  const audioRef = useRef<HTMLAudioElement | null>(null);
  const urlRef = useRef<string | null>(null);
  const [playing, setPlaying] = useState(false);

  const cancel = useCallback(() => {
    audioRef.current?.pause();
    audioRef.current = null;
    if (urlRef.current) URL.revokeObjectURL(urlRef.current);
    urlRef.current = null;
    setPlaying(false);
  }, []);

  const play = useCallback(
    async (blob: Blob) => {
      cancel();
      const url = URL.createObjectURL(blob);
      const audio = new Audio(url);
      urlRef.current = url;
      audioRef.current = audio;
      audio.onended = cancel;
      setPlaying(true);
      try {
        await audio.play();
      } catch {
        cancel();
      }
    },
    [cancel],
  );

  useEffect(() => cancel, [cancel]);
  return { play, cancel, playing };
}
