import { useRef, useState } from "react";
import {
  DEFAULT_LANGUAGE,
  knownTranslation,
  translateMessage,
  type ChatMessage,
} from "../../lib/chat";

/** Shows one answer in another language, and switches between that and the original. */
export function useMessageTranslation(message: ChatMessage) {
  // Code of the language last chosen. Its text is kept with the page's other translations.
  const [language, setLanguage] = useState<string | null>(null);
  const [showOriginal, setShowOriginal] = useState(false);
  const [translating, setTranslating] = useState(false);
  const [error, setError] = useState("");
  // Counts the requests, so that only the answer to the newest one is shown.
  const requests = useRef(0);

  const translate = async (code: string) => {
    requests.current += 1;
    const request = requests.current;
    const isNewest = () => request === requests.current;
    setError("");
    // A translation fetched before is shown at once, without the waiting line.
    setTranslating(knownTranslation(message.id, code) === undefined);
    try {
      await translateMessage(message.id, code);
      if (!isNewest()) return;
      setLanguage(code);
      setShowOriginal(false);
    } catch (err) {
      if (isNewest())
        setError(err instanceof Error ? err.message : "Could not translate this answer");
    } finally {
      if (isNewest()) setTranslating(false);
    }
  };

  const translated = language && !showOriginal ? knownTranslation(message.id, language) : undefined;

  return {
    /** The text to show in the bubble: the translation, or the answer as it was written. */
    text: translated ?? message.content,
    /** Code of the language that text is in. */
    shownIn:
      language && translated !== undefined ? language : (message.language ?? DEFAULT_LANGUAGE),
    /** Code of the language chosen, also while the original is being shown. */
    language,
    showOriginal,
    translating,
    error,
    translate,
    toggleOriginal: () => setShowOriginal((shown) => !shown),
  };
}
