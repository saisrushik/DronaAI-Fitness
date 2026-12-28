import { useId, useRef, type FormEvent, type KeyboardEvent } from "react";
import { MAX_MESSAGE_LENGTH, type Attachment, type Person } from "../../lib/chat";
import Tooltip from "../Tooltip";
import AttachButton from "./AttachButton";
import { MicIcon, SendIcon, StopIcon } from "./icons";
import InputChip from "./InputChip";
import { INPUT_BUTTON_OFF, ONE_LINE } from "./inputStyles";
import { languageName } from "./languages";
import TagMenu from "./TagMenu";
import { TAG_MENU_LABELS, tagOptionId } from "./tags";
import { useTagMenu } from "./useTagMenu";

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
  const menu = useTagMenu(textarea, {
    value,
    onChange,
    people,
    onPickPerson: onFocusChange,
    onPickLanguage: (picked) => onLanguageChange(picked.code),
  });
  const uploading = attachment?.uploading ?? null;
  const attached = attachment?.attached ?? null;
  // A document can be sent on its own, without any text.
  const canSend =
    !disabled && !answering && !uploading && (value.trim() !== "" || attached !== null);

  const send = () => {
    if (!canSend) return;
    menu.close();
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
      {error && (
        <p role="alert" className="mb-2 rounded-lg bg-red-50 px-3 py-2 text-sm text-red-700">
          {error}
        </p>
      )}

      {(focus || language || uploading || attached) && (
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
        {/* Not connected yet. `aria-disabled` keeps it reachable, so the tooltip can explain why. */}
        <Tooltip
          text="Voice input will be added in the next phase, with Sarvam Saaras (speech to text)."
          placement="row-end"
        >
          <button
            type="button"
            aria-disabled="true"
            aria-label="Voice input"
            className={INPUT_BUTTON_OFF}
          >
            <MicIcon />
          </button>
        </Tooltip>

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
