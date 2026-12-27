import { useLayoutEffect, useRef, useState, type KeyboardEvent, type RefObject } from "react";
import { MAX_MESSAGE_LENGTH, type Person } from "../../lib/chat";
import type { Language } from "./languages";
import {
  findTag,
  matchLanguages,
  matchPeople,
  replaceTag,
  type TagOption,
  type TagQuery,
} from "./tags";

// Keys that move the highlight in the menu.
const STEPS: Record<string, number> = { ArrowDown: 1, ArrowUp: -1 };

const sameTag = (a: TagQuery | null, b: TagQuery | null) =>
  a?.sign === b?.sign && a?.start === b?.start && a?.query === b?.query;

interface Settings {
  value: string;
  onChange: (value: string) => void;
  /** People who can be named with "@". */
  people: Person[];
  onPickPerson: (person: Person) => void;
  onPickLanguage: (language: Language) => void;
}

/**
 * The menu that follows the tag being typed in the text box: people after "@", languages
 * after "#". A tag has one sign, so only one of the two lists can be open at a time.
 */
export function useTagMenu(box: RefObject<HTMLTextAreaElement>, settings: Settings) {
  const { value, onChange, people, onPickPerson, onPickLanguage } = settings;
  const [tag, setTag] = useState<TagQuery | null>(null);
  const [highlighted, setHighlighted] = useState(0);
  // Where to put the caret once the text with a picked tag has been rendered.
  const caretAfterRender = useRef<number | null>(null);
  const dismissed = useRef<TagQuery | null>(null);

  let options: TagOption[] = [];
  if (tag?.sign === "@") {
    options = matchPeople(people, tag.query).map((person) => ({
      key: person.id,
      label: person.name,
      word: person.handle,
      note: person.kind,
      onPick: () => onPickPerson(person),
    }));
  } else if (tag?.sign === "#") {
    options = matchLanguages(tag.query).map((language) => ({
      key: language.code,
      label: language.name,
      word: language.name.toLowerCase(),
      onPick: () => onPickLanguage(language),
    }));
  }
  // With nothing to offer, for example no people to name, the menu stays closed.
  const open = options.length > 0;
  const active = Math.min(highlighted, options.length - 1);

  useLayoutEffect(() => {
    if (caretAfterRender.current === null) return;
    box.current?.setSelectionRange(caretAfterRender.current, caretAfterRender.current);
    caretAfterRender.current = null;
  }, [value]);

  /** Opens, updates or closes the menu to match the text around the caret. */
  const sync = (field: HTMLTextAreaElement) => {
    let next =
      field.selectionStart === field.selectionEnd
        ? findTag(field.value, field.selectionStart)
        : null;
    if (next && sameTag(next, dismissed.current)) next = null;
    else dismissed.current = null;
    if (!sameTag(next, tag)) setHighlighted(0);
    setTag(next);
  };

  const close = () => setTag(null);

  /** Closes the menu on Escape. It stays closed until the tag being typed changes. */
  const dismiss = () => {
    dismissed.current = tag;
    close();
  };

  /** Puts the chosen row's word in the text in place of the tag being typed. */
  const pick = (index: number) => {
    const field = box.current;
    const option = options[index];
    if (!tag || !field || !option) return;
    const next = replaceTag(value, tag, field.selectionStart, option.word);
    onChange(next.text.slice(0, MAX_MESSAGE_LENGTH));
    caretAfterRender.current = Math.min(next.caret, MAX_MESSAGE_LENGTH);
    option.onPick();
    close();
  };

  /** Handles the keys that belong to the open menu. Returns true when the key was used. */
  const handleKey = (event: KeyboardEvent<HTMLTextAreaElement>): boolean => {
    if (!open) return false;
    const step = STEPS[event.key];
    if (step) setHighlighted((active + step + options.length) % options.length);
    else if (event.key === "Enter" || event.key === "Tab") pick(active);
    else if (event.key === "Escape") dismiss();
    else return false;
    event.preventDefault();
    return true;
  };

  return {
    /** What the open menu shows, or null while it is closed. */
    list: open && tag ? { sign: tag.sign, options, active } : null,
    sync,
    close,
    pick,
    highlight: setHighlighted,
    handleKey,
  };
}
