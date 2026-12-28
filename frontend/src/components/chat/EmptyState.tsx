import type { Role } from "../../context/AuthContext";
import DronaAvatar from "./DronaAvatar";

const SUGGESTIONS: Record<Role, string[]> = {
  customer: [
    "Swap barbell squats for a knee-friendly alternative",
    "Is my protein target high enough?",
    "Explain today's workout",
    "I missed two workouts. What now?",
  ],
  coach: [
    "How should I progress a beginner after four weeks?",
    "Meal ideas for a vegetarian on a low budget",
    "What should I check before adding load?",
    "How do I train around a knee injury?",
  ],
};

interface Props {
  firstName: string;
  role: Role;
  onPick: (question: string) => void;
}

/** Shown in a chat that has no messages yet. */
export default function EmptyState({ firstName, role, onPick }: Props) {
  return (
    <div className="flex min-h-0 flex-1 flex-col overflow-y-auto px-4 py-6">
      {/* Auto margins centre the content but still let it scroll from the top when it is too tall. */}
      <div className="m-auto flex max-w-xl flex-col items-center gap-5 text-center">
        <DronaAvatar className="h-20 w-20 sm:h-24 sm:w-24" />
        <div>
          <h2 className="text-xl font-semibold text-slate-900">Hi {firstName}, how can I help?</h2>
          <p className="mt-1 text-sm text-slate-600">Ask a question, or start with one of these.</p>
        </div>
        <div className="flex flex-wrap justify-center gap-2">
          {SUGGESTIONS[role].map((question) => (
            <button
              key={question}
              type="button"
              className="btn-secondary text-left text-xs"
              onClick={() => onPick(question)}
            >
              {question}
            </button>
          ))}
        </div>
      </div>
    </div>
  );
}
