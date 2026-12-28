import { useEffect, useRef, useState } from "react";
import { useDocumentUpload } from "../hooks/useDocumentUpload";
import { medicalApi, type MedicalDocument } from "../lib/medicalDocuments";
import DocumentFileInput from "./DocumentFileInput";
import { PaperclipIcon } from "./icons";
import MedicalDocumentCard from "./MedicalDocumentCard";
import Modal from "./Modal";

interface DeleteProps {
  document: MedicalDocument;
  onClose: () => void;
  onDeleted: (id: string) => void;
}

function DeleteDocumentModal({ document, onClose, onDeleted }: DeleteProps) {
  const [error, setError] = useState("");
  const [deleting, setDeleting] = useState(false);

  const confirm = async () => {
    setError("");
    setDeleting(true);
    try {
      await medicalApi.remove(document.id);
      onDeleted(document.id);
      onClose();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not delete this document");
      setDeleting(false);
    }
  };

  return (
    <Modal
      onClose={onClose}
      title={<h2 className="text-lg font-semibold text-slate-900">Delete this document?</h2>}
    >
      <div className="space-y-4 text-sm text-slate-700">
        <p className="break-words font-medium text-slate-900">{document.file_name}</p>
        <p>
          Delete this document from your medical history? Your coach will no longer see it and it
          will not be used for new plans. Answers already given in chats stay in those chats.
        </p>
        {error && <p className="text-red-600">{error}</p>}
        <div className="flex flex-col-reverse gap-2 border-t border-slate-100 pt-4 sm:flex-row sm:justify-end">
          <button type="button" className="btn-secondary" onClick={onClose}>
            Keep document
          </button>
          <button type="button" className="btn-danger" onClick={confirm} disabled={deleting}>
            {deleting ? "Deleting…" : "Delete document"}
          </button>
        </div>
      </div>
    </Modal>
  );
}

/**
 * A customer's medical history, inside their health details: upload a report, read what the
 * app worked out from it, and delete it. It saves on its own, apart from the form around it.
 */
export default function MedicalDocuments() {
  const [documents, setDocuments] = useState<MedicalDocument[]>([]);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState("");
  const [deleting, setDeleting] = useState<MedicalDocument | null>(null);
  const { uploading, error, upload } = useDocumentUpload("profile");
  const picker = useRef<HTMLInputElement>(null);

  useEffect(() => {
    medicalApi
      .list()
      .then(setDocuments)
      .catch((err) =>
        setLoadError(err instanceof Error ? err.message : "Could not load your medical documents"),
      )
      .finally(() => setLoading(false));
  }, []);

  const add = async (file: File) => {
    const document = await upload(file);
    // The history is newest first.
    if (document) setDocuments((current) => [document, ...current]);
  };

  return (
    <div>
      <h3 className="label">Medical documents</h3>
      <p className="text-sm text-slate-600">
        Upload medical reports, scan results or prescriptions so your coach and the assistant can
        take them into account.
      </p>
      <p className="mt-2 rounded-lg bg-slate-50 px-3 py-2 text-xs text-slate-600">
        Your file is sent to Sarvam AI to be read. Only the analysis is kept; the file itself is not
        stored. Your coach can see the analysis, and it is used when your plans are drafted.
      </p>

      <div className="mt-3 flex flex-wrap items-center gap-x-3 gap-y-1">
        <DocumentFileInput ref={picker} onPick={(file) => void add(file)} />
        {/* type="button": this sits inside the profile form and must not submit it. It stays
            focusable while busy, so the keyboard does not lose its place. */}
        <button
          type="button"
          className="btn-soft btn-sm aria-disabled:cursor-not-allowed aria-disabled:opacity-50"
          onClick={() => !uploading && picker.current?.click()}
          aria-disabled={uploading !== null}
          aria-busy={uploading !== null}
        >
          <PaperclipIcon className="h-4 w-4" />
          {uploading ? "Reading…" : "Upload a document"}
        </button>
        <span className="text-xs text-slate-500">PDF, PNG or JPG, up to 10 MB.</span>
      </div>
      <div aria-live="polite">
        {uploading && (
          <p className="mt-2 text-sm text-slate-600">
            Reading your document. This can take up to a minute.
          </p>
        )}
      </div>
      {error && (
        <p role="alert" className="mt-2 text-sm text-red-600">
          {error}
        </p>
      )}

      <div className="mt-4 space-y-3">
        {loadError && <p className="text-sm text-red-600">{loadError}</p>}
        {!loading && !loadError && documents.length === 0 && (
          <p className="rounded-lg bg-slate-50 px-3 py-2 text-sm text-slate-500">
            No medical documents yet.
          </p>
        )}
        {documents.map((document) => (
          <MedicalDocumentCard
            key={document.id}
            document={document}
            action={
              <button
                type="button"
                className="btn btn-sm border border-red-200 bg-white text-red-600 hover:bg-red-50"
                aria-label={`Delete ${document.file_name}`}
                onClick={() => setDeleting(document)}
              >
                Delete
              </button>
            }
            footer="Made by software from your file. It can misread a document and is not a diagnosis."
          />
        ))}
      </div>

      {deleting && (
        <DeleteDocumentModal
          document={deleting}
          onClose={() => setDeleting(null)}
          onDeleted={(id) => setDocuments((current) => current.filter((d) => d.id !== id))}
        />
      )}
    </div>
  );
}
