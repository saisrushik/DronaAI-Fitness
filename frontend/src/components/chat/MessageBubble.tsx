import { useState } from "react";
import type { ChatMessage } from "../../lib/chat";
import Tooltip from "../Tooltip";
import { SpeakerIcon } from "./icons";
import type { Language } from "./languages";
import TranslateMenu from "./TranslateMenu";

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
  // Translation is not connected yet, so the choice only lasts while the message is on screen.
  const [language, setLanguage] = useState<Language | null>(null);

  return (
    <div className="flex justify-start">
      <div className={COLUMN}>
        <p className={message.status === "blocked" ? BLOCKED_BUBBLE : ASSISTANT_BUBBLE}>
          {message.content}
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
          <TranslateMenu selected={language} onSelect={setLanguage} />
          {message.status === "stopped" && <StoppedLabel />}
        </div>
        {language && (
          <p className="mt-1 text-xs text-slate-500">
            Translation to {language.name} will be added in the next phase, with Sarvam Translate.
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
        <p className={USER_BUBBLE}>{message.content}</p>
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
