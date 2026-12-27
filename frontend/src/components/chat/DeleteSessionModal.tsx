import { useState } from "react";
import type { ChatSession } from "../../lib/chat";
import Modal from "../Modal";

interface Props {
  session: ChatSession;
  onClose: () => void;
  onDelete: (id: string) => Promise<void>;
}

export default function DeleteSessionModal({ session, onClose, onDelete }: Props) {
  const [error, setError] = useState("");
  const [deleting, setDeleting] = useState(false);

  const confirm = async () => {
    setError("");
    setDeleting(true);
    try {
      await onDelete(session.id);
      onClose();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not delete this chat");
      setDeleting(false);
    }
  };

  return (
    <Modal
      onClose={onClose}
      title={<h2 className="text-lg font-semibold text-slate-900">Delete this chat?</h2>}
    >
      <div className="space-y-4 text-sm text-slate-700">
        <p className="break-words">
          &ldquo;{session.title}&rdquo; and all of its messages will be deleted. This cannot be
          undone.
        </p>
        {error && <p className="text-red-600">{error}</p>}
        <div className="flex flex-col-reverse gap-2 border-t border-slate-100 pt-4 sm:flex-row sm:justify-end">
          <button type="button" className="btn-secondary" onClick={onClose}>
            Keep chat
          </button>
          <button type="button" className="btn-danger" onClick={confirm} disabled={deleting}>
            {deleting ? "Deleting…" : "Delete chat"}
          </button>
        </div>
      </div>
    </Modal>
  );
}
