import { useState } from "react";
import {
  fileProblem,
  medicalApi,
  type DocumentSource,
  type MedicalDocument,
} from "../lib/medicalDocuments";

function errorText(error: unknown): string {
  // fetch() fails with a TypeError when the server cannot be reached.
  if (error instanceof TypeError) {
    return "Could not reach the server. Check your connection and try again.";
  }
  return error instanceof Error ? error.message : "Could not upload the file. Please try again.";
}

/** Uploads one medical document at a time, from the profile or from a chat. */
export function useDocumentUpload(source: DocumentSource) {
  // Name of the file being uploaded, or null.
  const [uploading, setUploading] = useState<string | null>(null);
  const [error, setError] = useState("");

  /** Checks and uploads the file. Resolves to the stored document, or null if it failed. */
  const upload = async (file: File): Promise<MedicalDocument | null> => {
    if (uploading) return null;
    const problem = fileProblem(file);
    setError(problem);
    if (problem) return null;

    setUploading(file.name);
    try {
      return await medicalApi.upload(file, source);
    } catch (err) {
      setError(errorText(err));
      return null;
    } finally {
      setUploading(null);
    }
  };

  return { uploading, error, upload, clearError: () => setError("") };
}
