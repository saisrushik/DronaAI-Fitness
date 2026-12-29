import { api, postForStream } from "./api";

export type PersonKind = "customer" | "coach";

/** Someone the user may ask about with an @mention. */
export interface Person {
  id: string;
  name: string;
  handle: string;
  kind: PersonKind;
}

export interface ChatSession {
  id: string;
  title: string;
  /** The person this chat is about, if any. */
  focus: Person | null;
  /** Code of the language answers are written in, such as "hi-IN". null means English. */
  language: string | null;
  created_at: string;
  updated_at: string;
}

/** "blocked" means a safety check replaced the answer. */
export type MessageStatus = "complete" | "stopped" | "blocked";

/** A medical document sent with a message. */
export interface Attachment {
  id: string;
  name: string;
}

export interface ChatMessage {
  id: string;
  role: "user" | "assistant";
  content: string;
  status: MessageStatus;
  attachment: Attachment | null;
  /** For an answer: the code of the language it is written in. null on the user's messages. */
  language: string | null;
  created_at: string;
}

// A message shown before the server has stored it has an ID that starts with this.
const LOCAL_ID = "local-";
let localIds = 0;

/** A message that exists only on this screen, shown until the stored one is known. */
export function localMessage(
  role: ChatMessage["role"],
  content: string,
  extra: Partial<Pick<ChatMessage, "status" | "attachment">> = {},
): ChatMessage {
  localIds += 1;
  return {
    id: `${LOCAL_ID}${localIds}`,
    role,
    content,
    status: "complete",
    attachment: null,
    language: null,
    created_at: new Date().toISOString(),
    ...extra,
  };
}

/** False for a message that exists only on this screen, so the server cannot be asked about it. */
export const isStored = (message: ChatMessage) => !message.id.startsWith(LOCAL_ID);

/** The answer that can be written again: the chat's last message, when it is a stored answer. */
export function latestAnswer(messages: ChatMessage[]): ChatMessage | null {
  const last = messages[messages.length - 1];
  return last?.role === "assistant" && isStored(last) ? last : null;
}

/** The language an answer is in when the server does not say. */
export const DEFAULT_LANGUAGE = "en-IN";

export const MAX_MESSAGE_LENGTH = 2000;
export const MAX_TITLE_LENGTH = 80;

export const chatApi = {
  sessions: () => api.get<ChatSession[]>("/chat/sessions"),
  createSession: () => api.post<ChatSession>("/chat/sessions", {}),
  renameSession: (id: string, title: string) =>
    api.put<ChatSession>(`/chat/sessions/${id}`, { title }),
  deleteSession: (id: string) => api.delete<{ message: string }>(`/chat/sessions/${id}`),
  messages: (id: string) => api.get<ChatMessage[]>(`/chat/sessions/${id}/messages`),
  people: () => api.get<Person[]>("/chat/people"),
};

// Translations fetched so far, kept while the page is open so going back to one is instant.
// One list for each answer, by the code of the language.
const translations = new Map<string, Map<string, string>>();

/** A translation already fetched on this page, if there is one. */
export const knownTranslation = (messageId: string, language: string) =>
  translations.get(messageId)?.get(language);

/** An answer in another language. `language` is a code such as "hi-IN". */
export async function translateMessage(messageId: string, language: string): Promise<string> {
  const known = knownTranslation(messageId, language);
  if (known !== undefined) return known;
  // Taken before the wait. If the answer is written again meanwhile, this translation of
  // the old text goes into the list that was dropped, and is never shown for the new text.
  const ofAnswer = translations.get(messageId) ?? new Map<string, string>();
  translations.set(messageId, ofAnswer);
  const { text } = await api.post<{ language: string; text: string }>(
    `/chat/messages/${messageId}/translate`,
    { language },
  );
  ofAnswer.set(language, text);
  return text;
}

/** Drops the translations of an answer whose text has changed. */
export const forgetTranslations = (messageId: string) => void translations.delete(messageId);

