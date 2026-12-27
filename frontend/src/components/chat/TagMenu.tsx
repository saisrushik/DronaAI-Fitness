import { useEffect, useRef } from "react";
import { tagOptionId, type TagOption, type TagSign } from "./tags";

interface Props {
  id: string;
  label: string;
  sign: TagSign;
  options: TagOption[];
  activeIndex: number;
  onPick: (index: number) => void;
  onHover: (index: number) => void;
}

/** The list that opens above the text box while an "@" or "#" tag is being typed. */
export default function TagMenu({ id, label, sign, options, activeIndex, onPick, onHover }: Props) {
  const active = useRef<HTMLLIElement>(null);

  useEffect(() => {
    active.current?.scrollIntoView({ block: "nearest" });
  }, [activeIndex]);

  return (
    <ul
      id={id}
      role="listbox"
      aria-label={label}
      className="absolute bottom-full left-0 z-20 mb-2 max-h-56 w-full max-w-xs overflow-y-auto rounded-xl border border-slate-200 bg-white p-1 shadow-xl"
    >
      {options.map((option, index) => {
        const selected = index === activeIndex;
        return (
          <li
            key={option.key}
            ref={selected ? active : undefined}
            id={tagOptionId(id, index)}
            role="option"
            aria-selected={selected}
            // Keeps the caret in the text box when a row is clicked.
            onMouseDown={(event) => event.preventDefault()}
            onClick={() => onPick(index)}
            onMouseEnter={() => onHover(index)}
            className={`flex cursor-pointer items-center justify-between gap-3 rounded-lg px-3 py-2 text-sm ${
              selected ? "bg-indigo-50 text-indigo-800" : "text-slate-700"
            }`}
          >
            <span className="min-w-0">
              <span className="block truncate font-medium">{option.label}</span>
              <span className="block truncate text-xs text-slate-500">
                {sign}
                {option.word}
              </span>
            </span>
            {option.note && (
              <span className="shrink-0 text-xs capitalize text-slate-400">{option.note}</span>
            )}
          </li>
        );
      })}
    </ul>
  );
}
