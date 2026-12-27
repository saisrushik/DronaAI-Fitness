import { cloneElement, useId, type ReactElement } from "react";

// The tooltip always opens upwards. `placement` picks what it sits above.
const PLACEMENT = {
  // Above the control, starting at its left edge.
  control: { wrapper: "relative", tip: "left-0 max-w-[min(16rem,calc(100vw-10rem))]" },
  // Above the row the control is in, ending at the row's right edge. The row is the nearest
  // ancestor with `relative`. For controls near the right edge of a card, where a long
  // tooltip lined up with the control itself would stick out of the card.
  "row-end": { wrapper: "", tip: "right-0 max-w-[min(16rem,100%)]" },
} as const;

interface Props {
  text: string;
  placement?: keyof typeof PLACEMENT;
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
export default function Tooltip({ text, placement = "control", hidden = false, children }: Props) {
  const id = useId();
  const { wrapper, tip } = PLACEMENT[placement];

  return (
    <span className={`group/tooltip inline-flex ${wrapper}`}>
      {cloneElement(children, {
        "aria-describedby": id,
        // Marks the control so the tooltip can follow its keyboard focus.
        className: `${children.props.className ?? ""} peer/tooltip`,
      })}
      <span
        id={id}
        role="tooltip"
        className={`pointer-events-none absolute bottom-full z-30 mb-2 hidden w-max rounded-lg bg-slate-800 px-2.5 py-1.5 text-left text-xs font-normal leading-snug text-white shadow-lg ${tip} ${
          hidden ? "" : "group-hover/tooltip:block peer-focus-visible/tooltip:block"
        }`}
      >
        {text}
      </span>
    </span>
  );
}
