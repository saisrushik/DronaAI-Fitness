import type { DietItem } from "../components/WeeklyDietPlan";

/** "safety" is raised by the app itself, never by the customer. */
export type RequestType = "meal" | "diet" | "workout" | "injury" | "query" | "safety";
export type RequestStatus = "pending" | "approved" | "rejected" | "resolved";

/** The voice assistant's phone call to the coach about a request. */
export interface RequestCall {
  status: "not_placed" | "placed" | "connected" | "no_answer" | "busy" | "failed";
  /** How a call that connected ended. Empty for any other call. */
  outcome: "" | "answered" | "no_reply" | "not_the_coach";
  /** Why the call was not placed or failed, or something more about it. A full sentence. */
  note: string;
  at: string;
  /** How many times the coach was phoned about the request: 2 after a second try. */
  attempts: number;
}

export interface RequestedMeal {
  day: string;
  session: string;
  items: string[];
  /** Present on pending requests: the change compared with the current plan. */
  kept?: string[];
  added?: string[];
  removed?: string[];
}

export interface CustomerRequest {
  id: string;
  customer_id: string;
  customer_name: string;
  plan_id: string | null;
  plan_title: string | null;
  request_type: RequestType;
  status: RequestStatus;
  description: string;
  requested_meals: RequestedMeal[] | null;
  approved_meals: { day: string; session: string; items: DietItem[] }[] | null;
  coach_note: string;
  /** What the chat assistant told the customer, when the request came from a chat. */
  ai_answer: string | null;
  /** The coach gave their answer to the voice assistant on a phone call. */
  answered_by_phone: boolean;
  /** Only the coach is told about the call. Always null for a customer. */
  call: RequestCall | null;
  created_at: string;
  resolved_at: string | null;
}

export const REQUEST_TYPE_LABELS: Record<RequestType, string> = {
  meal: "Meal",
  diet: "Diet",
  workout: "Workout",
  injury: "Injury",
  query: "Query",
  safety: "Safety concern",
};

/** True for a request the app raised by itself, from something the customer wrote in a chat. */
export const isRaisedByApp = (type: RequestType) => type === "safety";

/** A change to a plan asked for in words. The coach can answer it or decline it. */
export const isChangeRequest = (type: RequestType) => type === "workout" || type === "diet";

const STATUS_LABELS: Record<RequestStatus, string> = {
  pending: "Pending",
  approved: "Approved",
  rejected: "Declined",
  resolved: "Coach answered",
};

const STATUS_STYLES: Record<RequestStatus, string> = {
  pending: "bg-amber-100 text-amber-800",
  approved: "bg-emerald-100 text-emerald-800",
  rejected: "bg-slate-200 text-slate-700",
  resolved: "bg-indigo-100 text-indigo-800",
};

export const hasAiAnswer = (request: Pick<CustomerRequest, "ai_answer">) =>
  !!request.ai_answer?.trim();

/**
 * The status label and colours to show for a request. A pending request that the chat assistant
 * has answered gets its own label, but it is still pending: the coach can respond to it as usual.
 */
export function statusBadge(request: Pick<CustomerRequest, "status" | "ai_answer">) {
  if (request.status === "pending" && hasAiAnswer(request)) {
    return { label: "AI answered", style: "bg-violet-100 text-violet-800" };
  }
  return { label: STATUS_LABELS[request.status], style: STATUS_STYLES[request.status] };
}

export const TYPE_STYLES: Record<RequestType, string> = {
  meal: "bg-emerald-50 text-emerald-700",
  diet: "bg-lime-50 text-lime-700",
  workout: "bg-indigo-50 text-indigo-700",
  injury: "bg-rose-50 text-rose-700",
  query: "bg-sky-50 text-sky-700",
  // As serious as an injury report.
  safety: "bg-rose-50 text-rose-700",
};

export const requestLink = (id: string) => `/requests?highlight=${id}`;

export const formatDate = (iso: string) =>
  new Date(iso).toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" });

export const formatTime = (iso: string) =>
  new Date(iso).toLocaleTimeString(undefined, { hour: "numeric", minute: "2-digit" });

export const formatDateTime = (iso: string) => `${formatDate(iso)}, ${formatTime(iso)}`;
