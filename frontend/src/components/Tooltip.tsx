import { cloneElement, useId, type ReactElement } from "react";

// The tooltip opens above the control. `align` picks the edge it lines up with, so a control
// near the right edge of its container can keep the tooltip inside it.
const ALIGN = {
  start: "left-0",
  end: "right-0",
} as const;

interface Props {
  text: string;
  align?: keyof typeof ALIGN;
  /** Keeps the tooltip away, for example while the control's own menu is open. */
  hidden?: boolean;
  /** The one control the tooltip describes, such as a button. */
  children: ReactElement<{ className?: string; "aria-describedby"?: string }>;
}

/**
 * A short explanation shown while its control is hovered or has keyboard focus. CSS only.
 * A natively `disabled` button cannot take focus, so give a control that must stay reachable
 * by keyboard `aria-disabled` instead.
 */
export default function Tooltip({ text, align = "start", hidden = false, children }: Props) {
  const id = useId();

  return (
    <span className="group/tooltip relative inline-flex">
      {cloneElement(children, {
        "aria-describedby": id,
        // Marks the control so the tooltip can follow its keyboard focus.
        className: `${children.props.className ?? ""} peer/tooltip`,
      })}
      <span
        id={id}
        role="tooltip"
        className={`pointer-events-none absolute bottom-full z-30 mb-2 hidden w-max max-w-[min(16rem,calc(100vw-10rem))] rounded-lg bg-slate-800 px-2.5 py-1.5 text-left text-xs font-normal leading-snug text-white shadow-lg ${
          ALIGN[align]
        } ${hidden ? "" : "group-hover/tooltip:block peer-focus-visible/tooltip:block"}`}
      >
        {text}
      </span>
    </span>
  );
}
