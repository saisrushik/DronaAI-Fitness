import { useState, type FormEvent } from "react";
import { api } from "../lib/api";
import { PASSWORD_HINT } from "../lib/password";
import Modal from "./Modal";

interface Props {
  onClose: () => void;
  onChanged: (message: string) => void;
}

const FIELDS = [
  { key: "current", label: "Current password", autoComplete: "current-password" },
  { key: "next", label: "New password", autoComplete: "new-password" },
  { key: "confirm", label: "Confirm new password", autoComplete: "new-password" },
] as const;

export default function ChangePasswordModal({ onClose, onChanged }: Props) {
  const [form, setForm] = useState({ current: "", next: "", confirm: "" });
  const [error, setError] = useState("");
  const [saving, setSaving] = useState(false);

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    if (form.next !== form.confirm) {
      setError("The new passwords don't match.");
      return;
    }
    setError("");
    setSaving(true);
    try {
      const { message } = await api.put<{ message: string }>("/auth/me/password", {
        current_password: form.current,
        new_password: form.next,
      });
      onChanged(message);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not change your password");
      setSaving(false);
    }
  };

  return (
    <Modal
      onClose={onClose}
      title={<h2 className="text-lg font-semibold text-slate-900">Change password</h2>}
    >
      <form onSubmit={submit} className="space-y-4">
        {FIELDS.map(({ key, label, autoComplete }) => (
          <div key={key}>
            <label className="label" htmlFor={`password-${key}`}>
              {label}
            </label>
            <input
              id={`password-${key}`}
              type="password"
              required
              maxLength={128}
              autoComplete={autoComplete}
              value={form[key]}
              onChange={(e) => setForm({ ...form, [key]: e.target.value })}
              className="input"
            />
          </div>
        ))}
        <p className="text-xs text-slate-500">
          {PASSWORD_HINT} Your other devices will be signed out.
        </p>

        {error && (
          <p role="alert" className="text-sm text-red-600">
            {error}
          </p>
        )}

        <div className="flex flex-col-reverse gap-2 border-t border-slate-100 pt-4 sm:flex-row sm:justify-end">
          <button type="button" className="btn-secondary" onClick={onClose}>
            Cancel
          </button>
          <button type="submit" className="btn-primary" disabled={saving}>
            {saving ? "Saving…" : "Change password"}
          </button>
        </div>
      </form>
    </Modal>
  );
}
