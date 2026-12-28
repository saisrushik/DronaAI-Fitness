import { useId } from "react";

const SKIN = "#c98d5f";
const SKIN_SHADE = "#b0744a";
const HAIR = "#e2e8f0";
const HAIR_SHADE = "#cbd5e1";
const BEARD = "#f1f5f9";
const SAFFRON = "#f59e0b";
const SAFFRON_SHADE = "#d97706";
const BEAD = "#7c2d12";

interface Props {
  /** Sets the size, for example "h-8 w-8". */
  className?: string;
  /** True where the avatar only sits beside text that is announced anyway. */
  decorative?: boolean;
}

/**
 * The assistant's face: Drona drawn as an old sage, with his hair in a top knot, a white
 * beard, a tilak, a saffron cloth over one shoulder and a string of rudraksha beads.
 */
export default function DronaAvatar({ className = "h-8 w-8", decorative = false }: Props) {
  // Several avatars are on the page at once, and each needs its own id for the round clip.
  const clip = useId();
  const name = decorative
    ? ({ "aria-hidden": true } as const)
    : ({ role: "img", "aria-label": "Drona, the assistant" } as const);

  return (
    <svg viewBox="0 0 96 96" className={`shrink-0 ${className}`} {...name}>
      <defs>
        <clipPath id={clip}>
          <circle cx="48" cy="48" r="48" />
        </clipPath>
      </defs>
      <g clipPath={`url(#${clip})`}>
        <rect width="96" height="96" fill="#3730a3" />
        <circle cx="48" cy="44" r="34" fill="#4338ca" />

        {/* Long hair falling behind the shoulders */}
        <path d="M25 42C21 58 21 72 18 86H78C75 72 75 58 71 42Z" fill={HAIR_SHADE} />
        <path d="M4 96C6 84 22 76 48 76C74 76 90 84 92 96Z" fill={SKIN_SHADE} />
        {/* The cloth over his left shoulder, and one fold in it */}
        <path d="M58 76C76 77 90 84 92 96H28C40 91 51 85 58 76Z" fill={SAFFRON} />
        <path
          d="M70 80C62 88 52 93 42 96"
          fill="none"
          stroke={SAFFRON_SHADE}
          strokeWidth="1.5"
          strokeLinecap="round"
        />
        {/* The beads: a dotted line, one dot for each bead */}
        <path
          d="M25 80Q48 110 71 80"
          fill="none"
          stroke={BEAD}
          strokeWidth="3.6"
          strokeLinecap="round"
          strokeDasharray="0.1 4.9"
        />

        <ellipse cx="26.5" cy="48" rx="3.2" ry="5.5" fill={SKIN_SHADE} />
        <ellipse cx="69.5" cy="48" rx="3.2" ry="5.5" fill={SKIN_SHADE} />
        <path
          d="M27 43C27 29 36 22 48 22C60 22 69 29 69 43C69 59 60 70 48 70C36 70 27 59 27 43Z"
          fill={SKIN}
        />

        {/* Hair over the forehead, the top knot, and the band that ties it */}
        <path
          d="M26 47C23 27 36 16 48 16C60 16 73 27 70 47C67 36 59 30 48 30C37 30 29 36 26 47Z"
          fill={HAIR}
        />
        <ellipse cx="48" cy="11" rx="8.5" ry="7.5" fill={HAIR} />
        <path
          d="M43 9.5C45 7 51 7 53 9.5"
          fill="none"
          stroke={HAIR_SHADE}
          strokeWidth="1.3"
          strokeLinecap="round"
        />
        <path d="M41.5 18.5H54.5" stroke={SAFFRON_SHADE} strokeWidth="3" strokeLinecap="round" />

        {/* Tilak */}
        <path d="M48 33V40" stroke="#dc2626" strokeWidth="2.8" strokeLinecap="round" />

        {/* Eyebrows, closed eyes and nose */}
        <g fill="none" strokeLinecap="round">
          <path d="M34 43.5Q39 40 44 43M52 43Q57 40 62 43.5" stroke={BEARD} strokeWidth="2.4" />
          <path
            d="M35 48.5Q39.5 51.5 44 48.5M52 48.5Q56.5 51.5 61 48.5"
            stroke="#4a2c17"
            strokeWidth="1.6"
          />
          <path d="M48 48V54.5" stroke={SKIN_SHADE} strokeWidth="1.8" />
        </g>

        {/* Beard, two locks in it, and the moustache on top */}
        <path
          d="M27 46C25 64 31 82 48 93C65 82 71 64 69 46C68 54 62 59 55 59H41C34 59 28 54 27 46Z"
          fill={BEARD}
        />
        <path
          d="M41 68C41 77 44 84 48 89M55 68C55 77 52 84 48 89"
          fill="none"
          stroke={HAIR_SHADE}
          strokeWidth="1.3"
          strokeLinecap="round"
        />
        <path
          d="M48 56.5C43 54 37 56.5 34 64C39.5 64 45 63 48 60C51 63 56.5 64 62 64C59 56.5 53 54 48 56.5Z"
          fill="#ffffff"
        />
      </g>
    </svg>
  );
}
