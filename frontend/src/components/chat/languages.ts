/** Languages an answer can be translated into, in menu order. `name` is the English name. */
export const LANGUAGES = [
  { code: "as-IN", name: "Assamese" },
  { code: "bn-IN", name: "Bengali" },
  { code: "brx-IN", name: "Bodo" },
  { code: "doi-IN", name: "Dogri" },
  { code: "en-IN", name: "English" },
  { code: "gu-IN", name: "Gujarati" },
  { code: "hi-IN", name: "Hindi" },
  { code: "kn-IN", name: "Kannada" },
  { code: "ks-IN", name: "Kashmiri" },
  { code: "kok-IN", name: "Konkani" },
  { code: "mai-IN", name: "Maithili" },
  { code: "ml-IN", name: "Malayalam" },
  { code: "mni-IN", name: "Manipuri" },
  { code: "mr-IN", name: "Marathi" },
  { code: "ne-IN", name: "Nepali" },
  { code: "od-IN", name: "Odia" },
  { code: "pa-IN", name: "Punjabi" },
  { code: "sa-IN", name: "Sanskrit" },
  { code: "sat-IN", name: "Santali" },
  { code: "sd-IN", name: "Sindhi" },
  { code: "ta-IN", name: "Tamil" },
  { code: "te-IN", name: "Telugu" },
  { code: "ur-IN", name: "Urdu" },
] as const satisfies readonly { code: string; name: string }[];

export type Language = (typeof LANGUAGES)[number];
export type LanguageCode = Language["code"];

/** English name for a language code. A code that is not in the list is shown as it is. */
export const languageName = (code: string) =>
  LANGUAGES.find((language) => language.code === code)?.name ?? code;

// The languages an answer can be read aloud in. The same list is in backend/app/ai/speech.py.
const SPEAKABLE: readonly string[] = [
  "bn-IN",
  "en-IN",
  "gu-IN",
  "hi-IN",
  "kn-IN",
  "ml-IN",
  "mr-IN",
  "od-IN",
  "pa-IN",
  "ta-IN",
  "te-IN",
] satisfies readonly LanguageCode[];

/** Whether an answer shown in this language can be read aloud. */
export const canBeSpoken = (code: string) => SPEAKABLE.includes(code);
