import { CloseIcon } from "./icons";

interface Props {
  label: string;
  /** With both of these, the chip gets an x. `clearLabel` says what the x does. */
  clearLabel?: string;
  onClear?: () => void;
}

/** Something that goes with the next message, shown above the text box. */
export default function InputChip({ label, clearLabel, onClear }: Props) {
  return (
    <span
      className={`inline-flex min-w-0 max-w-full items-center gap-1 rounded-full bg-indigo-50 py-1 pl-3 text-xs font-medium text-indigo-700 ${
        onClear ? "pr-1" : "pr-3"
      }`}
    >
      <span className="truncate">{label}</span>
      {onClear && (
        <button
          type="button"
          onClick={onClear}
          aria-label={clearLabel}
          className="grid h-5 w-5 shrink-0 place-items-center rounded-full hover:bg-indigo-100"
        >
          <CloseIcon className="h-3 w-3" />
        </button>
      )}
    </span>
  );
}
