import { useEffect, useRef, useState } from "react";
import { errorMessage } from "../lib/api";
import { openLevelMeter, type LevelMeter } from "../lib/micLevel";
import { createSpeechDetector, type VoiceLevel } from "../lib/speechDetector";
import { transcribe, type Transcript } from "../lib/voice";

/** A recording ends at this length. A longer one cannot be turned into text. */
export const MAX_RECORDING_SECONDS = 30;
// Once the user has spoken, a pause this long ends the recording.
const PAUSE_SECONDS = 1.5;
// A recording in which nobody has spoken by this time is dropped.
const NO_SPEECH_SECONDS = 8;

/** "starting" is the wait for the browser, which may be asking to use the microphone. */
export type VoiceState = "idle" | "starting" | "recording" | "transcribing";

// Tried in this order. The first one the browser can record is used.
const RECORDING_TYPES = [
  "audio/webm;codecs=opus",
  "audio/webm",
  "audio/mp4",
  "audio/ogg;codecs=opus",
];

// How often the microphone's level and the time on screen are checked, in milliseconds.
const TICK = 100;

const NOTHING_HEARD = "I did not hear anything. Press the microphone and speak.";

interface Recording {
  stream: MediaStream;
  recorder: MediaRecorder;
  timer: number;
  /** null in a browser that cannot measure the microphone. The user then stops by hand. */
  meter: LevelMeter | null;
}

/** False in a browser that cannot record from the microphone. */
const isSupported = () =>
  typeof MediaRecorder !== "undefined" &&
  typeof navigator.mediaDevices?.getUserMedia === "function";

const stopTracks = (stream: MediaStream) => stream.getTracks().forEach((track) => track.stop());

/** Why the microphone could not be used, in words for the user. */
function microphoneProblem(error: unknown): string {
  const name = error instanceof Error ? error.name : "";
  if (name === "NotAllowedError" || name === "SecurityError") {
    return "The microphone is blocked for this site. Allow it in the browser's settings and try again.";
  }
  if (name === "NotFoundError" || name === "OverconstrainedError") {
    return "No microphone was found. Connect one and try again.";
  }
  return "The microphone could not be started. Close other apps that use it and try again.";
}

/**
 * Records a short spoken message and turns it into text. `onHeard` gets the text and the
 * language it was spoken in. The recording ends by itself when the user stops speaking,
 * and the microphone is given back as soon as it ends.
 */
export function useVoiceInput(onHeard: (heard: Transcript) => void) {
  const [supported] = useState(isSupported);
  const [state, setState] = useState<VoiceState>("idle");
  // Whole seconds recorded so far.
  const [seconds, setSeconds] = useState(0);
  // How strong the voice is right now. null when the microphone cannot be measured, and
  // the recording therefore does not end by itself on a pause.
  const [level, setLevel] = useState<VoiceLevel | null>(null);
  const [error, setError] = useState("");
  const recording = useRef<Recording | null>(null);
  // True from a click until its recording has been dealt with, so a second click cannot
  // start another one.
  const busy = useRef(false);
  // False once the page is left. Nothing that finishes after that may keep the microphone.
  const onPage = useRef(true);
  // Kept in a ref so a recording that ends later calls the newest `onHeard`.
  const heard = useRef(onHeard);
  heard.current = onHeard;

  /** Ends the recording's timer, stops measuring and gives the microphone back. */
  const release = () => {
    const active = recording.current;
    if (!active) return;
    recording.current = null;
    window.clearInterval(active.timer);
    active.meter?.close();
    stopTracks(active.stream);
  };

  /** Ends the recording without sending it. */
  const discard = () => {
    const active = recording.current;
    if (!active) return;
    active.recorder.onstop = null;
    active.recorder.onerror = null;
    if (active.recorder.state !== "inactive") active.recorder.stop();
    release();
  };

  const backToIdle = (problem = "") => {
    release();
    busy.current = false;
    if (!onPage.current) return;
    setError(problem);
    setState("idle");
  };

  /** Runs when the recorder has stopped: sends what was recorded to be turned into text. */
  const finish = async (pieces: Blob[], type: string) => {
    release();
    if (!onPage.current) return;
    const audio = new Blob(pieces, { type });
    if (audio.size === 0) {
      backToIdle("Nothing was recorded. Please try again.");
      return;
    }
    setState("transcribing");
    try {
      const result = await transcribe(audio, type);
      if (onPage.current) heard.current(result);
      backToIdle();
    } catch (problem) {
      backToIdle(errorMessage(problem, "Could not turn your speech into text. Please try again."));
    }
  };

  const stop = () => {
    const active = recording.current;
    if (!active) return;
    window.clearInterval(active.timer);
    // The recorder's "stop" event then sends what was recorded.
    if (active.recorder.state !== "inactive") active.recorder.stop();
  };

  const start = async () => {
    if (busy.current) return;
    busy.current = true;
    setError("");
    setState("starting");

    let stream: MediaStream;
    try {
      stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    } catch (problem) {
      backToIdle(microphoneProblem(problem));
      return;
    }
    // The page was left while the browser was asking to use the microphone.
    if (!onPage.current) {
      stopTracks(stream);
      return;
    }

    try {
      const wanted = RECORDING_TYPES.find((type) => MediaRecorder.isTypeSupported(type));
      const recorder = new MediaRecorder(stream, wanted ? { mimeType: wanted } : undefined);
      const pieces: Blob[] = [];
      recorder.ondataavailable = (event) => {
        if (event.data.size > 0) pieces.push(event.data);
      };
      recorder.onstop = () => {
        // The server is told the type without its ";codecs=…" part.
        const type = (recorder.mimeType || wanted || "audio/webm").split(";")[0];
        void finish(pieces, type);
      };
      recorder.onerror = () => {
        recorder.onstop = null;
        backToIdle("The recording stopped because of a problem. Please try again.");
      };

      const meter = openLevelMeter(stream);
      const detector = createSpeechDetector();
      const startedAt = performance.now();
      const timer = window.setInterval(() => {
        const elapsed = (performance.now() - startedAt) / 1000;
        setSeconds(Math.min(MAX_RECORDING_SECONDS, Math.floor(elapsed)));
        if (elapsed >= MAX_RECORDING_SECONDS) {
          stop();
          return;
        }
        // Without a level there is nothing to tell a pause by: the user stops by hand.
        const loudness = meter ? meter.level() : null;
        if (loudness === null) {
          setLevel(null);
          return;
        }
        setLevel(detector.add(loudness, elapsed));
        if (detector.heardSpeech()) {
          if (detector.quietFor(elapsed) >= PAUSE_SECONDS) stop();
        } else if (elapsed >= NO_SPEECH_SECONDS) {
          discard();
          backToIdle(NOTHING_HEARD);
        }
      }, TICK);
      recording.current = { stream, recorder, timer, meter };
      recorder.start();
      setSeconds(0);
      setLevel(meter ? 0 : null);
      setState("recording");
    } catch {
      stopTracks(stream);
      backToIdle("The recording could not be started. Please try again.");
    }
  };

  // Leaving the page ends a recording without sending it, and gives the microphone back.
  useEffect(() => {
    onPage.current = true;
    return () => {
      onPage.current = false;
      discard();
    };
  }, []);

  return {
    supported,
    state,
    seconds,
    level,
    error,
    /** Starts a recording, or stops the one that is running. */
    toggle: () => (state === "recording" ? stop() : void start()),
    clearError: () => setError(""),
  };
}
