import { useState } from "react";
import ChatInput from "../components/chat/ChatInput";
import EmptyState from "../components/chat/EmptyState";
import { ChatsIcon } from "../components/chat/icons";
import MessageList from "../components/chat/MessageList";
import SessionList from "../components/chat/SessionList";
import { useAuth, type Role } from "../context/AuthContext";
import { useChat } from "../hooks/useChat";
import { useChatAttachment } from "../hooks/useChatAttachment";
import type { ChatSession } from "../lib/chat";

// Kept short: a long placeholder wraps on a phone and makes the empty box tall.
const PLACEHOLDERS: Record<Role, string> = {
  coach: "Ask anything",
  customer: "Ask about your plan",
};
const HINTS: Record<Role, string> = {
  coach: "Type @ to ask about a customer, # to choose the answer language.",
  customer: "Type @ to mention your coach, # to choose the answer language.",
};

// Sent when a document is attached and nothing was typed.
const DOCUMENT_ONLY_MESSAGE = "Please go through the medical document I uploaded.";

const SESSION_LIST_ID = "chat-sessions";

export default function ChatPage() {
  const { user } = useAuth();
  const chat = useChat();
  const attachment = useChatAttachment();
  const [draft, setDraft] = useState("");
  // Small screens only: the list of chats opens as a panel over the conversation.
  const [listOpen, setListOpen] = useState(false);

  if (!user) return null;

  const title = chat.sessions.find((session) => session.id === chat.activeId)?.title ?? "New chat";
  const answering = chat.answer !== null;
  const empty = chat.messages.length === 0 && !answering;

  const sendDraft = async () => {
    const text = draft;
    const document = attachment.attached;
    setDraft("");
    attachment.detach();
    const saved = await chat.send(text.trim() || (document ? DOCUMENT_ONLY_MESSAGE : ""), document);
    if (saved) return;
    // Nothing was saved, so hand the text back unless something new has been typed since.
    setDraft((current) => current || text);
    if (document) attachment.restore(document);
  };

  const openSession = (session: ChatSession) => {
    setListOpen(false);
    void chat.open(session);
  };

  const startNew = () => {
    setListOpen(false);
    chat.startNew();
  };

  const conversation = () => {
    if (chat.loadingMessages) {
      return (
        <p className="grid flex-1 place-items-center text-sm text-slate-500">Loading messages…</p>
      );
    }
    if (!empty) {
      return (
        <MessageList
          messages={chat.messages}
          answer={chat.answer}
          onRegenerate={() => void chat.regenerate()}
        />
      );
    }
    // When the assistant is not available there is nothing to suggest.
    if (chat.notice) return <div className="flex-1" />;
    return <EmptyState firstName={user.first_name} role={user.role} onPick={chat.send} />;
  };

  return (
    // Sized to the screen below the navbar, so only the messages scroll and not the whole window.
    <div className="card relative flex h-[calc(100dvh-7rem)] min-h-[26rem] overflow-hidden p-0 sm:h-[calc(100dvh-8rem)] sm:p-0">
      <SessionList
        id={SESSION_LIST_ID}
        sessions={chat.sessions}
        activeId={chat.activeId}
        loading={chat.loadingSessions}
        open={listOpen}
        onClose={() => setListOpen(false)}
        onNew={startNew}
        onSelect={openSession}
        onRename={chat.rename}
        onDelete={chat.remove}
      />

      {/* While the list covers it on a small screen, the conversation is also hidden from the keyboard. */}
      <section className={`flex min-w-0 flex-1 flex-col ${listOpen ? "invisible md:visible" : ""}`}>
        <header className="flex items-center gap-3 border-b border-slate-100 px-4 py-3">
          <button
            type="button"
            className="btn-secondary btn-sm shrink-0 md:hidden"
            onClick={() => setListOpen(true)}
            aria-expanded={listOpen}
            aria-controls={SESSION_LIST_ID}
          >
            <ChatsIcon className="h-4 w-4" />
            Chats
          </button>
          <div className="min-w-0">
            <h1 className="font-semibold leading-tight text-slate-900">Chat Assistant</h1>
            <p className="truncate text-xs text-slate-500">{title}</p>
          </div>
        </header>

        {chat.notice && (
          <p
            role="status"
            className="mx-4 mt-4 rounded-xl border border-slate-200 bg-slate-50 px-4 py-3 text-sm text-slate-700"
          >
            {chat.notice}
          </p>
        )}

        {conversation()}

        <ChatInput
          value={draft}
          onChange={setDraft}
          onSend={sendDraft}
          onStop={chat.stop}
          answering={answering}
          disabled={chat.loadingMessages}
          placeholder={PLACEHOLDERS[user.role]}
          hint={HINTS[user.role]}
          people={chat.people}
          focus={chat.focus}
          onFocusChange={chat.changeFocus}
          language={chat.language}
          onLanguageChange={chat.changeLanguage}
          attachment={
            user.role === "customer"
              ? {
                  uploading: attachment.uploading,
                  attached: attachment.attached,
                  onPick: (file) => void attachment.attach(file),
                  onRemove: attachment.detach,
                }
              : null
          }
          error={attachment.error || chat.error}
        />
      </section>
    </div>
  );
}
