import { PaperclipIcon } from "./icons";
import Tooltip from "./Tooltip";

/**
 * Where a customer will add medical files to their health details. Uploading is not built
 * yet, so the button does nothing and its tooltip says what is coming.
 */
export default function MedicalDocuments() {
  return (
    <div>
      <h3 className="label">Medical documents</h3>
      <p className="text-sm text-slate-600">
        Upload medical reports, scan results or prescriptions so your coach and the assistant can
        take them into account.
      </p>
      <div className="mt-3">
        <Tooltip text="Document upload will be added in the next phase, with Sarvam Document AI. Allowed file types will be PDF, JPG and PNG.">
          <button
            type="button"
            aria-disabled="true"
            className="btn btn-sm cursor-not-allowed border border-slate-200 bg-slate-50 text-slate-400"
          >
            <PaperclipIcon className="h-4 w-4" />
            Upload a document
          </button>
        </Tooltip>
      </div>
    </div>
  );
}
