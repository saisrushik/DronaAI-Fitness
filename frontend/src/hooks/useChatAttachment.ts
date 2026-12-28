import { useState } from "react";
import type { Attachment } from "../lib/chat";
import { useDocumentUpload } from "./useDocumentUpload";

/**
 * The medical document a customer attaches to their next chat message. The file is uploaded
 * as soon as it is chosen; the message then only names the stored document.
 */
export function useChatAttachment() {
  const { uploading, error, upload, clearError } = useDocumentUpload("chat");
  const [attached, setAttached] = useState<Attachment | null>(null);

  const attach = async (file: File) => {
    const document = await upload(file);
    if (document) setAttached({ id: document.id, name: document.file_name });
  };

  /** Takes the document off the message. It stays in the medical history. */
  const detach = () => {
    setAttached(null);
    clearError();
  };

  /** Puts a document back after its message could not be sent, unless another was attached. */
  const restore = (document: Attachment) => setAttached((current) => current ?? document);

  return { uploading, attached, error, attach, detach, restore };
}
