import {
  useId,
  useLayoutEffect,
  useRef,
  useState,
  type FormEvent,
  type KeyboardEvent,
} from "react";
import { MAX_MESSAGE_LENGTH, type Person } from "../../lib/chat";
import { CloseIcon, MicIcon, SendIcon, StopIcon } from "./icons";
import MentionMenu from "./MentionMenu";
import {
  findMention,
  insertMention,
  matchPeople,
  mentionOptionId,
  type MentionQuery,
} from "./mentions";

// The text box grows with its text without inline styles: a hidden copy of the text sits in the
// same grid cell and sets the height. Both must wrap the same way, so they share these classes.
// The scrollbar is hidden because showing one would narrow the text box but not the copy.
const TEXT_AREA =
  "col-start-1 row-start-1 max-h-40 overflow-y-auto whitespace-pre-wrap break-words [scrollbar-width:none] [&::-webkit-scrollbar]:hidden";
const HIDDEN_COPY = `${TEXT_AREA} invisible border border-transparent px-3 py-2 text-base sm:text-sm`;

// The height of the text box when it holds one line.
const ONE_LINE = "h-[2.625rem] sm:h-[2.375rem]";

// Keys that move the highlight in the mention menu.
const MENU_STEPS: Record<string, number> = { ArrowDown: 1, ArrowUp: -1 };

interface Props {
  value: string;
  onChange: (value: string) => void;
  onSend: () => void;
  onStop: () => void;
  /** An answer is being produced, so Send becomes Stop. */
  answering: boolean;
  /** Sending is not possible right now, for example while a chat is loading. */
  disabled: boolean;
  placeholder: string;
  /** People who can be mentioned with "@". */
  people: Person[];
  focus: Person | null;
  onFocusChange: (person: Person | null) => void;
  error: string;
}

function FocusChip({ person, onClear }: { person: Person; onClear: () => void }) {
  return (
    <div className="mb-2 flex">
      <span className="inline-flex min-w-0 items-center gap-1 rounded-full bg-indigo-50 py-1 pl-3 pr-1 text-xs font-medium text-indigo-700">
        <span className="truncate">Asking about {person.name}</span>
        <button
          type="button"
          onClick={onClear}
          aria-label={`Stop asking about ${person.name}`}
          className="grid h-5 w-5 shrink-0 place-items-center rounded-full hover:bg-indigo-100"
        >
          <CloseIcon className="h-3 w-3" />
        </button>
      </span>
    </div>
  );
}

export default function ChatInput({
  value,
  onChange,
  onSend,
  onStop,
  answering,
  disabled,
  placeholder,
  people,
  focus,
  onFocusChange,
  error,
}: Props) {
  const textarea = useRef<HTMLTextAreaElement>(null);
  const [mention, setMention] = useState<MentionQuery | null>(null);
  const [highlighted, setHighlighted] = useState(0);
  // Where to put the caret once the text with a new mention has been rendered.
  const caretAfterRender = useRef<number | null>(null);
  const menuId = useId();

  const matches = mention ? matchPeople(people, mention.query) : [];
  const menuOpen = matches.length > 0;
  const active = Math.min(highlighted, matches.length - 1);
  const canSend = !disabled && !answering && value.trim() !== "";

  useLayoutEffect(() => {
    if (caretAfterRender.current === null) return;
    textarea.current?.setSelectionRange(caretAfterRender.current, caretAfterRender.current);
    caretAfterRender.current = null;
  }, [value]);

  /** Opens, updates or closes the mention menu to match the text around the caret. */
  const syncMention = (box: HTMLTextAreaElement) => {
    const next =
      box.selectionStart === box.selectionEnd ? findMention(box.value, box.selectionStart) : null;
    if (next?.query !== mention?.query) setHighlighted(0);
    setMention(next);
  };

  const pick = (person: Person) => {
    const box = textarea.current;
    if (!mention || !box) return;
    const next = insertMention(value, mention, box.selectionStart, person);
    onChange(next.text.slice(0, MAX_MESSAGE_LENGTH));
    caretAfterRender.current = Math.min(next.caret, MAX_MESSAGE_LENGTH);
    onFocusChange(person);
    setMention(null);
  };

  const send = () => {
    if (!canSend) return;
    setMention(null);
    onSend();
  };

  const onKeyDown = (event: KeyboardEvent<HTMLTextAreaElement>) => {
    // While the keyboard is still composing a word, Enter confirms that word and must not send.
    if (event.nativeEvent.isComposing) return;

    if (menuOpen) {
      const step = MENU_STEPS[event.key];
      if (step) {
        event.preventDefault();
        setHighlighted((active + step + matches.length) % matches.length);
        return;
      }
      if (event.key === "Enter" || event.key === "Tab") {
        event.preventDefault();
        pick(matches[active]);
        return;
      }
      if (event.key === "Escape") {
        event.preventDefault();
        setMention(null);
        return;
      }
    }

    if (event.key === "Enter" && !event.shiftKey) {
      event.preventDefault();
      send();
    }
  };

  const onSubmit = (event: FormEvent) => {
    event.preventDefault();
    send();
  };

  return (
    <div className="border-t border-slate-100 px-4 py-3">
      {error && (
        <p role="alert" className="mb-2 rounded-lg bg-red-50 px-3 py-2 text-sm text-red-700">
          {error}
        </p>
      )}
      {focus && <FocusChip person={focus} onClear={() => onFocusChange(null)} />}

      <form className="relative flex items-end gap-2" onSubmit={onSubmit}>
        {menuOpen && (
          <MentionMenu
            id={menuId}
            people={matches}
            activeIndex={active}
            onPick={pick}
            onHover={setHighlighted}
          />
        )}

        <div className="grid min-w-0 flex-1">
          <textarea
            ref={textarea}
            rows={1}
            value={value}
            maxLength={MAX_MESSAGE_LENGTH}
            placeholder={placeholder}
            enterKeyHint="send"
            aria-label="Message"
            aria-autocomplete="list"
            aria-controls={menuOpen ? menuId : undefined}
            aria-activedescendant={menuOpen ? mentionOptionId(menuId, active) : undefined}
            onChange={(event) => {
              onChange(event.target.value);
              syncMention(event.target);
            }}
            onSelect={(event) => syncMention(event.currentTarget)}
            onBlur={() => setMention(null)}
            onKeyDown={onKeyDown}
            className={`input resize-none ${TEXT_AREA}`}
          />
          {/* Falls back to the placeholder so a long hint is not cut off on a narrow screen.
              The extra space gives a trailing empty line its height. */}
          <div className={HIDDEN_COPY} aria-hidden>
            {value || placeholder}{" "}
          </div>
        </div>

        <button
          type="button"
          disabled
          title="Voice input is coming soon"
          aria-label="Voice input is coming soon"
          className={`grid w-10 shrink-0 cursor-not-allowed place-items-center rounded-lg border border-slate-200 bg-slate-50 text-slate-300 ${ONE_LINE}`}
        >
          <MicIcon />
        </button>

        {answering ? (
          <button
            type="button"
            onClick={onStop}
            aria-label="Stop"
            className={`btn-secondary shrink-0 ${ONE_LINE}`}
          >
            <StopIcon className="h-4 w-4" />
            <span className="hidden sm:inline">Stop</span>
          </button>
        ) : (
          <button
            type="submit"
            disabled={!canSend}
            aria-label="Send"
            className={`btn-primary shrink-0 ${ONE_LINE}`}
          >
            <SendIcon className="h-4 w-4" />
            <span className="hidden sm:inline">Send</span>
          </button>
        )}
      </form>
    </div>
  );
}
