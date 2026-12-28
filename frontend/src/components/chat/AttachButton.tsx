import { useRef } from "react";
import DocumentFileInput from "../DocumentFileInput";
import { PaperclipIcon } from "../icons";
import Tooltip from "../Tooltip";
import { INPUT_BUTTON, INPUT_BUTTON_OFF } from "./inputStyles";

interface Props {
  /** Called with the file the customer chose. null for someone who cannot attach files. */
  onPick: ((file: File) => void) | null;
  /** A file is being read, so another cannot be chosen yet. */
  busy: boolean;
}

/** The paperclip beside the text box. Customers attach a medical document with it. */
export default function AttachButton({ onPick, busy }: Props) {
  const picker = useRef<HTMLInputElement>(null);

  // `aria-disabled`, not `disabled`: the button stays reachable, so its tooltip can explain.
  if (!onPick) {
    return (
      <Tooltip text="Only customers can attach medical documents." placement="row-end">
        <button
          type="button"
          aria-disabled="true"
          aria-label="Attach a file"
          className={INPUT_BUTTON_OFF}
        >
          <PaperclipIcon />
        </button>
      </Tooltip>
    );
  }

  return (
    <>
      <DocumentFileInput ref={picker} onPick={onPick} />
      <Tooltip
        text="Attach a medical report, scan report or prescription (PDF, PNG or JPG, up to 10 MB). It is read with Sarvam Document AI and added to your medical history."
        placement="row-end"
      >
        <button
          type="button"
          aria-disabled={busy}
          aria-label="Attach a medical document"
          onClick={() => !busy && picker.current?.click()}
          className={INPUT_BUTTON}
        >
          <PaperclipIcon />
        </button>
      </Tooltip>
    </>
  );
}
