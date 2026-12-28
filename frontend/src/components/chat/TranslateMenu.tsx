import { useEffect, useId, useRef, useState, type KeyboardEvent } from "react";
import Tooltip from "../Tooltip";
import { CheckIcon, TranslateIcon } from "./icons";
import { LANGUAGES, type LanguageCode } from "./languages";

// Space the open menu needs below its button. With less, it opens upwards.
const MENU_SPACE = 270;

interface Props {
  /** Code of the language the answer is written in. It is left out of the menu. */
  own: string;
  /** Code of the translation being shown, or null while the answer is shown as written. */
  selected: string | null;
  onSelect: (code: LanguageCode) => void;
}

export default function TranslateMenu({ own, selected, onSelect }: Props) {
  const [open, setOpen] = useState(false);
  const [opensUp, setOpensUp] = useState(false);
  const wrapper = useRef<HTMLDivElement>(null);
  const trigger = useRef<HTMLButtonElement>(null);
  const menu = useRef<HTMLDivElement>(null);
  const menuId = useId();

  const items = () => Array.from(menu.current?.querySelectorAll<HTMLButtonElement>("button") ?? []);

  const close = () => {
    setOpen(false);
    trigger.current?.focus();
  };

  useEffect(() => {
    if (!open) return;
    // Start on the chosen language, or on the first one.
    const options = items();
    (
      options.find((option) => option.getAttribute("aria-checked") === "true") ?? options[0]
    )?.focus();

    const onClick = (event: MouseEvent) => {
      if (!wrapper.current?.contains(event.target as Node)) setOpen(false);
    };
    const onKey = (event: globalThis.KeyboardEvent) => event.key === "Escape" && close();
    document.addEventListener("mousedown", onClick);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("mousedown", onClick);
      document.removeEventListener("keydown", onKey);
    };
  }, [open]);

  const toggle = () => {
    if (!open && trigger.current) {
      const { top, bottom } = trigger.current.getBoundingClientRect();
      const below = window.innerHeight - bottom;
      setOpensUp(below < MENU_SPACE && top > below);
    }
    setOpen((o) => !o);
  };

  const onMenuKey = (event: KeyboardEvent<HTMLDivElement>) => {
    if (event.key === "Tab") {
      event.preventDefault();
      close();
      return;
    }
    const options = items();
    const current = options.findIndex((option) => option === document.activeElement);
    const targets: Record<string, number> = {
      ArrowDown: current + 1,
      ArrowUp: current - 1,
      Home: 0,
      End: options.length - 1,
    };
    if (!(event.key in targets)) return;
    event.preventDefault();
    options[(targets[event.key] + options.length) % options.length]?.focus();
  };

  const choose = (code: LanguageCode) => {
    onSelect(code);
    close();
  };

  return (
    <div ref={wrapper} className="relative">
      <Tooltip text="Translate this answer" hidden={open}>
        <button
          ref={trigger}
          type="button"
          onClick={toggle}
          aria-label="Translate"
          aria-haspopup="menu"
          aria-expanded={open}
          aria-controls={open ? menuId : undefined}
          className={`grid h-8 w-8 place-items-center rounded-lg transition hover:bg-slate-100 hover:text-slate-800 ${
            open ? "bg-slate-100 text-slate-800" : "text-slate-500"
          }`}
        >
          <TranslateIcon className="h-4 w-4" />
        </button>
      </Tooltip>

      {open && (
        <div
          ref={menu}
          id={menuId}
          role="menu"
          aria-label="Translate this answer into"
          onKeyDown={onMenuKey}
          className={`absolute left-0 z-20 max-h-60 w-48 overflow-y-auto rounded-xl border border-slate-200 bg-white p-1 shadow-xl ${
            opensUp ? "bottom-full mb-1" : "top-full mt-1"
          }`}
        >
          {LANGUAGES.filter((language) => language.code !== own).map((language) => {
            const checked = language.code === selected;
            return (
              <button
                key={language.code}
                type="button"
                role="menuitemradio"
                aria-checked={checked}
                onClick={() => choose(language.code)}
                className="flex w-full items-center justify-between gap-2 rounded-lg px-3 py-1.5 text-left text-sm text-slate-700 outline-none hover:bg-slate-50 focus:bg-indigo-50 focus:text-indigo-800"
              >
                {language.name}
                {checked && <CheckIcon className="h-4 w-4 shrink-0 text-indigo-600" />}
              </button>
            );
          })}
        </div>
      )}
    </div>
  );
}
