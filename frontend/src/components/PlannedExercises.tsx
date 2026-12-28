interface Props {
  exercises: { name: string }[];
  /** Names of the exercises ticked as done. */
  done: ReadonlySet<string>;
  isSaving: (name: string) => boolean;
  /** Ticking is switched off, for example while the check-in itself is being saved. */
  disabled: boolean;
  /** Why the last tick was not saved, or "". */
  error: string;
  onToggle: (name: string, done: boolean) => void;
}

function CheckMark() {
  return (
    <svg
      viewBox="0 0 24 24"
      className="h-3.5 w-3.5"
      fill="none"
      stroke="currentColor"
      strokeWidth={3}
      aria-hidden
    >
      <path strokeLinecap="round" strokeLinejoin="round" d="M5 12.5l4.5 4.5L19 7.5" />
    </svg>
  );
}

/** The exercises planned for one day, each with a box to tick when it is done. */
export default function PlannedExercises({
  exercises,
  done,
  isSaving,
  disabled,
  error,
  onToggle,
}: Props) {
  return (
    <div className="rounded-lg bg-slate-50 p-3">
      <p className="text-sm font-medium text-slate-700">
        From your plan · {done.size}/{exercises.length} done
      </p>
      <ul className="mt-2 grid gap-1.5 sm:grid-cols-2">
        {exercises.map(({ name }) => {
          const checked = done.has(name);
          const saving = isSaving(name);
          return (
            <li key={name}>
              <button
                type="button"
                role="checkbox"
                aria-checked={checked}
                aria-busy={saving}
                disabled={disabled}
                onClick={() => onToggle(name, !checked)}
                className="group flex w-full items-center gap-2.5 rounded-md py-1 text-left text-sm disabled:cursor-not-allowed disabled:opacity-60"
              >
                <span
                  className={`grid h-5 w-5 shrink-0 place-items-center rounded-md border-2 transition ${
                    checked
                      ? "border-emerald-600 bg-emerald-600 text-white"
                      : "border-slate-300 bg-white group-hover:border-emerald-500"
                  } ${saving ? "animate-pulse" : ""}`}
                >
                  {checked && <CheckMark />}
                </span>
                <span
                  className={`min-w-0 ${checked ? "text-slate-500 line-through" : "text-slate-700"}`}
                >
                  {name}
                </span>
                {saving && <span className="shrink-0 text-xs text-slate-400">Saving…</span>}
              </button>
            </li>
          );
        })}
      </ul>
      {error && (
        <p role="alert" className="mt-2 text-sm text-red-600">
          {error}
        </p>
      )}
    </div>
  );
}
