import { useEffect, useRef } from "react";
import type { AnswerInProgress } from "../../hooks/useChat";
import { latestAnswer, type ChatMessage } from "../../lib/chat";
import DronaAvatar from "./DronaAvatar";
import MessageBubble, { GrowingAnswer } from "./MessageBubble";

// How far from the bottom (in pixels) still counts as following the conversation.
const FOLLOW_DISTANCE = 80;

const DOT = "h-1.5 w-1.5 animate-bounce rounded-full bg-indigo-400 motion-reduce:animate-none";

interface StatusProps {
  text: string;
  /** The answer above it already shows the face, so the line only lines up with its bubble. */
  underAnswer: boolean;
}

function StatusLine({ text, underAnswer }: StatusProps) {
  return (
    <p
      className={`mt-4 flex items-center gap-2 text-sm text-slate-500 ${underAnswer ? "pl-10" : ""}`}
    >
      {/* Decorative here: a name would be read out again with every new status. */}
      {!underAnswer && (
        <DronaAvatar decorative className="h-8 w-8 animate-pulse motion-reduce:animate-none" />
      )}
      <span className="flex items-center gap-1" aria-hidden>
        <span className={`${DOT} [animation-delay:-0.3s]`} />
        <span className={`${DOT} [animation-delay:-0.15s]`} />
        <span className={DOT} />
      </span>
      {text}
    </p>
  );
}

interface Props {
  messages: ChatMessage[];
  /** The answer being produced right now, if any. */
  answer: AnswerInProgress | null;
  /** Has the latest answer written again. */
  onRegenerate: () => void;
}

export default function MessageList({ messages, answer, onRegenerate }: Props) {
  const scroller = useRef<HTMLDivElement>(null);
  // False once the user scrolls up to read, so new content stops pulling them down.
  const following = useRef(true);
  const messageCount = useRef(0);

  const onScroll = () => {
    const el = scroller.current;
    if (!el) return;
    following.current = el.scrollHeight - el.scrollTop - el.clientHeight < FOLLOW_DISTANCE;
  };

  useEffect(() => {
    const el = scroller.current;
    if (!el) return;
    // A message the user has just sent always comes into view.
    const sentNow =
      messages.length > messageCount.current && messages[messages.length - 1]?.role === "user";
    messageCount.current = messages.length;
    if (sentNow) following.current = true;
    if (following.current) el.scrollTop = el.scrollHeight;
  }, [messages, answer]);

  // Before any text arrives the status line shows what the assistant is doing.
  const status = answer && (answer.status || (answer.text ? "" : "Thinking"));
  // Only the latest answer can be written again, and not while one is being produced.
  const regenerable = answer ? null : latestAnswer(messages);

  return (
    <div ref={scroller} onScroll={onScroll} className="min-h-0 flex-1 overflow-y-auto px-4 py-4">
      <div className="space-y-4">
        {messages.map((message) => (
          <MessageBubble
            key={message.id}
            message={message}
            onRegenerate={message === regenerable ? onRegenerate : undefined}
          />
        ))}
        {answer?.text && <GrowingAnswer text={answer.text} />}
      </div>
      {/* Always present, so screen readers announce each new status. */}
      <div aria-live="polite">
        {status && <StatusLine text={status} underAnswer={Boolean(answer?.text)} />}
      </div>
    </div>
  );
}
