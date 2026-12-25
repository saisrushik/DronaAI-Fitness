import type { SafetyEvent } from "../context/AuthContext";

// Already spelled out in the plan's notes, so repeating them here would only add noise.
const IN_NOTES = new Set(["injury_exclusion"]);

/** Safety rules that changed a plan or target, or that need someone's attention (BRD 7.7). */
export default function SafetyNotice({ events }: { events?: SafetyEvent[] }) {
  const shown = (events ?? []).filter((event) => !IN_NOTES.has(event.rule));
  if (shown.length === 0) return null;

  return (
    <div className="rounded-xl border border-amber-200 bg-amber-50 px-4 py-3 text-sm text-amber-900">
      <p className="font-semibold">Safety checks</p>
      <ul className="mt-1 list-disc space-y-1 pl-5">
        {shown.map((event) => (
          <li key={event.rule}>{event.detail}</li>
        ))}
      </ul>
    </div>
  );
}
