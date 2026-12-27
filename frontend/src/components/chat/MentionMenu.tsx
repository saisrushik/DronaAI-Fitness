import { useEffect, useRef } from "react";
import type { Person } from "../../lib/chat";
import { mentionOptionId } from "./mentions";

interface Props {
  id: string;
  people: Person[];
  activeIndex: number;
  onPick: (person: Person) => void;
  onHover: (index: number) => void;
}

/** The list of people that opens above the text box while an @mention is being typed. */
export default function MentionMenu({ id, people, activeIndex, onPick, onHover }: Props) {
  const active = useRef<HTMLLIElement>(null);

  useEffect(() => {
    active.current?.scrollIntoView({ block: "nearest" });
  }, [activeIndex]);

  return (
    <ul
      id={id}
      role="listbox"
      aria-label="People you can ask about"
      className="absolute bottom-full left-0 z-20 mb-2 max-h-56 w-full max-w-xs overflow-y-auto rounded-xl border border-slate-200 bg-white p-1 shadow-xl"
    >
      {people.map((person, index) => {
        const selected = index === activeIndex;
        return (
          <li
            key={person.id}
            ref={selected ? active : undefined}
            id={mentionOptionId(id, index)}
            role="option"
            aria-selected={selected}
            // Keeps the caret in the text box when an option is clicked.
            onMouseDown={(event) => event.preventDefault()}
            onClick={() => onPick(person)}
            onMouseEnter={() => onHover(index)}
            className={`flex cursor-pointer items-center justify-between gap-3 rounded-lg px-3 py-2 text-sm ${
              selected ? "bg-indigo-50 text-indigo-800" : "text-slate-700"
            }`}
          >
            <span className="min-w-0">
              <span className="block truncate font-medium">{person.name}</span>
              <span className="block truncate text-xs text-slate-500">@{person.handle}</span>
            </span>
            <span className="shrink-0 text-xs capitalize text-slate-400">{person.kind}</span>
          </li>
        );
      })}
    </ul>
  );
}
