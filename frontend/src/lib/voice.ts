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

/** The audio of one answer. */
interface AnswerAudio {
  // Parts fetched so far, kept while the page is open so a second click plays at once.
  fetched: Map<string, SpeechPart>;
  // Parts asked for and not yet answered, so the same part is not asked for twice.
  onTheirWay: Map<string, Promise<SpeechPart>>;
}

const audioOf = new Map<string, AnswerAudio>();
const partKey = (language: string, part: number) => `${language}|${part}`;

/** The store for one answer's audio, made the first time it is asked for. */
function audioFor(messageId: string): AnswerAudio {
  const kept = audioOf.get(messageId);
  if (kept) return kept;
  const made: AnswerAudio = { fetched: new Map(), onTheirWay: new Map() };
  audioOf.set(messageId, made);
  return made;
}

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
  audioOf.get(messageId)?.fetched.get(partKey(language, part));

/** Drops the audio of an answer whose text has changed. */
export const forgetSpeech = (messageId: string) => void audioOf.delete(messageId);

/**
 * One part of an answer read aloud, counted from 0. `language` is the code of the language
 * the answer is shown in.
 */
export function fetchSpeechPart(
  messageId: string,
  language: string,
  part: number,
): Promise<SpeechPart> {
  // Taken before the wait. If the answer is written again meanwhile, this audio of the old
  // text goes into the store that was dropped, and is never played for the new text.
  const { fetched, onTheirWay } = audioFor(messageId);
  const key = partKey(language, part);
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
