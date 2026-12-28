import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import EditableDietPlan from "./EditableDietPlan";
import PlanCard, { type Plan } from "./PlanCard";
import PreviousPlans from "./PreviousPlans";
import { MEDICAL_DISCLAIMER } from "../config/brand";
import { useAuth } from "../context/AuthContext";
import { api } from "../lib/api";
import type { CustomerRequest } from "../lib/requests";

interface Props {
  planType: "workout" | "diet";
  title: string;
  subtitle: string;
}

function ApprovalCard({ plan, onApprove }: { plan: Plan; onApprove: (id: string) => void }) {
  const [busy, setBusy] = useState(false);

  const approve = async () => {
    setBusy(true);
    await onApprove(plan.id);
    setBusy(false);
  };

  return (
    <article className="card border-amber-200 bg-amber-50">
      <h2 className="text-lg font-semibold text-amber-900">Your coach created a new plan</h2>
      <p className="mt-1 text-sm text-amber-900">
        <span className="font-medium">{plan.title}</span> ·{" "}
        {new Date(plan.created_at).toLocaleDateString()}
      </p>

      <p className="mt-4 text-xs leading-relaxed text-amber-800">{MEDICAL_DISCLAIMER}</p>

      <button onClick={approve} className="btn-primary mt-4 w-full sm:w-auto" disabled={busy}>
        {busy ? "Approving…" : "I understand — show me the plan"}
      </button>
    </article>
  );
}

/** Shared view for the customer's Workout Plan and Diet Plan pages. */
export default function MyPlanView({ planType, title, subtitle }: Props) {
  const { user } = useAuth();
  const [plans, setPlans] = useState<Plan[]>([]);
  const [requests, setRequests] = useState<CustomerRequest[]>([]);
  const [loading, setLoading] = useState(true);

  const load = () =>
    Promise.all([
      api.get<Plan[]>("/plans/mine"),
      planType === "diet" ? api.get<CustomerRequest[]>("/requests") : Promise.resolve([]),
    ])
      .then(([allPlans, myRequests]) => {
        setPlans(allPlans.filter((p) => p.plan_type === planType));
        setRequests(myRequests);
      })
      .finally(() => setLoading(false));

  useEffect(() => {
    void load();
  }, [planType]);

  const approve = async (id: string) => {
    await api.post(`/plans/${id}/approve`);
    await load();
  };

  if (loading) return <p className="py-20 text-center text-slate-500">Loading…</p>;

  const pending = plans.filter((p) => !p.approved_at);
  const approved = plans.filter((p) => p.approved_at);

  const renderPlan = (plan: Plan) =>
    planType === "diet" ? (
      <EditableDietPlan
        key={plan.id}
        plan={plan}
        requests={requests.filter((r) => r.request_type === "meal" && r.plan_id === plan.id)}
        hasCoach={!!user?.customer?.coach_id}
        onChanged={load}
      />
    ) : (
      <PlanCard key={plan.id} plan={plan}>
        {/* Workouts are tracked against the newest accepted plan, so only that one says where. */}
        {plan.id === approved[0].id && (
          <div className="mt-4 flex flex-wrap items-center gap-2 rounded-lg bg-slate-50 px-3 py-2">
            <p className="text-sm text-slate-600">
              Track your workouts each day in Progress tracking, under Daily check-in.
            </p>
            <Link to="/progress" className="btn-soft btn-sm">
              Open Progress tracking
            </Link>
          </div>
        )}
      </PlanCard>
    );

  return (
    <div className="space-y-6">
      <header>
        <h1 className="text-2xl font-bold sm:text-3xl">{title}</h1>
        <p className="mt-1 text-slate-600">{subtitle}</p>
      </header>

      {pending.map((plan) => (
        <ApprovalCard key={plan.id} plan={plan} onApprove={approve} />
      ))}

      {approved.length === 0 && pending.length === 0 ? (
        <p className="card text-slate-500">
          No {planType} plan yet. Only your coach can generate plans for you.
        </p>
      ) : (
        <>
          {/* Plans come newest first: the first accepted one is the current plan. */}
          {approved.slice(0, 1).map(renderPlan)}
          <PreviousPlans planType={planType} count={approved.length - 1}>
            {approved.slice(1).map(renderPlan)}
          </PreviousPlans>
        </>
      )}
    </div>
  );
}
