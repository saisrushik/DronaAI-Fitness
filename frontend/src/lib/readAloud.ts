import { fetchSpeechPart, knownSpeechPart } from "./voice";

/** What the player is doing with one answer in one language. */
export type ReadingState = "idle" | "loading" | "playing";

// The one answer being read. Only one is read at a time.
interface Reading {
  key: string;
  /** "loading" until the first part is here and starts to play. */
  state: "loading" | "playing";
  // One player for all the parts: a phone lets a player that a tap has started go on to
  // the next part by itself, but not a new player.
  audio: HTMLAudioElement;
  /** The address the part being played is at. It is given up when the part is dropped. */
  url?: string;
  /** Ends the wait for the part being played, when the reading is stopped. */
  endWait?: () => void;
}

let current: Reading | null = null;
const listeners = new Set<() => void>();
const keyOf = (messageId: string, language: string) => `${messageId}|${language}`;
const changed = () => listeners.forEach((listener) => listener());

/** Calls `listener` whenever a reading starts, begins to play or ends. Returns how to stop that. */
export function subscribe(listener: () => void): () => void {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

export const readingState = (messageId: string, language: string): ReadingState =>
  current?.key === keyOf(messageId, language) ? current.state : "idle";

function dropUrl(reading: Reading): void {
  if (reading.url) URL.revokeObjectURL(reading.url);
  reading.url = undefined;
}

/** Stops what is being read. Parts that are still on their way are not played when they arrive. */
export function stopReading(): void {
  const reading = current;
  if (!reading) return;
  current = null;
  reading.audio.onended = null;
  reading.audio.onerror = null;
  reading.audio.pause();
  dropUrl(reading);
  reading.endWait?.();
  changed();
}

/** Stops the reading of this answer in this language, if that is what is being read. */
export function stopReadingOf(messageId: string, language: string): void {
  if (current?.key === keyOf(messageId, language)) stopReading();
}

function playProblem(error: unknown): string {
  // A phone can refuse to start sound that a tap did not start. The audio is kept, so the
  // next tap plays it at once.
  if (error instanceof Error && error.name === "NotAllowedError") {
    return "The audio is ready. Press the speaker again to play it.";
  }
  return "This audio could not be played. Please try again.";
}

/** Plays one part. Resolves when it has ended, or when the reading is stopped. */
function play(reading: Reading, part: Blob): Promise<void> {
  const { audio } = reading;
  dropUrl(reading);
  reading.url = URL.createObjectURL(part);
  audio.src = reading.url;
  if (reading.state === "loading") {
    reading.state = "playing";
    changed();
  }
  return new Promise((resolve, reject) => {
    reading.endWait = resolve;
    audio.onended = () => resolve();
    audio.onerror = () => reject(new Error(playProblem(null)));
    audio.play().catch((error: unknown) => reject(new Error(playProblem(error))));
  });
}

/**
 * Reads an answer aloud in the language it is shown in, part after part, after stopping any
 * other reading. Resolves when the reading has ended or was stopped. Rejects, with a
 * message for the user, when a part cannot be fetched or played.
 */
export async function readAloud(messageId: string, language: string): Promise<void> {
  stopReading();
  const reading: Reading = {
    key: keyOf(messageId, language),
    state: "loading",
    audio: new Audio(),
  };
  current = reading;
  const stillWanted = () => current === reading;

  try {
    for (let index = 0, count = 1; index < count; index += 1) {
      // A part that is already here is played without waiting. For the first part that
      // means inside the click that asked for it.
      let part = knownSpeechPart(messageId, language, index);
      if (!part) {
        if (index === 0) changed();
        part = await fetchSpeechPart(messageId, language, index);
        if (!stillWanted()) return;
      }
      count = part.parts;
      // The next part is asked for now, so that it is here when this one ends. If that
      // fails it is asked for again when its turn comes.
      if (index + 1 < count) {
        fetchSpeechPart(messageId, language, index + 1).catch(() => undefined);
      }
      await play(reading, part.audio);
      if (!stillWanted()) return;
    }
  } catch (error) {
    if (!stillWanted()) return;
    stopReading();
    throw error;
  }
  stopReading();
}
