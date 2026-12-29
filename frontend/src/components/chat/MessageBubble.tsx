import { DEFAULT_LANGUAGE, isStored, type ChatMessage } from "../../lib/chat";
import { PaperclipIcon } from "../icons";
import DronaAvatar from "./DronaAvatar";
import { languageName } from "./languages";
import ReadAloudButton from "./ReadAloudButton";
import RegenerateButton from "./RegenerateButton";
import TranslateMenu from "./TranslateMenu";
import { useMessageTranslation } from "./useMessageTranslation";
import { useReadAloud } from "./useReadAloud";

const BUBBLE = "w-fit max-w-full whitespace-pre-wrap break-words rounded-2xl px-4 py-2 text-sm";
const ASSISTANT_BUBBLE = `${BUBBLE} rounded-tl-sm bg-slate-100`;
const BLOCKED_BUBBLE = `${BUBBLE} rounded-tl-sm border border-amber-200 bg-amber-50 text-amber-900`;
const USER_BUBBLE = `${BUBBLE} rounded-tr-sm bg-indigo-600 text-white`;

// The column a bubble sits in. It caps the width and holds anything shown under the bubble.
const COLUMN = "flex min-w-0 max-w-[85%] flex-col sm:max-w-xl";
// An answer: the assistant's face, then the column with the bubble.
const ANSWER_ROW = "flex items-start justify-start gap-2";

function StoppedLabel() {
  return <span className="text-xs text-slate-500">Stopped</span>;
}

interface Props {
  message: ChatMessage;
  /** Given only for the answer that can be written again: the latest one of the chat. */
  onRegenerate?: () => void;
}

function AssistantMessage({ message, onRegenerate }: Props) {
  const translation = useMessageTranslation(message);
  const reading = useReadAloud(message.id, translation.shownIn);
  const translatedTo = translation.language && languageName(translation.language);

  return (
    <div className={ANSWER_ROW}>
      <DronaAvatar />
      <div className={COLUMN}>
        <p className={message.status === "blocked" ? BLOCKED_BUBBLE : ASSISTANT_BUBBLE}>
          {translation.text}
        </p>
        <div className="mt-1 flex items-center gap-1">
          {/* The server can only read aloud, translate and rewrite an answer it has stored. */}
          {isStored(message) && (
            <>
              <ReadAloudButton
                language={translation.shownIn}
                state={reading.state}
                onToggle={reading.toggle}
              />
              <TranslateMenu
                own={message.language ?? DEFAULT_LANGUAGE}
                selected={translation.showOriginal ? null : translation.language}
                onSelect={(code) => void translation.translate(code)}
              />
              {onRegenerate && <RegenerateButton onClick={onRegenerate} />}
            </>
          )}
          {message.status === "stopped" && <StoppedLabel />}
          {translation.translating && (
            <span role="status" className="text-xs text-slate-500">
              Translating…
            </span>
          )}
          {reading.state === "loading" && (
            <span role="status" className="text-xs text-slate-500">
              Preparing audio…
            </span>
          )}
        </div>
        {(translation.error || reading.error) && (
          <p role="alert" className="mt-1 text-xs text-red-600">
            {translation.error || reading.error}
          </p>
        )}
        {translatedTo && (
          <p className="mt-1 flex flex-wrap items-center gap-x-2 gap-y-1 text-xs text-slate-500">
            {!translation.showOriginal && (
              <span>Translated to {translatedTo} with Sarvam Translate</span>
            )}
            <button type="button" className="btn-soft btn-sm" onClick={translation.toggleOriginal}>
              {translation.showOriginal ? `Show ${translatedTo}` : "Show original"}
            </button>
          </p>
        )}
      </div>
    </div>
  );
}

function UserMessage({ message }: { message: ChatMessage }) {
  return (
    <div className="flex justify-end">
      <div className={`${COLUMN} items-end gap-1`}>
        <div className={USER_BUBBLE}>
          {message.attachment && (
            <p className="mb-1.5 flex items-center gap-1.5 border-b border-white/25 pb-1.5 text-xs text-indigo-100">
              <PaperclipIcon className="h-3.5 w-3.5 shrink-0" />
              <span className="sr-only">Attached: </span>
              <span className="min-w-0 break-all">{message.attachment.name}</span>
            </p>
          )}
          <p>{message.content}</p>
        </div>
        {message.status === "stopped" && <StoppedLabel />}
      </div>
    </div>
  );
}

export default function MessageBubble({ message, onRegenerate }: Props) {
  return message.role === "user" ? (
    <UserMessage message={message} />
  ) : (
    <AssistantMessage message={message} onRegenerate={onRegenerate} />
  );
}

/** The answer while it is still being written. */
export function GrowingAnswer({ text }: { text: string }) {
  return (
    <div className={ANSWER_ROW}>
      <DronaAvatar />
      <div className={COLUMN}>
        <p className={ASSISTANT_BUBBLE}>{text}</p>
      </div>
    </div>
  );
}
