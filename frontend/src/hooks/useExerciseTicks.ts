import { useRef, useState } from "react";
import { api } from "../lib/api";
import type { ProgressLog } from "../lib/progress";

const keyOf = (day: string, name: string) => `${day}|${name}`;

/**
 * Ticks the planned exercises of a day on or off. A tick is saved at once, on its own:
 * the rest of the day's check-in is not sent and is not changed.
 * `onSaved` gets the day's log as the server stored it.
 */
export function useExerciseTicks(onSaved: (log: ProgressLog) => void) {
  const [saving, setSaving] = useState<ReadonlySet<string>>(new Set());
  const [failure, setFailure] = useState<{ day: string; text: string } | null>(null);
  // Ticks are sent one at a time, in the order they were made. The server rewrites the whole
  // list of ticked exercises each time, so two ticks sent together could lose one of them.
  const queue = useRef<Promise<void>>(Promise.resolve());

  const send = async (day: string, name: string, done: boolean) => {
    try {
      onSaved(await api.post<ProgressLog>(`/progress/${day}/exercises`, { name, done }));
    } catch (err) {
      const text = err instanceof Error ? err.message : "Could not save this exercise";
      setFailure({ day, text });
    } finally {
      setSaving((current) => new Set([...current].filter((key) => key !== keyOf(day, name))));
    }
  };

  const toggle = (day: string, name: string, done: boolean) => {
    if (saving.has(keyOf(day, name))) return;
    setFailure(null);
    setSaving((current) => new Set(current).add(keyOf(day, name)));
    queue.current = queue.current.then(() => send(day, name, done));
  };

  return {
    toggle,
    isSaving: (day: string, name: string) => saving.has(keyOf(day, name)),
    /** Why the last tick for this day was not saved, or "". */
    errorFor: (day: string) => (failure?.day === day ? failure.text : ""),
    /** Resolves once every tick made so far has been answered. */
    settled: () => queue.current,
  };
}
