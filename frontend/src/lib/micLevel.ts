/** Measures how loud a microphone is while it records. */
export interface LevelMeter {
  /**
   * The loudness right now (RMS): 0 is silence, 1 is as loud as it gets.
   * null while the browser has not let the measuring start.
   */
  level: () => number | null;
  /** Stops measuring. Must be called when the microphone is given back. */
  close: () => void;
}

// How many samples one measurement looks at: about 40 milliseconds of sound.
const WINDOW = 2048;

/** Starts measuring `stream`. Returns null in a browser that cannot do it. */
export function openLevelMeter(stream: MediaStream): LevelMeter | null {
  if (typeof AudioContext === "undefined") return null;

  let context: AudioContext | null = null;
  try {
    context = new AudioContext();
    const source = context.createMediaStreamSource(stream);
    const analyser = context.createAnalyser();
    analyser.fftSize = WINDOW;
    // Only measured: the microphone is never connected to the speakers.
    source.connect(analyser);
    const samples = new Float32Array(WINDOW);
    const running = context;
    // Some browsers start it paused when it is made a moment after the click.
    void running.resume().catch(() => undefined);

    return {
      level: () => {
        if (running.state !== "running") return null;
        analyser.getFloatTimeDomainData(samples);
        let squares = 0;
        for (const sample of samples) squares += sample * sample;
        return Math.sqrt(squares / samples.length);
      },
      close: () => {
        source.disconnect();
        if (running.state !== "closed") void running.close().catch(() => undefined);
      },
    };
  } catch {
    if (context && context.state !== "closed") void context.close().catch(() => undefined);
    return null;
  }
}
