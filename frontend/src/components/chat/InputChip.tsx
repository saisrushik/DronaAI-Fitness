import { CloseIcon } from "./icons";

interface Props {
  label: string;
  /** What the x button does, for screen readers. */
  clearLabel: string;
  onClear: () => void;
}

/** A setting that stays on for the chat, shown above the text box with an x to remove it. */
export default function InputChip({ label, clearLabel, onClear }: Props) {
  return (
    <span className="inline-flex min-w-0 items-center gap-1 rounded-full bg-indigo-50 py-1 pl-3 pr-1 text-xs font-medium text-indigo-700">
      <span className="truncate">{label}</span>
      <button
        type="button"
        onClick={onClear}
        aria-label={clearLabel}
        className="grid h-5 w-5 shrink-0 place-items-center rounded-full hover:bg-indigo-100"
      >
        <CloseIcon className="h-3 w-3" />
      </button>
    </span>
  );
}
