import { useEffect, useRef, useState } from "react";
import { ApiError } from "../lib/api";
import {
  chatApi,
  streamAnswer,
  type ChatMessage,
  type ChatSession,
  type MessageStatus,
  type Person,
  type StreamEvent,
} from "../lib/chat";
import { useChatSessions } from "./useChatSessions";

/** The answer that is being produced right now. */
export interface AnswerInProgress {
  /** What the assistant is doing, for example "Reading your diet plan". */
  status: string;
  /** The answer so far. */
  text: string;
}

const CUT_SHORT = "The answer was cut short. Please try again.";

function errorText(error: unknown): string {
  // fetch() fails with a TypeError when the server cannot be reached.
  if (error instanceof TypeError) {
    return "Could not reach the server. Check your connection and try again.";
  }
  return error instanceof Error ? error.message : "Something went wrong. Please try again.";
}

let localIds = 0;

/** A message that exists only on this screen, shown until the stored one is known. */
function localMessage(
  role: ChatMessage["role"],
  content: string,
  status: MessageStatus = "complete",
): ChatMessage {
  localIds += 1;
  return { id: `local-${localIds}`, role, content, status, created_at: new Date().toISOString() };
}

/** Everything the chat page shows and can do: the chats, the open conversation and sending. */
export function useChat() {
  const list = useChatSessions();
  // null is a new chat that has not been saved yet.
  const [activeId, setActiveId] = useState<string | null>(null);
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [loadingMessages, setLoadingMessages] = useState(false);
  const [answer, setAnswer] = useState<AnswerInProgress | null>(null);
  const [people, setPeople] = useState<Person[]>([]);
  const [focus, setFocus] = useState<Person | null>(null);
  // Code of the language to answer in. null means English.
  const [language, setLanguage] = useState<string | null>(null);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  // Same value as `activeId`, readable by work that finishes after the user has moved on.
  const activeRef = useRef<string | null>(null);
  // The request behind the answer on screen. Cleared as soon as that answer is no longer wanted.
  const running = useRef<AbortController | null>(null);

  const report = (err: unknown) => {
    // A 403 means the assistant is not available, which is different from a failed message.
    if (err instanceof ApiError && err.status === 403) setNotice(errorText(err));
    else setError(errorText(err));
  };

  // Runs once when the page opens, and stops any answer in progress when the page is left.
  useEffect(() => {
    list.load().catch(report);
    // Mentions are an extra, so the chat still works when this list cannot be loaded.
    chatApi
      .people()
      .then(setPeople)
      .catch(() => undefined);
    return () => {
      running.current?.abort();
      running.current = null;
    };
  }, []);

  /**
   * Shows an empty conversation and drops any answer still being produced.
   * Pass the chat to show, or null for a new chat.
   */
  const reset = (session: ChatSession | null) => {
    running.current?.abort();
    running.current = null;
    activeRef.current = session?.id ?? null;
    setActiveId(session?.id ?? null);
    setMessages([]);
    setLoadingMessages(false);
    setAnswer(null);
    setFocus(session?.focus ?? null);
    setLanguage(session?.language ?? null);
    setError("");
  };

  const startNew = () => reset(null);

  const open = async (session: ChatSession) => {
    if (session.id === activeRef.current) return;
    reset(session);
    setLoadingMessages(true);
    const stillOpen = () => activeRef.current === session.id;
    try {
      const stored = await chatApi.messages(session.id);
      if (!stillOpen()) return;
      setMessages(stored);
      setNotice("");
    } catch (err) {
      if (stillOpen()) report(err);
    } finally {
      if (stillOpen()) setLoadingMessages(false);
    }
  };

  /**
   * After a stop or a broken connection: shows what the server stored.
   * Returns the stored messages, or null if they could not be loaded.
   */
  const showStored = async (sessionId: string, partial: string, onScreen: () => boolean) => {
    const stored = await chatApi.messages(sessionId).catch((err: unknown) => {
      if (onScreen()) report(err);
      return null;
    });
    if (!onScreen()) return stored;
    // The server may not have saved the unfinished answer yet, so the text already shown stays.
    const unsaved = partial ? [localMessage("assistant", partial, "stopped")] : [];
    setMessages((current) => {
      const shown = stored ?? current;
      return shown[shown.length - 1]?.role === "assistant" ? shown : [...shown, ...unsaved];
    });
    return stored;
  };

  /**
   * Sends a message and shows the answer as it arrives.
   * Resolves to false when the message was not saved, so the caller can give the text back.
   */
  const send = async (content: string): Promise<boolean> => {
    const text = content.trim();
    if (!text || running.current || loadingMessages) return false;

    const controller = new AbortController();
    running.current = controller;
    // False once the user has left this chat. Anything that arrives after that is dropped.
    const onScreen = () => running.current === controller;

    const sent = localMessage("user", text);
    const countBefore = messages.length;
    // What this message is sent with, to tell later whether the user changed it meanwhile.
    const sentWith = { focusId: focus?.id ?? null, language };
    setMessages((current) => [...current, sent]);
    setAnswer({ status: "", text: "" });
    setError("");

    let sessionId = activeRef.current;
    let stored = false;
    let finished = false;
    let partial = "";
    let failure: unknown = null;

    const onEvent = (event: StreamEvent) => {
      if (!onScreen()) return;
      switch (event.type) {
        case "user":
          stored = true;
          setNotice("");
          setMessages((current) =>
            current.map((message) => (message.id === sent.id ? event.message : message)),
          );
          break;
        case "status":
          setAnswer((current) => current && { ...current, status: event.text });
          break;
        case "delta":
          partial += event.text;
          // A status such as "Reading your diet plan" is over once the answer starts.
          setAnswer({ status: "", text: partial });
          break;
        case "done":
          finished = true;
          setMessages((current) => [...current, event.message]);
          setAnswer(null);
          list.moveToTop(event.session);
          // The server may have picked up an "@name" or "#language" typed by hand, so follow
          // its focus and language, unless the user changed them while the answer was arriving.
          setFocus((current) =>
            (current?.id ?? null) === sentWith.focusId ? event.session.focus : current,
          );
          setLanguage((current) =>
            current === sentWith.language ? event.session.language : current,
          );
          break;
        case "error":
          finished = true;
          setAnswer(null);
          setError(event.detail || CUT_SHORT);
          break;
      }
    };

    try {
      if (!sessionId) {
        // A new chat is only saved once it has a first message.
        const session = await chatApi.createSession();
        list.moveToTop({ ...session, focus, language });
        if (!onScreen()) return false;
        sessionId = session.id;
        activeRef.current = session.id;
        setActiveId(session.id);
      }
      const message = { content: text, focus_id: sentWith.focusId, language: sentWith.language };
      await streamAnswer(sessionId, message, controller.signal, onEvent);
    } catch (err) {
      failure = err;
    }
    if (!onScreen()) return stored;

    if (!finished) {
      const stopped = controller.signal.aborted;
      if (!stopped) report(failure ?? new Error(CUT_SHORT));
      if (sessionId && (stopped || stored)) {
        const reloaded = await showStored(sessionId, partial, onScreen);
        // If the reload failed the message is still on screen, so it is not handed back either.
        stored ||= !reloaded || reloaded.slice(countBefore).some((m) => m.role === "user");
        // The "done" event never came, so ask the server for the chat's title and position.
        list.load().catch(() => undefined);
      } else {
        setMessages((current) => current.filter((message) => message.id !== sent.id));
      }
    }

    if (onScreen()) {
      running.current = null;
      setAnswer(null);
    }
    return stored;
  };

  const stop = () => running.current?.abort();

  const changeFocus = (person: Person | null) => {
    setFocus(person);
    // Kept on the chat as well, so it is still there after a visit to another chat.
    if (activeRef.current) list.update(activeRef.current, { focus: person });
  };

  const changeLanguage = (code: string | null) => {
    setLanguage(code);
    if (activeRef.current) list.update(activeRef.current, { language: code });
  };

  const remove = async (id: string) => {
    await list.remove(id);
    if (activeRef.current === id) startNew();
  };

  return {
    sessions: list.sessions,
    loadingSessions: list.loading,
    activeId,
    messages,
    loadingMessages,
    answer,
    people,
    focus,
    language,
    error,
    notice,
    open,
    startNew,
    send,
    stop,
    changeFocus,
    changeLanguage,
    rename: list.rename,
    remove,
  };
}
