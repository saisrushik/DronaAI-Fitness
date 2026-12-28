import type { ReadingState } from "../../lib/readAloud";
import Tooltip from "../Tooltip";
import { SpeakerIcon, StopIcon } from "./icons";
import { canBeSpoken, languageName } from "./languages";

const BUTTON = "grid h-8 w-8 place-items-center rounded-lg transition";

interface Props {
  /** Code of the language the answer is shown in right now. */
  language: string;
  state: ReadingState;
  onToggle: () => void;
}

/** The speaker under an answer. It reads the answer aloud, and stops the reading. */
export default function ReadAloudButton({ language, state, onToggle }: Props) {
  // `aria-disabled`, not `disabled`: the button stays reachable, so its tooltip can explain.
  if (!canBeSpoken(language)) {
    return (
      <Tooltip text={`Read aloud is not available in ${languageName(language)} yet.`}>
        <button
          type="button"
          aria-disabled="true"
          aria-label="Read aloud"
          className={`${BUTTON} cursor-not-allowed text-slate-300`}
        >
          <SpeakerIcon className="h-4 w-4" />
        </button>
      </Tooltip>
    );
  }

  const playing = state === "playing";
  const loading = state === "loading";
  const look = playing
    ? "bg-indigo-50 text-indigo-700 hover:bg-indigo-100"
    : loading
      ? "cursor-progress text-slate-400"
      : "text-slate-500 hover:bg-slate-100 hover:text-slate-800";

  return (
    <Tooltip text={playing ? "Stop reading" : "Read this answer aloud (Sarvam Bulbul)"}>
      <button
        type="button"
        onClick={onToggle}
        aria-label="Read aloud"
        aria-pressed={playing}
        aria-busy={loading}
        aria-disabled={loading}
        className={`${BUTTON} ${look}`}
      >
        {playing ? (
          <StopIcon className="h-4 w-4" />
        ) : (
          <SpeakerIcon
            className={`h-4 w-4 ${loading ? "animate-pulse motion-reduce:animate-none" : ""}`}
          />
        )}
      </button>
    </Tooltip>
  );
}
