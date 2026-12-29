interface Props {
  phone: string;
  callMe: boolean;
  /** True when the saved profile already has calls on. */
  callsOn: boolean;
  /** What the server said is wrong with the number, if anything. */
  error: string;
  onPhoneChange: (phone: string) => void;
  onCallMeChange: (callMe: boolean) => void;
}

/** The part of the coach's profile form about being phoned by the voice assistant. */
export default function CoachCallSettings({
  phone,
  callMe,
  callsOn,
  error,
  onPhoneChange,
  onCallMeChange,
}: Props) {
  const hasNumber = phone.trim() !== "";

  return (
    <section className="space-y-3 border-t border-slate-100 pt-5">
      <h2 className="font-semibold text-slate-900">Phone calls about your customers</h2>

      <div>
        <label className="label" htmlFor="phone">
          Phone number <span className="font-normal text-slate-500">(optional)</span>
        </label>
        <input
          id="phone"
          type="tel"
          autoComplete="tel"
          maxLength={24}
          value={phone}
          onChange={(e) => onPhoneChange(e.target.value)}
          aria-invalid={error !== ""}
          aria-describedby={error ? "phone-error phone-help" : "phone-help"}
          className="input sm:max-w-xs"
          placeholder="+91 98765 43210"
        />
        {error && (
          <p id="phone-error" role="alert" className="mt-1 text-sm text-red-600">
            {error}
          </p>
        )}
        <p id="phone-help" className="mt-1 text-xs text-slate-500">
          Your customers never see this number. Indian mobile numbers can be typed without +91.
          For other countries, start with the country code.
        </p>
      </div>

      <label
        className={`flex items-start gap-2 text-sm ${hasNumber ? "text-slate-700" : "text-slate-400"}`}
      >
        <input
          type="checkbox"
          checked={callMe}
          disabled={!hasNumber}
          onChange={(e) => onCallMeChange(e.target.checked)}
          aria-describedby="calls-explained"
          className="mt-0.5 h-4 w-4 rounded border-slate-300"
        />
        Call me when a customer needs attention
      </label>

      <p id="calls-explained" className="text-xs leading-relaxed text-slate-500">
        A voice assistant will phone you when one of your customers reports an injury, asks about
        something unsafe such as steroids or crash diets, or sends a message that may be an
        emergency. It tells you what happened and asks for your reply. Your reply is read back to
        you, and is sent to the customer only after you say yes. Calls are made between 5 am and 10
        pm India time. This app does not keep a recording of the call. The calling service, Sarvam,
        keeps a recording and a transcript. You can turn this off at any time.
      </p>

      {callsOn && <p className="text-xs text-slate-500">Calls are on.</p>}
    </section>
  );
}
