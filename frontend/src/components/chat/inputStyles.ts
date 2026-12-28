// The height of the text box when it holds one line. The buttons beside it share it.
export const ONE_LINE = "h-[2.625rem] sm:h-[2.375rem]";

const ICON_BUTTON = `grid w-10 shrink-0 place-items-center rounded-lg border ${ONE_LINE}`;

/** An icon button beside the text box. With `aria-disabled` it looks busy and stays focusable. */
export const INPUT_BUTTON = `${ICON_BUTTON} border-slate-300 bg-white text-slate-600 transition hover:bg-slate-100 aria-disabled:cursor-not-allowed aria-disabled:opacity-50 aria-disabled:hover:bg-white`;

/** The same button for something that is not available. It looks disabled and does nothing. */
export const INPUT_BUTTON_OFF = `${ICON_BUTTON} cursor-not-allowed border-slate-200 bg-slate-50 text-slate-300`;

/** The same button while it is recording. Pressing it stops the recording. */
export const INPUT_BUTTON_RECORDING = `${ICON_BUTTON} border-red-300 bg-red-50 text-red-600 transition hover:bg-red-100`;
