import { forwardRef } from "react";
import { DOCUMENT_FILE_TYPES } from "../lib/medicalDocuments";

interface Props {
  onPick: (file: File) => void;
}

/**
 * The hidden file picker for a medical document. Give it a ref and call `click()` on it
 * from a visible button.
 */
const DocumentFileInput = forwardRef<HTMLInputElement, Props>(function DocumentFileInput(
  { onPick },
  ref,
) {
  return (
    <input
      ref={ref}
      type="file"
      accept={DOCUMENT_FILE_TYPES}
      className="hidden"
      tabIndex={-1}
      aria-hidden
      onChange={(event) => {
        const file = event.target.files?.[0];
        // Cleared so that choosing the same file again still counts as a change.
        event.target.value = "";
        if (file) onPick(file);
      }}
    />
  );
});

export default DocumentFileInput;
