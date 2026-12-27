import type { Person } from "../../lib/chat";
import { LANGUAGES, type Language } from "./languages";

/** "@" names the person a question is about. "#" names the language to answer in. */
export type TagSign = "@" | "#";

/** The "@word" or "#word" being typed just before the caret. */
export interface TagQuery {
  sign: TagSign;
  /** Index of the sign in the text. */
  start: number;
  /** Lower-case letters typed after the sign. */
  query: string;
}

/** One row of the menu that opens while a tag is being typed. */
export interface TagOption {
  key: string;
  label: string;
  /** What goes in the text after the sign, as in "@priya" or "#hindi". */
  word: string;
  /** Extra detail shown at the end of the row. */
  note?: string;
  /** Applies the choice, for example by setting the person the chat is about. */
  onPick: () => void;
}

export const TAG_MENU_LABELS: Record<TagSign, string> = {
  "@": "People you can ask about",
  "#": "Languages the answer can be in",
};

// A sign at the start of the text or after a space, followed by letters up to the caret.
const TAG_BEFORE_CARET = /(?:^|\s)([@#])([^\s@#]*)$/;

export function findTag(text: string, caret: number): TagQuery | null {
  const match = TAG_BEFORE_CARET.exec(text.slice(0, caret));
  if (!match) return null;
  const [, sign, typed] = match;
  return { sign: sign as TagSign, start: caret - typed.length - 1, query: typed.toLowerCase() };
}

/** Replaces the tag being typed with its sign and `word`. Returns the text and the new caret. */
export function replaceTag(text: string, tag: TagQuery, caret: number, word: string) {
  const before = `${text.slice(0, tag.start)}${tag.sign}${word} `;
  return { text: before + text.slice(caret), caret: before.length };
}

/** People whose handle, or any word of whose name, starts with the letters typed so far. */
export function matchPeople(people: Person[], query: string): Person[] {
  return people.filter((person) =>
    [person.handle, ...person.name.split(/\s+/)].some((word) =>
      word.toLowerCase().startsWith(query),
    ),
  );
}

/** Languages whose English name starts with the letters typed so far. */
export function matchLanguages(query: string): Language[] {
  return LANGUAGES.filter((language) => language.name.toLowerCase().startsWith(query));
}

/** DOM id of one row of the menu, so the text box can point at the highlighted one. */
export const tagOptionId = (menuId: string, index: number) => `${menuId}-${index}`;
