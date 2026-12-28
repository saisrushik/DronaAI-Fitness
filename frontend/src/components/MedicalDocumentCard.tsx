import { useId, useState, type ReactNode } from "react";
import type { Finding, FindingFlag, MedicalDocument } from "../lib/medicalDocuments";
import { labelFor } from "../lib/profileOptions";
import { formatDate } from "../lib/requests";
import { ChevronDownIcon } from "./icons";

// Only values outside the normal range get a colour. "not_stated" shows nothing.
const FLAGS: Record<FindingFlag, { label: string; style: string } | null> = {
  high: { label: "High", style: "rounded-full bg-rose-100 px-2 py-0.5 font-medium text-rose-800" },
  low: { label: "Low", style: "rounded-full bg-sky-100 px-2 py-0.5 font-medium text-sky-800" },
  abnormal: {
    label: "Abnormal",
    style: "rounded-full bg-amber-100 px-2 py-0.5 font-medium text-amber-800",
  },
  normal: { label: "Normal", style: "text-slate-500" },
  not_stated: null,
};

const SECTION_TITLE = "text-xs font-semibold uppercase tracking-wide text-slate-500";

const capitalised = (text: string) => text.charAt(0).toUpperCase() + text.slice(1);

/** A code such as "lower_back" as words. */
const spaced = (code: string) => code.replace(/_/g, " ");

/** A condition code as the profile names it, written for the middle of a sentence. */
function conditionName(code: string): string {
  const label = labelFor("condition", code);
  // No label for this code, so the code itself is shown.
  if (label === code) return spaced(code);
  // A name in capitals, such as "PCOS", stays as it is.
  return label === label.toUpperCase() ? label : label.charAt(0).toLowerCase() + label.slice(1);
}

/** How the document changes new workout plans. Shows nothing when it changes nothing. */
function PlanEffects({ areas, conditions }: { areas: string[]; conditions: string[] }) {
  if (areas.length === 0 && conditions.length === 0) return null;
  return (
    <div className="mt-3 space-y-2 rounded-lg bg-indigo-50 px-3 py-2 text-indigo-900">
      {areas.length > 0 && (
        <div>
          <p>
            <span className="font-medium">Protected in new workout plans:</span>{" "}
            {areas.map(spaced).join(", ")}
          </p>
          <p className="text-xs text-indigo-700">
            Exercises that load these areas are left out of new workout plans.
          </p>
        </div>
      )}
      {conditions.length > 0 && (
        <p>
          <span className="font-medium">New workout plans are drafted in safe mode for:</span>{" "}
          {conditions.map(conditionName).join(", ")}
        </p>
      )}
    </div>
  );
}

function FindingRow({ finding }: { finding: Finding }) {
  const flag = FLAGS[finding.flag];
  return (
    <li className="py-2">
      <div className="flex items-start justify-between gap-3">
        <span className="min-w-0 break-words font-medium text-slate-800">{finding.name}</span>
        {flag && <span className={`shrink-0 text-xs ${flag.style}`}>{flag.label}</span>}
      </div>
      {(finding.value || finding.reference_range) && (
        <p className="break-words text-slate-600">
          {finding.value}
          {finding.value && finding.reference_range && " · "}
          {finding.reference_range && `Reference: ${finding.reference_range}`}
        </p>
      )}
    </li>
  );
}

/** A titled list in the details. Shows nothing when the list is empty. */
function DetailList({ title, items }: { title: string; items: string[] }) {
  if (items.length === 0) return null;
  return (
    <div>
      <p className={SECTION_TITLE}>{title}</p>
      <ul className="mt-1 list-disc space-y-1 pl-5 text-slate-700">
        {items.map((item, index) => (
          <li key={`${index}|${item}`} className="break-words">
            {item}
          </li>
        ))}
      </ul>
    </div>
  );
}

interface Props {
  document: MedicalDocument;
  /** Heading level of the card's title, to fit the page it is on. */
  titleAs?: "h3" | "h4";
  /** A control shown beside the title, such as a Delete button. */
  action?: ReactNode;
  /** A small line that ends the card. */
  footer?: ReactNode;
}

/** The analysis of one medical document: what it is, a summary, and the details on request. */
export default function MedicalDocumentCard({
  document,
  titleAs: Title = "h4",
  action,
  footer,
}: Props) {
  const [open, setOpen] = useState(false);
  const detailsId = useId();
  const { analysis } = document;
  const hasDetails =
    analysis.findings.length +
      analysis.medicines.length +
      analysis.doctor_advice.length +
      analysis.exercise_precautions.length +
      analysis.diet_precautions.length >
    0;

  return (
    <article className="rounded-xl border border-slate-200 p-4 text-sm">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="min-w-0">
          <Title className="break-words text-base font-semibold text-slate-900">
            {capitalised(analysis.document_type)}
            {analysis.report_date && ` · ${analysis.report_date}`}
          </Title>
          <p className="mt-0.5 break-words text-xs text-slate-500">
            {document.file_name} · added {formatDate(document.created_at)}
          </p>
        </div>
        {action}
      </div>

      <p className="mt-3 whitespace-pre-line break-words text-slate-700">{analysis.summary}</p>

      {analysis.conditions.length > 0 && (
        <ul aria-label="Conditions stated in the document" className="mt-3 flex flex-wrap gap-1.5">
          {analysis.conditions.map((condition) => (
            <li
              key={condition}
              className="rounded-full bg-amber-50 px-2.5 py-0.5 text-xs font-medium text-amber-800"
            >
              {condition}
            </li>
          ))}
        </ul>
      )}

      <PlanEffects areas={analysis.protect_areas} conditions={analysis.condition_codes} />

      {hasDetails && (
        <>
          <button
            type="button"
            onClick={() => setOpen((o) => !o)}
            aria-expanded={open}
            aria-controls={open ? detailsId : undefined}
            className="btn-soft btn-sm mt-3"
          >
            Details
            <ChevronDownIcon
              className={`h-4 w-4 transition-transform ${open ? "rotate-180" : ""}`}
            />
          </button>
          {open && (
            <div id={detailsId} className="mt-3 space-y-4">
              {analysis.findings.length > 0 && (
                <div>
                  <p className={SECTION_TITLE}>Findings</p>
                  <ul className="mt-1 divide-y divide-slate-100">
                    {analysis.findings.map((finding, index) => (
                      <FindingRow key={`${finding.name}|${index}`} finding={finding} />
                    ))}
                  </ul>
                </div>
              )}
              <DetailList title="Medicines" items={analysis.medicines} />
              <DetailList title="Doctor's advice" items={analysis.doctor_advice} />
              <DetailList title="Training precautions" items={analysis.exercise_precautions} />
              <DetailList title="Eating precautions" items={analysis.diet_precautions} />
            </div>
          )}
        </>
      )}

      {footer && (
        <p className="mt-3 border-t border-slate-100 pt-3 text-xs text-slate-500">{footer}</p>
      )}
    </article>
  );
}
