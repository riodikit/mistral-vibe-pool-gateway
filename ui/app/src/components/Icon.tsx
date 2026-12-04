export type IconName =
  | "pulse"
  | "sliders"
  | "box"
  | "wave"
  | "refresh"
  | "play"
  | "stop"
  | "restart"
  | "key"
  | "sun"
  | "moon"
  | "copy"
  | "check"

const paths: Record<IconName, string> = {
  pulse: "M3 12h4l3 8 4-16 3 8h4",
  sliders:
    "M4 21v-7M4 10V3M12 21v-10M12 7V3M20 21v-4M20 13V3M1 14h6M9 7h6M17 13h6",
  box: "M21 16V8a2 2 0 0 0-1-1.73l-7-4a2 2 0 0 0-2 0l-7 4A2 2 0 0 0 3 8v8a2 2 0 0 0 1 1.73l7 4a2 2 0 0 0 2 0l7-4A2 2 0 0 0 21 16zM3.27 6.96 12 12.01l8.73-5.05M12 22.08V12",
  wave: "M3 12h3l2.5-7 3 14 2.5-7h7",
  refresh: "M21 12a9 9 0 1 1-2.64-6.36M21 3v6h-6",
  play: "M6 4l14 8-14 8V4z",
  stop: "M6 6h12v12H6z",
  restart: "M3 12a9 9 0 1 0 2.64-6.36M3 3v6h6",
  key: "M15 7a4 4 0 1 1-8 0 4 4 0 0 1 8 0zM11.5 10.5 4 18v2h3l1-1v-1h1v-1h1v-1l1.5-1.5",
  sun: "M12 4V2M12 22v-2M4 12H2M22 12h-2M5.6 5.6 4.2 4.2M19.8 19.8l-1.4-1.4M18.4 5.6l1.4-1.4M4.2 19.8l1.4-1.4M12 8a4 4 0 1 0 0 8 4 4 0 0 0 0-8z",
  moon: "M21 12.8A9 9 0 1 1 11.2 3a7 7 0 0 0 9.8 9.8z",
  copy: "M9 9h10v10H9zM5 15H3V3h12v2",
  check: "M4 12l5 5L20 6",
}

export function Icon({ name, size = 16 }: { name: IconName; size?: number }) {
  return (
    <svg
      viewBox="0 0 24 24"
      width={size}
      height={size}
      aria-hidden="true"
      focusable="false"
    >
      <path d={paths[name]} />
    </svg>
  )
}
