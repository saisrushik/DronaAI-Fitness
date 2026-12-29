import Tooltip from "../Tooltip";
import { RegenerateIcon } from "./icons";

/** Under the chat's latest answer. It has the assistant write that answer again. */
export default function RegenerateButton({ onClick }: { onClick: () => void }) {
  return (
    <Tooltip text="Write this answer again">
      <button
        type="button"
        onClick={onClick}
        aria-label="Regenerate this answer"
        className="grid h-8 w-8 place-items-center rounded-lg text-slate-500 transition hover:bg-slate-100 hover:text-slate-800"
      >
        <RegenerateIcon className="h-4 w-4" />
      </button>
    </Tooltip>
  );
}
