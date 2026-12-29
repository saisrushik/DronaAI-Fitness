import { useEffect, useRef, useState } from "react";
import { ApiError, errorMessage } from "../lib/api";
import {
  chatApi,
  forgetTranslations,
  latestAnswer,
  localMessage,
  streamAnswer,
  streamRegeneration,
  type Attachment,
  type ChatMessage,
  type ChatSession,
  type Person,
  type StreamEvent,
} from "../lib/chat";
import { isoDay } from "../lib/progress";
import { forgetSpeech } from "../lib/voice";
import { useChatSessions } from "./useChatSessions";

/** The answer that is being produced right now. */
export interface AnswerInProgress {
  /** What the assistant is doing, for example "Reading your diet plan". */
  status: string;
  /** The answer so far. */
  text: string;
}

const CUT_SHORT = "The answer was cut short. Please try again.";

/** One answer being produced, from the click that asked for it until it is over. */
interface Turn {
  controller: AbortController;
  /** False once the user has left this chat. Anything that arrives after that is dropped. */
  onScreen: () => boolean;
  /** What the answer was asked with, to tell later whether the user changed it meanwhile. */
  askedWith: { focusId: string | null; language: string | null };
}

/** How the stream of an answer ended. */
interface StreamEnd {
  /** True when the server ended it itself: with the whole answer, or by saying what went wrong. */
  finished: boolean;
  /** The text that arrived. */
  partial: string;
  /** Why the request failed or stopped, if it did. */
  failure: unknown;
}

/** What only one kind of answer needs done when an event arrives. */
interface StreamSteps {
  user?: (message: ChatMessage) => void;
  done?: () => void;
  error?: () => void;
}

