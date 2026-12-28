import { api } from "./api";

/** What was said in a voice recording. */
export interface Transcript {
  /** The words, written in the language they were spoken in. */
  text: string;
  /** Code of the language that was spoken, such as "te-IN". null when it could not be told. */
  language: string | null;
}

/** Turns a voice recording into text. `contentType` is its type, such as "audio/webm". */
export const transcribe = (recording: Blob, contentType: string) =>
  api.upload<Transcript>("/chat/transcribe", recording, contentType);

/** One part of an answer read aloud. A long answer comes in a few parts of about 30 seconds. */
export interface SpeechPart {
  /** The sound, as MP3. */
  audio: Blob;
  /** How many parts the answer has in this language. */
  parts: number;
}

// Parts fetched so far, kept while the page is open so a second click plays at once.
const fetched = new Map<string, SpeechPart>();
// Parts asked for and not yet answered, so the same part is not asked for twice.
const onTheirWay = new Map<string, Promise<SpeechPart>>();
const partKey = (messageId: string, language: string, part: number) =>
  `${messageId}|${language}|${part}`;

/** The server sends the sound as base64 text. */
function toAudio(base64: string): Blob {
  try {
    const bytes = Uint8Array.from(atob(base64), (character) => character.charCodeAt(0));
    return new Blob([bytes], { type: "audio/mpeg" });
  } catch {
    throw new Error("The audio could not be read. Please try again.");
  }
}

/** A part of an answer's audio, if it was fetched before on this page. */
export const knownSpeechPart = (messageId: string, language: string, part: number) =>
  fetched.get(partKey(messageId, language, part));

/**
 * One part of an answer read aloud, counted from 0. `language` is the code of the language
 * the answer is shown in.
 */
export function fetchSpeechPart(
  messageId: string,
  language: string,
  part: number,
): Promise<SpeechPart> {
  const key = partKey(messageId, language, part);
  const kept = fetched.get(key);
  if (kept) return Promise.resolve(kept);
  const asked = onTheirWay.get(key);
  if (asked) return asked;

  const request = api
    .post<{ parts: number; audio: string }>(`/chat/messages/${messageId}/speech`, {
      language,
      part,
    })
    .then((answer) => {
      const arrived = { audio: toAudio(answer.audio), parts: answer.parts };
      fetched.set(key, arrived);
      return arrived;
    })
    .finally(() => onTheirWay.delete(key));
  onTheirWay.set(key, request);
  return request;
}
