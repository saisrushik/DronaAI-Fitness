import { useEffect, useState, useSyncExternalStore } from "react";
import { errorMessage } from "../../lib/api";
import { readAloud, readingState, stopReadingOf, subscribe } from "../../lib/readAloud";

/**
 * Reads one answer aloud. `language` is the code of the language the answer is shown in
 * right now: its own, or the one it is translated into.
 */
export function useReadAloud(messageId: string, language: string) {
  const [error, setError] = useState("");
  const state = useSyncExternalStore(subscribe, () => readingState(messageId, language));

  // The reading stops when the answer is shown in another language, and when the answer
  // leaves the screen: another chat is opened, or the page is left.
  useEffect(() => {
    setError("");
    return () => stopReadingOf(messageId, language);
  }, [messageId, language]);

  /** Starts the reading. While the answer is being read, stops it. */
  const toggle = () => {
    setError("");
    if (state === "playing") stopReadingOf(messageId, language);
    else if (state === "idle") {
      readAloud(messageId, language).catch((problem: unknown) =>
        setError(errorMessage(problem, "Could not read this answer aloud")),
      );
    }
  };

  return { state, error, toggle };
}
