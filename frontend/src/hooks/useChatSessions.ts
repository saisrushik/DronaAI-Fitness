import { useCallback, useState } from "react";
import { chatApi, type ChatSession } from "../lib/chat";

/** The list of chats in the sidebar and the changes that can be made to it. */
export function useChatSessions() {
  const [sessions, setSessions] = useState<ChatSession[]>([]);
  const [loading, setLoading] = useState(true);

  const load = useCallback(async () => {
    try {
      setSessions(await chatApi.sessions());
    } finally {
      setLoading(false);
    }
  }, []);

  /** Adds or updates a chat and puts it first, as the most recently used. */
  const moveToTop = useCallback((session: ChatSession) => {
    setSessions((current) => [session, ...current.filter((other) => other.id !== session.id)]);
  }, []);

  const update = useCallback((id: string, changes: Partial<ChatSession>) => {
    setSessions((current) =>
      current.map((session) => (session.id === id ? { ...session, ...changes } : session)),
    );
  }, []);

  const rename = useCallback(
    async (id: string, title: string) => {
      const renamed = await chatApi.renameSession(id, title);
      update(id, { title: renamed.title });
    },
    [update],
  );

  const remove = useCallback(async (id: string) => {
    await chatApi.deleteSession(id);
    setSessions((current) => current.filter((session) => session.id !== id));
  }, []);

  return { sessions, loading, load, moveToTop, update, rename, remove };
}
