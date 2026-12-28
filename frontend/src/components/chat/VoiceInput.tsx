import {
  MAX_RECORDING_SECONDS,
  type useVoiceInput,
  type VoiceState,
} from "../../hooks/useVoiceInput";
import type { VoiceLevel } from "../../lib/speechDetector";
import Tooltip from "../Tooltip";
import { MicIcon, StopIcon } from "./icons";
import InputChip from "./InputChip";
import { INPUT_BUTTON, INPUT_BUTTON_OFF, INPUT_BUTTON_RECORDING } from "./inputStyles";

/** 7 seconds as "0:07". */
const clock = (seconds: number) =>
  `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, "0")}`;

interface ButtonProps {
  voice: ReturnType<typeof useVoiceInput>;
  /** A recording cannot be started right now, for example while an answer is being produced. */
  blocked: boolean;
}

/** The microphone beside the text box. It records a spoken message, and stops the recording. */
export function VoiceButton({ voice, blocked }: ButtonProps) {
  // `aria-disabled`, not `disabled`: the button stays reachable, so its tooltip can explain.
  if (!voice.supported) {
    return (
      <Tooltip text="Voice input is not supported in this browser." placement="row-end">
        <button
          type="button"
          aria-disabled="true"
          aria-label="Voice input"
          className={INPUT_BUTTON_OFF}
        >
          <MicIcon />
        </button>
      </Tooltip>
    );
  }

  const recording = voice.state === "recording";
  // A recording can always be stopped. Starting one waits until nothing else is going on.
  const off = !recording && (blocked || voice.state !== "idle");

  return (
    <Tooltip
      text={
        recording
          ? "Stop recording"
          : `Speak your message. Recording stops when you pause (${MAX_RECORDING_SECONDS} seconds at most). It is turned into text with Sarvam Saaras, and the answer comes in the language you speak.`
      }
      placement="row-end"
    >
      <button
        type="button"
        aria-label="Voice input"
        aria-pressed={recording}
        aria-disabled={off}
        onClick={() => !off && voice.toggle()}
        className={recording ? INPUT_BUTTON_RECORDING : INPUT_BUTTON}
      >
        {recording ? <StopIcon /> : <MicIcon />}
      </button>
    </Tooltip>
  );
}

// The bars of the level meter, shortest first. Bar 1 lights up at voice level 1, and so on.
const LEVEL_BARS = ["h-1.5", "h-2.5", "h-3.5"];

/** Three bars that light up with the voice, so the user can see they are being heard. */
function LevelBars({ level }: { level: VoiceLevel }) {
  return (
    <span className="flex h-3.5 items-end gap-0.5" aria-hidden>
      {LEVEL_BARS.map((height, index) => (
        <span
          key={height}
          className={`w-1 rounded-full transition-colors ${height} ${
            index < level ? "bg-red-600" : "bg-red-200"
          }`}
        />
      ))}
    </span>
  );
}

interface StatusProps {
  state: VoiceState;
  seconds: number;
  /** null when the microphone cannot be measured: the recording then runs until stopped. */
  level: VoiceLevel | null;
}

/** What voice input is doing, shown above the text box while it listens or works. */
export function VoiceStatus({ state, seconds, level }: StatusProps) {
  if (state === "recording") {
    return (
      <span
        role="status"
        className="inline-flex flex-wrap items-center gap-x-1.5 rounded-full bg-red-50 px-3 py-1 text-xs font-medium text-red-700"
      >
        {level === null ? (
          <span
            className="h-2 w-2 animate-pulse rounded-full bg-red-600 motion-reduce:animate-none"
            aria-hidden
          />
        ) : (
          <LevelBars level={level} />
        )}
        Listening…
        {/* Hidden from screen readers, which would otherwise read the time out every second. */}
        <span className="tabular-nums" aria-hidden>
          {clock(seconds)}
        </span>
        {level !== null && (
          <span className="text-[0.6875rem] font-normal text-red-600">Stops when you pause</span>
        )}
      </span>
    );
  }
  if (state === "transcribing") {
    return (
      <span role="status" className="inline-flex min-w-0 max-w-full">
        <InputChip label="Turning your speech into text…" />
      </span>
    );
  }
  return null;
}