/** One event from the answer stream. */
export type StreamEvent =
  | { type: "user"; message: ChatMessage }
  | { type: "status"; text: string }
  | { type: "delta"; text: string }
  | { type: "done"; message: ChatMessage; session: ChatSession }
  | { type: "error"; detail: string };

// Events end with a blank line. Servers may use either kind of line ending.
const EVENT_END = /\r?\n\r?\n/;

/** The JSON an event carries. Which fields are present depends on the event. */
interface StreamPayload {
  message?: ChatMessage;
  session?: ChatSession;
  text?: string;
  detail?: string;
}

/** Turns one block of "event:" and "data:" lines into an event. Unknown blocks give null. */
export function parseStreamEvent(block: string): StreamEvent | null {
  let name = "";
  const data: string[] = [];
  for (const line of block.split(/\r?\n/)) {
    // Lines starting with ":" are keep-alive comments and match neither check.
    if (line.startsWith("event:")) name = line.slice(6).trim();
    else if (line.startsWith("data:")) data.push(line.slice(5).replace(/^ /, ""));
  }
  if (!name || data.length === 0) return null;

  let payload: StreamPayload | null;
  try {
    payload = JSON.parse(data.join("\n")) as StreamPayload | null;
  } catch {
    return null;
  }
  if (typeof payload !== "object" || payload === null) return null;

  switch (name) {
    case "user":
      return payload.message ? { type: "user", message: payload.message } : null;
    case "status":
    case "delta":
      return typeof payload.text === "string" ? { type: name, text: payload.text } : null;
    case "done":
      return payload.message && payload.session
        ? { type: "done", message: payload.message, session: payload.session }
        : null;
    case "error":
      return { type: "error", detail: typeof payload.detail === "string" ? payload.detail : "" };
    default:
      return null;
  }
}

/** Reads the stream to its end, calling `onEvent` for each complete event in order. */
async function readStream(response: Response, onEvent: (event: StreamEvent) => void) {
  if (!response.body) throw new Error("The answer could not be read. Please try again.");
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";

  for (;;) {
    const { done, value } = await reader.read();
    buffer += decoder.decode(value, { stream: !done });
    // A network chunk can stop in the middle of an event, so the unfinished part waits here.
    const blocks = buffer.split(EVENT_END);
    buffer = blocks.pop() ?? "";
    for (const block of blocks) {
      const event = parseStreamEvent(block);
      if (event) onEvent(event);
    }
    if (done) break;
  }

  const last = parseStreamEvent(buffer);
  if (last) onEvent(last);
}

interface NewMessage {
  content: string;
  focus_id: string | null;
  /** Code of the language to answer in. null means English. */
  language: string | null;
  /** A medical document the customer uploaded just before, sent with the message. */
  document_id?: string;
  /** The user's own date, as "2025-03-14", so "tomorrow" means their tomorrow. */
  today: string;
}

/**
 * Sends a message and reports the answer piece by piece. Resolves when the stream ends.
 * Rejects if the request fails or is stopped through `signal`.
 */
export async function streamAnswer(
  sessionId: string,
  message: NewMessage,
  signal: AbortSignal,
  onEvent: (event: StreamEvent) => void,
): Promise<void> {
  const response = await postForStream(`/chat/sessions/${sessionId}/messages`, message, signal);
  await readStream(response, onEvent);
}

/**
 * Has an answer written again and reports the new one piece by piece, like `streamAnswer`
 * but without a "user" event. `today` is the user's own date, as "2025-03-14". The message
 * in the "done" event has the same ID as the answer it replaces.
 */
export async function streamRegeneration(
  messageId: string,
  today: string,
  signal: AbortSignal,
  onEvent: (event: StreamEvent) => void,
): Promise<void> {
  const response = await postForStream(`/chat/messages/${messageId}/regenerate`, { today }, signal);
  await readStream(response, onEvent);
}
