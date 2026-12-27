import { useState, type KeyboardEvent } from "react";
import { MAX_TITLE_LENGTH, type ChatSession } from "../../lib/chat";
import { PencilIcon, TrashIcon } from "./icons";

const ICON_BUTTON =
  "grid h-8 w-8 shrink-0 place-items-center rounded-lg text-slate-400 transition hover:bg-white hover:text-slate-700";

interface RenameProps {
  session: ChatSession;
  onRename: (id: string, title: string) => Promise<void>;
  onDone: () => void;
}

function RenameField({ session, onRename, onDone }: RenameProps) {
  const [title, setTitle] = useState(session.title);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");

  const save = async () => {
    const next = title.trim();
    if (!next || next === session.title) {
      onDone();
      return;
    }
    setSaving(true);
    setError("");
    try {
      await onRename(session.id, next);
      onDone();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not rename this chat");
      setSaving(false);
    }
  };

  const onKeyDown = (event: KeyboardEvent<HTMLInputElement>) => {
    if (event.nativeEvent.isComposing) return;
    if (event.key === "Enter") {
      event.preventDefault();
      void save();
    } else if (event.key === "Escape") {
      event.preventDefault();
      onDone();
    }
  };

  return (
    <>
      <input
        className="input py-1.5"
        value={title}
        maxLength={MAX_TITLE_LENGTH}
        readOnly={saving}
        autoFocus
        aria-label="Chat name"
        onChange={(event) => setTitle(event.target.value)}
        onFocus={(event) => event.target.select()}
        onKeyDown={onKeyDown}
        onBlur={() => !saving && onDone()}
      />
      {error && <p className="mt-1 px-1 text-xs text-red-600">{error}</p>}
    </>
  );
}

interface Props {
  session: ChatSession;
  active: boolean;
  onSelect: () => void;
  onRename: (id: string, title: string) => Promise<void>;
  onAskDelete: () => void;
}

export default function SessionRow({ session, active, onSelect, onRename, onAskDelete }: Props) {
  const [renaming, setRenaming] = useState(false);

  if (renaming) {
    return (
      <li>
        <RenameField session={session} onRename={onRename} onDone={() => setRenaming(false)} />
      </li>
    );
  }

  return (
    <li
      className={`flex items-center rounded-lg pr-1 ${active ? "bg-indigo-50" : "hover:bg-slate-100"}`}
    >
      <button
        type="button"
        onClick={onSelect}
        aria-current={active ? "true" : undefined}
        title={session.title}
        className={`min-w-0 flex-1 truncate px-3 py-2 text-left text-sm ${
          active ? "font-medium text-indigo-700" : "text-slate-700"
        }`}
      >
        {session.title}
      </button>
      <button
        type="button"
        onClick={() => setRenaming(true)}
        className={ICON_BUTTON}
        title="Rename"
        aria-label={`Rename ${session.title}`}
      >
        <PencilIcon className="h-4 w-4" />
      </button>
      <button
        type="button"
        onClick={onAskDelete}
        className={ICON_BUTTON}
        title="Delete"
        aria-label={`Delete ${session.title}`}
      >
        <TrashIcon className="h-4 w-4" />
      </button>
    </li>
  );
}