/** Drops what was kept for an answer's old text, once that text has changed. */
function forgetAnswer(messageId: string) {
  forgetTranslations(messageId);
  forgetSpeech(messageId);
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
    if (err instanceof ApiError && err.status === 403) setNotice(errorMessage(err));
    else setError(errorMessage(err));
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
   * After a stop or a broken connection: shows what the server stored. `unfinished` is the
   * answer as far as it got on screen, and `replaced` the answer it was being written in
   * place of, if any. Returns the stored messages, or null if they could not be loaded.
   */
  const showStored = async (
    sessionId: string,
    onScreen: () => boolean,
    unfinished: ChatMessage | null,
    replaced: ChatMessage | null = null,
  ) => {
    const stored = await chatApi.messages(sessionId).catch((err: unknown) => {
      if (onScreen()) report(err);
      return null;
    });
    if (!onScreen()) return stored;
    setMessages((current) => {
      const shown = stored ?? current;
      const last = shown[shown.length - 1];
      // The server may not have saved the unfinished answer yet. The chat then still ends
      // with the question, or with the replaced answer as it was, and the text already
      // shown stays instead.
      const untouched =
        replaced !== null &&
        last?.id === replaced.id &&
        last.content === replaced.content &&
        last.status === replaced.status;
      if (!unfinished || (last?.role === "assistant" && !untouched)) return shown;
      return [...shown.filter((message) => message.id !== unfinished.id), unfinished];
    });
    return stored;
  };

  /**
   * Starts an answer. From here until `endTurn` the input is blocked and Stop works.
   * Returns null when the chat is busy with something else.
   */
  const beginTurn = (): Turn | null => {
    if (running.current || loadingMessages) return null;
    const controller = new AbortController();
    running.current = controller;
    setAnswer({ status: "", text: "" });
    setError("");
    return {
      controller,
      onScreen: () => running.current === controller,
      askedWith: { focusId: focus?.id ?? null, language },
    };
  };

  const endTurn = ({ onScreen }: Turn) => {
    if (!onScreen()) return;
    running.current = null;
    setAnswer(null);
  };

  /**
   * Shows an answer as its events arrive. `request` makes the call and passes the events
   * on. Resolves when the stream is over, however it ended.
   */
  const receive = async (
    { onScreen, askedWith }: Turn,
    request: (onEvent: (event: StreamEvent) => void) => Promise<void>,
    steps: StreamSteps = {},
  ): Promise<StreamEnd> => {
    const end: StreamEnd = { finished: false, partial: "", failure: null };

    const onEvent = (event: StreamEvent) => {
      if (!onScreen()) return;
      switch (event.type) {
        case "user":
          steps.user?.(event.message);
          break;
        case "status":
          setAnswer((current) => current && { ...current, status: event.text });
          break;
        case "delta":
          end.partial += event.text;
          // A status such as "Reading your diet plan" is over once the answer starts.
          setAnswer({ status: "", text: end.partial });
          break;
        case "done":
          end.finished = true;
          steps.done?.();
          setMessages((current) => [...current, event.message]);
          setAnswer(null);
          list.moveToTop(event.session);
          // The server may have picked up an "@name" or "#language" typed by hand, so follow
          // its focus and language, unless the user changed them while the answer was arriving.
          setFocus((current) =>
            (current?.id ?? null) === askedWith.focusId ? event.session.focus : current,
          );
          setLanguage((current) =>
            current === askedWith.language ? event.session.language : current,
          );
          break;
        case "error":
          end.finished = true;
          setAnswer(null);
          setError(event.detail || CUT_SHORT);
          steps.error?.();
          break;
      }
    };

    try {
      await request(onEvent);
    } catch (err) {
      end.failure = err;
    }
    return end;
  };

  /**
   * Sends a message, with a medical document if one is attached, and shows the answer as it
   * arrives. Resolves to false when the message was not saved, so the caller can give the
   * text and the document back.
   */
  const send = async (content: string, attachment: Attachment | null = null): Promise<boolean> => {
    const text = content.trim();
    const turn = text ? beginTurn() : null;
    if (!turn) return false;
    const { controller, onScreen, askedWith } = turn;

    const sent = localMessage("user", text, { attachment });
    const countBefore = messages.length;
    setMessages((current) => [...current, sent]);

    let sessionId = activeRef.current;
    let stored = false;

    const { finished, partial, failure } = await receive(
      turn,
      async (onEvent) => {
        if (!sessionId) {
          // A new chat is only saved once it has a first message.
          const session = await chatApi.createSession();
          list.moveToTop({ ...session, focus, language });
          if (!onScreen()) return;
          sessionId = session.id;
          activeRef.current = session.id;
          setActiveId(session.id);
        }
        const message = {
          content: text,
          focus_id: askedWith.focusId,
          language: askedWith.language,
          document_id: attachment?.id,
          today: isoDay(new Date()),
        };
        await streamAnswer(sessionId, message, controller.signal, onEvent);
      },
      {
        user: (message) => {
          stored = true;
          setNotice("");
          setMessages((current) =>
            current.map((other) => (other.id === sent.id ? message : other)),
          );
        },
      },
    );
    if (!onScreen()) return stored;

    if (!finished) {
      const stopped = controller.signal.aborted;
      if (!stopped) report(failure ?? new Error(CUT_SHORT));
      if (sessionId && (stopped || stored)) {
        const unfinished = partial
          ? localMessage("assistant", partial, { status: "stopped" })
          : null;
        const reloaded = await showStored(sessionId, onScreen, unfinished);
        // If the reload failed the message is still on screen, so it is not handed back either.
        stored ||= !reloaded || reloaded.slice(countBefore).some((m) => m.role === "user");
        // The "done" event never came, so ask the server for the chat's title and position.
        list.load().catch(() => undefined);
      } else {
        setMessages((current) => current.filter((message) => message.id !== sent.id));
      }
    }

    endTurn(turn);
    return stored;
  };

  /**
   * Has the chat's latest answer written again, in the same place. If that does not work
   * out, the old answer is put back as it was.
   */
  const regenerate = async () => {
    const old = latestAnswer(messages);
    const sessionId = activeRef.current;
    const turn = old && sessionId ? beginTurn() : null;
    if (!old || !sessionId || !turn) return;
    const { controller, onScreen } = turn;
    const putBack = () => setMessages((current) => [...current, old]);

    // The answer in progress takes the old one's place: it was the chat's last message.
    // Taking the old one off the screen also ends its reading aloud and its translation.
    setMessages((current) => current.filter((message) => message.id !== old.id));

    const { finished, partial, failure } = await receive(
      turn,
      (onEvent) => streamRegeneration(old.id, isoDay(new Date()), controller.signal, onEvent),
      { done: () => forgetAnswer(old.id), error: putBack },
    );
    if (!onScreen()) return;

    if (!finished) {
      if (!controller.signal.aborted) report(failure ?? new Error(CUT_SHORT));
      if (partial) {
        // The server keeps the text that had arrived as the answer, in the old one's place.
        forgetAnswer(old.id);
        const unfinished: ChatMessage = { ...old, content: partial, status: "stopped" };
        await showStored(sessionId, onScreen, unfinished, old);
        list.load().catch(() => undefined);
      } else {
        // Nothing arrived, so nothing changed on the server.
        putBack();
      }
    }

    endTurn(turn);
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
    regenerate,
    stop,
    changeFocus,
    changeLanguage,
    rename: list.rename,
    remove,
  };
}
