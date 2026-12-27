import { useState } from "react";
import type { ChatSession } from "../../lib/chat";
import DeleteSessionModal from "./DeleteSessionModal";
import { CloseIcon, PlusIcon } from "./icons";
import SessionRow from "./SessionRow";

interface Props {
  id: string;
  sessions: ChatSession[];
  activeId: string | null;
  loading: boolean;
  /** Small screens only: whether the list is showing as a panel over the conversation. */
  open: boolean;
  onClose: () => void;
  onNew: () => void;
  onSelect: (session: ChatSession) => void;
  onRename: (id: string, title: string) => Promise<void>;
  onDelete: (id: string) => Promise<void>;
}

export default function SessionList({
  id,
  sessions,
  activeId,
  loading,
  open,
  onClose,
  onNew,
  onSelect,
  onRename,
  onDelete,
}: Props) {
  const [deleting, setDeleting] = useState<ChatSession | null>(null);

  return (
    <>
      <aside
        id={id}
        aria-label="Chats"
        className={`${
          open ? "flex" : "hidden"
        } absolute inset-0 z-10 flex-col bg-white md:static md:z-auto md:flex md:w-64 md:shrink-0 md:border-r md:border-slate-200`}
      >
        <div className="flex items-center justify-between px-4 pt-3 md:hidden">
          <h2 className="font-semibold text-slate-900">Chats</h2>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close chats"
            className="grid h-9 w-9 place-items-center rounded-lg text-slate-500 hover:bg-slate-100 hover:text-slate-800"
          >
            <CloseIcon />
          </button>
        </div>

        <div className="p-3">
          <button type="button" className="btn-primary w-full" onClick={onNew}>
            <PlusIcon className="h-4 w-4" />
            New chat
          </button>
        </div>

        {sessions.length === 0 ? (
          <p className="px-4 py-2 text-sm text-slate-500">
            {loading ? "Loading chats…" : "No chats yet."}
          </p>
        ) : (
          <ul className="min-h-0 flex-1 space-y-1 overflow-y-auto px-3 pb-3">
            {sessions.map((session) => (
              <SessionRow
                key={session.id}
                session={session}
                active={session.id === activeId}
                onSelect={() => onSelect(session)}
                onRename={onRename}
                onAskDelete={() => setDeleting(session)}
              />
            ))}
          </ul>
        )}
      </aside>

      {/* Outside the panel, so it still shows if the panel is hidden. */}
      {deleting && (
        <DeleteSessionModal
          session={deleting}
          onClose={() => setDeleting(null)}
          onDelete={onDelete}
        />
      )}
    </>
  );
}
