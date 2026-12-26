import { useState, type ReactNode } from "react";
import type { Plan } from "./PlanCard";

const receivedAt = (plan: Plan) => new Date(plan.sent_at ?? plan.created_at).getTime();

/**
 * Splits one plan type's plans into what is shown straight away and what sits behind
 * "Show previous plans". Shown: the plan the customer received most recently, and every
 * draft the coach still has to send or discard.
 */
export function splitPlans(plans: Plan[]): { current: Plan[]; previous: Plan[] } {
  const drafts = plans.filter((plan) => plan.status === "draft");
  const [latest, ...older] = plans
    .filter((plan) => plan.status !== "draft")
    .sort((a, b) => receivedAt(b) - receivedAt(a));
  return { current: latest ? [...drafts, latest] : drafts, previous: older };
}

interface Props {
  planType: Plan["plan_type"];
  count: number;
  /** The older plans; rendered only while the list is open. */
  children: ReactNode;
}

/** Older plans, hidden until asked for, so the current plan is what people see first. */
export default function PreviousPlans({ planType, count, children }: Props) {
  const [open, setOpen] = useState(false);
  if (count === 0) return null;

  return (
    <div className="space-y-4">
      <button
        type="button"
        className="btn-secondary w-full justify-between sm:w-auto"
        aria-expanded={open}
        onClick={() => setOpen((shown) => !shown)}
      >
        {open ? "Hide" : "Show"} previous {planType} plan{count === 1 ? "" : "s"} ({count})
        <svg
          viewBox="0 0 24 24"
          className={`h-4 w-4 transition-transform ${open ? "rotate-180" : ""}`}
          fill="none"
          stroke="currentColor"
          strokeWidth={2}
          aria-hidden
        >
          <path strokeLinecap="round" strokeLinejoin="round" d="M6 9l6 6 6-6" />
        </svg>
      </button>
      {open && children}
    </div>
  );
}
