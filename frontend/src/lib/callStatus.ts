import type { RequestCall } from "./requests";

const PHONED = "The voice assistant phoned you.";
const PHONED_TWICE = "The voice assistant phoned you twice.";
// A call lasts a few minutes at most. Past this, its result is not coming any more.
const RESULT_DUE_MS = 15 * 60 * 1000;

// A call that connected, by how it ended.
const CONNECTED: Record<RequestCall["outcome"], string> = {
  answered: "You answered this on a phone call.",
  no_reply: `${PHONED} No reply was sent.`,
  not_the_coach: "The voice assistant phoned, but did not reach you.",
  // The call is over and how it ended is not known.
  "": PHONED,
};

/** The line, followed by the server's note when there is one. The note is a full sentence. */
const withNote = (line: string, note: string) => [line, note.trim()].filter(Boolean).join(" ");

/**
 * One line for the coach about the voice assistant's phone call for a request.
 * Empty when there is nothing to say, for example for a status this page does not know.
 */
export function callStatusLine(call: RequestCall, now: number = Date.now()): string {
  switch (call.status) {
    case "placed":
      return now - Date.parse(call.at) < RESULT_DUE_MS
        ? `The voice assistant is phoning you about this${call.attempts > 1 ? " again" : ""}.`
        : `${PHONED} How the call ended is not known.`;
    case "connected":
      return withNote(CONNECTED[call.outcome] ?? PHONED, call.note);
    case "no_answer":
      return `${call.attempts > 1 ? PHONED_TWICE : PHONED} There was no answer.`;
    case "busy":
      return `${call.attempts > 1 ? PHONED_TWICE : PHONED} The line was busy.`;
    case "failed":
      return withNote("The phone call could not be made.", call.note);
    case "not_placed":
      // The note already says why, in words for the coach.
      return call.note.trim();
    default:
      return "";
  }
}
