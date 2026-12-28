import { useId, useLayoutEffect, useRef, type FormEvent, type KeyboardEvent } from "react";
import { useVoiceInput } from "../../hooks/useVoiceInput";
import { DEFAULT_LANGUAGE, MAX_MESSAGE_LENGTH, type Attachment, type Person } from "../../lib/chat";
import AttachButton from "./AttachButton";
import { SendIcon, StopIcon } from "./icons";
import InputChip from "./InputChip";
import { ONE_LINE } from "./inputStyles";
import { languageName } from "./languages";
import TagMenu from "./TagMenu";
import { TAG_MENU_LABELS, tagOptionId } from "./tags";
import { useTagMenu } from "./useTagMenu";
import { VoiceButton, VoiceStatus } from "./VoiceInput";

// The text box grows with its text without inline styles: a hidden copy of the text sits in the
// same grid cell and sets the height. Both must wrap the same way, so they share these classes.
// The scrollbar is hidden because showing one would narrow the text box but not the copy.
const TEXT_AREA =
  "col-start-1 row-start-1 max-h-40 overflow-y-auto whitespace-pre-wrap break-words [scrollbar-width:none] [&::-webkit-scrollbar]:hidden";
const HIDDEN_COPY = `${TEXT_AREA} invisible border border-transparent px-3 py-2 text-base sm:text-sm`;

/** Attaching a medical document to the next message. */
export interface AttachmentControls {
  /** Name of the file being read, or null. */
  uploading: string | null;
  /** The document that goes with the next message, or null. */
  attached: Attachment | null;
  onPick: (file: File) => void;
  onRemove: () => void;
}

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
  /** One line under the text box that says what "@" and "#" do. */
  hint: string;
  /** People who can be named with "@". */
  people: Person[];
  /** The person the chat is about. */
  focus: Person | null;
  onFocusChange: (person: Person | null) => void;
  /** Code of the language to answer in. null means English. */
  language: string | null;
  onLanguageChange: (code: string | null) => void;
  /** null for someone who cannot attach documents (a coach). */
  attachment: AttachmentControls | null;
  error: string;
}

export default function ChatInput({
  value,
  onChange,
  onSend,
  onStop,
  answering,
  disabled,
  placeholder,
  hint,
  people,
  focus,
  onFocusChange,
  language,
  onLanguageChange,
  attachment,
  error,
}: Props) {
  const textarea = useRef<HTMLTextAreaElement>(null);
  const menuId = useId();
  const hintId = useId();
  // Set when spoken words are put in the box: the box then takes the focus, caret at the end.
  const focusAfterRender = useRef(false);

  // English is what answers are in when no language is chosen, so choosing it clears the chip.
  const chooseLanguage = (code: string) =>
    onLanguageChange(code === DEFAULT_LANGUAGE ? null : code);

  const menu = useTagMenu(textarea, {
    value,
    onChange,
    people,
    onPickPerson: onFocusChange,
    onPickLanguage: (picked) => chooseLanguage(picked.code),
  });

  // What was said goes into the box for the user to read and send. The answer then comes in
  // the language that was spoken, as if it had been chosen with "#".
  const voice = useVoiceInput((heard) => {
    const spoken = heard.text.trim();
    if (spoken) {
      const typed = value.trim() ? `${value.trimEnd()} ` : "";
      focusAfterRender.current = true;
      onChange(`${typed}${spoken}`.slice(0, MAX_MESSAGE_LENGTH));
    }
    if (heard.language) chooseLanguage(heard.language);
  });

  useLayoutEffect(() => {
    const box = textarea.current;
    if (!focusAfterRender.current || !box) return;
    focusAfterRender.current = false;
    box.focus();
    box.setSelectionRange(box.value.length, box.value.length);
  }, [value]);

  const uploading = attachment?.uploading ?? null;
  const attached = attachment?.attached ?? null;
  const listening = voice.state === "recording" || voice.state === "transcribing";
  // A document can be sent on its own, without any text.
  const canSend =
    !disabled && !answering && !uploading && (value.trim() !== "" || attached !== null);
  const shownError = voice.error || error;

  const send = () => {
    if (!canSend) return;
    menu.close();
    voice.clearError();
    onSend();
  };

  const onKeyDown = (event: KeyboardEvent<HTMLTextAreaElement>) => {
    // While the keyboard is still composing a word, Enter confirms that word and must not send.
    if (event.nativeEvent.isComposing || menu.handleKey(event)) return;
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
      {shownError && (
        <p role="alert" className="mb-2 rounded-lg bg-red-50 px-3 py-2 text-sm text-red-700">
          {shownError}
        </p>
      )}

      {(focus || language || uploading || attached || listening) && (
        <div className="mb-2 flex flex-wrap gap-2">
          {focus && (
            <InputChip
              label={`Asking about ${focus.name}`}
              clearLabel={`Stop asking about ${focus.name}`}
              onClear={() => onFocusChange(null)}
            />
          )}
          {language && (
            <InputChip
              label={`Answering in ${languageName(language)}`}
              clearLabel={`Stop answering in ${languageName(language)}`}
              onClear={() => onLanguageChange(null)}
            />
          )}
          {uploading && (
            <span role="status" className="inline-flex min-w-0 max-w-full">
              <InputChip label={`Reading ${uploading}…`} />
            </span>
          )}
          {attached && (
            // The x only takes the document off this message. It stays in the medical history.
            <InputChip
              label={`${attached.name} attached`}
              clearLabel="Remove from this message"
              onClear={attachment?.onRemove}
            />
          )}
          <VoiceStatus state={voice.state} seconds={voice.seconds} level={voice.level} />
        </div>
      )}

      <form className="relative flex items-end gap-2" onSubmit={onSubmit}>
        {menu.list && (
          <TagMenu
            id={menuId}
            label={TAG_MENU_LABELS[menu.list.sign]}
            sign={menu.list.sign}
            options={menu.list.options}
            activeIndex={menu.list.active}
            onPick={menu.pick}
            onHover={menu.highlight}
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
            aria-describedby={hintId}
            aria-autocomplete="list"
            aria-controls={menu.list ? menuId : undefined}
            aria-activedescendant={menu.list ? tagOptionId(menuId, menu.list.active) : undefined}
            onChange={(event) => {
              onChange(event.target.value);
              menu.sync(event.target);
            }}
            onSelect={(event) => menu.sync(event.currentTarget)}
            onBlur={menu.close}
            onKeyDown={onKeyDown}
            className={`input resize-none ${TEXT_AREA}`}
          />
          {/* Falls back to the placeholder so a long hint is not cut off on a narrow screen.
              The extra space gives a trailing empty line its height. */}
          <div className={HIDDEN_COPY} aria-hidden>
            {value || placeholder}{" "}
          </div>
        </div>

        {/* Both tooltips sit above this row, which keeps them inside the card. */}
        <AttachButton onPick={attachment?.onPick ?? null} busy={uploading !== null} />
        <VoiceButton voice={voice} blocked={disabled || answering || uploading !== null} />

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
      <p id={hintId} className="mt-1.5 text-xs text-slate-500">
        {hint}
      </p>
    </div>
  );
}
