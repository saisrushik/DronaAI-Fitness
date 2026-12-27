import type { Person } from "../../lib/chat";

/** The "@word" being typed just before the caret. */
export interface MentionQuery {
  /** Index of the "@" in the text. */
  start: number;
  /** Lower-case letters typed after the "@". */
  query: string;
}

// An "@" at the start of the text or after a space, followed by letters up to the caret.
const MENTION_BEFORE_CARET = /(?:^|\s)@([^\s@]*)$/;

export function findMention(text: string, caret: number): MentionQuery | null {
  const match = MENTION_BEFORE_CARET.exec(text.slice(0, caret));
  if (!match) return null;
  return { start: caret - match[1].length - 1, query: match[1].toLowerCase() };
}

/** People whose handle, or any word of whose name, starts with the letters typed so far. */
export function matchPeople(people: Person[], query: string): Person[] {
  return people.filter((person) =>
    [person.handle, ...person.name.split(/\s+/)].some((word) =>
      word.toLowerCase().startsWith(query),
    ),
  );
}

/** Replaces the "@word" being typed with the person's handle. Returns the text and the new caret. */
export function insertMention(text: string, mention: MentionQuery, caret: number, person: Person) {
  const before = `${text.slice(0, mention.start)}@${person.handle} `;
  return { text: before + text.slice(caret), caret: before.length };
}

/** DOM id of one option in the menu, so the text box can point at the highlighted one. */
export const mentionOptionId = (menuId: string, index: number) => `${menuId}-${index}`;
