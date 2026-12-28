import { DEFAULT_LANGUAGE, isStored, type ChatMessage } from "../../lib/chat";
import { PaperclipIcon } from "../icons";
import Tooltip from "../Tooltip";
import { SpeakerIcon } from "./icons";
import { languageName } from "./languages";
import TranslateMenu from "./TranslateMenu";
import { useMessageTranslation } from "./useMessageTranslation";

const BUBBLE = "w-fit max-w-full whitespace-pre-wrap break-words rounded-2xl px-4 py-2 text-sm";
const ASSISTANT_BUBBLE = `${BUBBLE} rounded-tl-sm bg-slate-100`;
const BLOCKED_BUBBLE = `${BUBBLE} rounded-tl-sm border border-amber-200 bg-amber-50 text-amber-900`;
const USER_BUBBLE = `${BUBBLE} rounded-tr-sm bg-indigo-600 text-white`;

// The column a bubble sits in. It caps the width and holds anything shown under the bubble.
const COLUMN = "flex min-w-0 max-w-[85%] flex-col sm:max-w-xl";

function StoppedLabel() {
  return <span className="text-xs text-slate-500">Stopped</span>;
}

function AssistantMessage({ message }: { message: ChatMessage }) {
  const translation = useMessageTranslation(message);
  const translatedTo = translation.language && languageName(translation.language);

  return (
    <div className="flex justify-start">
      <div className={COLUMN}>
        <p className={message.status === "blocked" ? BLOCKED_BUBBLE : ASSISTANT_BUBBLE}>
          {translation.text}
        </p>
        <div className="mt-1 flex items-center gap-1">
          {/* Not connected yet. `aria-disabled` keeps it reachable, so the tooltip can explain why. */}
          <Tooltip text="Read aloud will be added in the next phase, with Sarvam Bulbul (text to speech).">
            <button
              type="button"
              aria-disabled="true"
              aria-label="Read aloud"
              className="grid h-8 w-8 cursor-not-allowed place-items-center rounded-lg text-slate-300"
            >
              <SpeakerIcon className="h-4 w-4" />
            </button>
          </Tooltip>
          {/* The server can only translate an answer it has stored. */}
          {isStored(message) && (
            <TranslateMenu
              own={message.language ?? DEFAULT_LANGUAGE}
              selected={translation.showOriginal ? null : translation.language}
              onSelect={(code) => void translation.translate(code)}
            />
          )}
          {message.status === "stopped" && <StoppedLabel />}
          {translation.translating && (
            <span role="status" className="text-xs text-slate-500">
              Translating…
            </span>
          )}
        </div>
        {translation.error && (
          <p role="alert" className="mt-1 text-xs text-red-600">
            {translation.error}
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

export default function MessageBubble({ message }: { message: ChatMessage }) {
  return message.role === "user" ? (
    <UserMessage message={message} />
  ) : (
    <AssistantMessage message={message} />
  );
}

/** The answer while it is still being written. */
export function GrowingAnswer({ text }: { text: string }) {
  return (
    <div className="flex justify-start">
      <div className={COLUMN}>
        <p className={ASSISTANT_BUBBLE}>{text}</p>
      </div>
    </div>
  );
}
