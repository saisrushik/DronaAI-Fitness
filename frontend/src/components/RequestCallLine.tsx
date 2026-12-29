import { callStatusLine } from "../lib/callStatus";
import type { RequestCall } from "../lib/requests";
import { PhoneIcon } from "./icons";

/** Tells the coach what came of the voice assistant's phone call about a request. */
export default function RequestCallLine({ call }: { call: RequestCall }) {
  const line = callStatusLine(call);
  if (!line) return null;

  return (
    <p className="flex items-start gap-2 text-xs text-slate-500">
      <PhoneIcon className="mt-0.5 h-3.5 w-3.5 shrink-0" />
      <span className="min-w-0 break-words">{line}</span>
    </p>
  );
}
