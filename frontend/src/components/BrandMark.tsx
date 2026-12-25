import { useId } from "react";

/**
 * The Aurora mark, drawn inline so it follows the active theme: the arc takes
 * the accent ramp and the plate takes the theme's panel colour. The static
 * /logo.svg stays as the favicon.
 *
 * Paints that reference CSS variables live in `style`, not attributes, because
 * `var()` and `color-mix()` are not valid in SVG presentation attributes.
 */
export function BrandMark({ size = 38, className = "" }: { size?: number; className?: string }) {
  const gradient = `brand-arc-${useId().replace(/[^a-zA-Z0-9_-]/g, "")}`;
  return (
    <svg
      className={`brand-mark-svg ${className}`.trim()}
      width={size}
      height={size}
      viewBox="0 0 64 64"
      aria-hidden="true"
      focusable="false"
    >
      <defs>
        <linearGradient id={gradient} x1="8" y1="10" x2="58" y2="40" gradientUnits="userSpaceOnUse">
          <stop style={{ stopColor: "var(--accent)" }} />
          <stop offset="0.55" style={{ stopColor: "var(--accent-3)" }} />
          <stop offset="1" style={{ stopColor: "var(--accent-2)" }} />
        </linearGradient>
      </defs>
      <rect width="64" height="64" rx="16" style={{ fill: "var(--panel-2)" }} />
      <path
        d="M9 41c9.5-2 18-9 23-17 5 8 13.5 15 23 17"
        strokeWidth="4"
        strokeLinecap="round"
        style={{ stroke: `url(#${gradient})`, fill: "none" }}
      />
      <path
        d="M12 50l13-20 7 10 6-7 14 17H12z"
        style={{ fill: "color-mix(in srgb, var(--ink) 12%, var(--bg-1))" }}
      />
      <path
        d="M25 30l-6.5 10.2L25 36l3.4 3.6L31.5 33 25 30z"
        style={{ fill: "color-mix(in srgb, var(--ink) 72%, transparent)" }}
      />
      <path
        d="M12 50l13-20 7 10 6-7 14 17H12z"
        strokeWidth="1.5"
        strokeLinejoin="round"
        style={{ fill: "none", stroke: "color-mix(in srgb, var(--ink) 30%, transparent)" }}
      />
    </svg>
  );
}
