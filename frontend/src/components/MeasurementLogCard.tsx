import { useState, type FormEvent } from "react";
import { useAuth, type User } from "../context/AuthContext";
import { api } from "../lib/api";
import { METRICS, type MetricKey } from "../lib/measurements";
import { formatNumber, toDisplay, unitLabel, useUnitSystem } from "../lib/units";
import { HeightInput, MeasureInput } from "./UnitInputs";

const emptyValues = (): Record<MetricKey, string> => ({
  weight_kg: "",
  height_cm: "",
  waist_cm: "",
  neck_cm: "",
  hip_cm: "",
});

/** "YYYY-MM-DDTHH:mm" in local time, as datetime-local inputs expect. */
function localNow(): string {
  const now = new Date();
  return new Date(now.getTime() - now.getTimezoneOffset() * 60_000).toISOString().slice(0, 16);
}

interface Props {
  /** Called after measurements are stored, so the page can show them. */
  onLogged: () => void;
}

export default function MeasurementLogCard({ onLogged }: Props) {
  const { user, setUser } = useAuth();
  const system = useUnitSystem();
  const [values, setValues] = useState(emptyValues);
  const [when, setWhen] = useState(localNow);
  const [error, setError] = useState("");
  const [saved, setSaved] = useState(false);
  const [saving, setSaving] = useState(false);

  const filled = METRICS.filter((metric) => values[metric.key].trim() !== "");

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    setError("");
    setSaved(false);
    setSaving(true);
    try {
      const body: Record<string, number | string> = { recorded_at: new Date(when).toISOString() };
      for (const metric of filled) body[metric.key] = Number(values[metric.key]);
      await api.post("/measurements", body);
      onLogged();
      // Logging can change the profile's current values, which drive the health metrics.
      setUser(await api.get<User>("/auth/me"));
      setValues(emptyValues());
      setWhen(localNow());
      setSaved(true);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not log your measurements");
    } finally {
      setSaving(false);
    }
  };

  return (
    <section className="card">
      <h2 className="text-xl font-semibold">Log body measurements</h2>
      <p className="mt-1 text-sm text-slate-600">
        Record any measurements you&apos;ve taken. Leave the rest blank.
      </p>

      <form onSubmit={submit} className="mt-4 space-y-4">
        <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-6">
          {METRICS.map((metric) => {
            const current = user?.customer?.[metric.key];
            const id = `log-${metric.key}`;
            const set = (v: string) => setValues((prev) => ({ ...prev, [metric.key]: v }));
            const isHeight = metric.key === "height_cm";
            return (
              <div key={metric.key} className={isHeight && system === "imperial" ? "col-span-2 sm:col-span-1" : ""}>
                <label className="label flex items-center gap-1.5" htmlFor={id}>
                  <span className="h-2 w-2 rounded-full" style={{ background: metric.color }} />
                  {metric.label} ({isHeight && system === "imperial" ? "ft, in" : unitLabel(metric.quantity, system)})
                </label>
                {isHeight ? (
                  <HeightInput id={id} system={system} value={values[metric.key]} onChange={set} />
                ) : (
                  <MeasureInput
                    id={id}
                    quantity={metric.quantity}
                    system={system}
                    value={values[metric.key]}
                    onChange={set}
                    min={metric.min}
                    max={metric.max}
                    placeholder={current ? `Now ${formatNumber(toDisplay(current, metric.quantity, system))}` : ""}
                  />
                )}
              </div>
            );
          })}
          <div className="col-span-2 sm:col-span-1">
            <label className="label" htmlFor="log-when">
              Measured on
            </label>
            <input
              id="log-when"
              type="datetime-local"
              required
              max={localNow()}
              value={when}
              onChange={(e) => setWhen(e.target.value)}
              className="input"
            />
          </div>
        </div>

        {error && <p className="text-sm text-red-600">{error}</p>}

        <div className="flex flex-wrap items-center gap-3">
          <button type="submit" className="btn-primary" disabled={saving || filled.length === 0}>
            {saving ? "Saving…" : "Log measurements"}
          </button>
          {saved && <span className="text-sm text-emerald-600">Measurements logged.</span>}
        </div>
      </form>
    </section>
  );
}
