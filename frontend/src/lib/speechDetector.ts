// Tells speech from the room's own noise, from the loudness of a microphone measured a few
// times a second. Nothing here is a fixed "loud enough" number: speech is whatever stands
// clearly above the quiet level of the room, and that level is followed as it changes.

// The first measurements are taken as the room being quiet.
const CALIBRATION_SAMPLES = 3;
// The quiet level is not started higher than this, in case the user is already speaking
// during those first measurements.
const LOUDEST_QUIET_START = 0.02;
// Speech is at least this many times louder than the quiet level...
const SPEECH_RATIO = 2.5;
// ...and never quieter than this, however silent the room is.
const MIN_SPEECH_LEVEL = 0.01;
// How fast the quiet level follows the room: quickly when the room gets quieter, slowly
// when it gets louder. It stays where it is while someone speaks.
const FALL = 0.5;
const RISE = 0.05;
// Speech has to last this many measurements in a row before it counts as someone speaking,
// so a click or a knock is not taken for a voice.
const SAMPLES_TO_COUNT = 2;

/** How strong the voice is: 0 is quiet, 3 is loud. */
export type VoiceLevel = 0 | 1 | 2 | 3;

export interface SpeechDetector {
  /** Takes the loudness measured at `time` and returns how strong the voice is. */
  add: (loudness: number, time: number) => VoiceLevel;
  /** True once someone has spoken. */
  heardSpeech: () => boolean;
  /** How long it has been quiet at `time`, in the unit `add` was given. */
  quietFor: (time: number) => number;
}

export function createSpeechDetector(): SpeechDetector {
  let quiet = LOUDEST_QUIET_START;
  let calibrated = 0;
  let inARow = 0;
  let heard = false;
  let lastSpeechAt = 0;

  return {
    add(loudness, time) {
      // Exactly nothing is a microphone that is muted or has not started yet, not a room.
      if (loudness === 0) {
        inARow = 0;
        return 0;
      }
      if (calibrated < CALIBRATION_SAMPLES) {
        quiet = Math.min(quiet, loudness);
        calibrated += 1;
        return 0;
      }

      const threshold = Math.max(MIN_SPEECH_LEVEL, quiet * SPEECH_RATIO);
      if (loudness < threshold) {
        quiet += (loudness - quiet) * (loudness < quiet ? FALL : RISE);
        inARow = 0;
        return 0;
      }

      inARow += 1;
      if (inARow >= SAMPLES_TO_COUNT) heard = true;
      lastSpeechAt = time;
      if (loudness >= threshold * 4) return 3;
      return loudness >= threshold * 2 ? 2 : 1;
    },
    heardSpeech: () => heard,
    quietFor: (time) => time - lastSpeechAt,
  };
}
