// The form chart's colours (step 7c), apart from the chart itself: the page's legend uses them too, and the page
// must not load ECharts' chunk for a colour. The usual level's colour is on no other line of the chart: the
// browser check counts its pixels on the canvas to know the line was drawn.
export const COLOURS = {
  fitness: '#2563eb', // blue-600
  fatigue: '#e11d48', // rose-600
  form: '#7c3aed', // violet-600
  usual: '#f59e0b', // amber-500
  zero: '#71717a', // zinc-500: the classic number's usual level, 0
  chosen: '#3f3f46', // zinc-700: the chosen day's line
  building: '#a1a1aa', // zinc-400: the legend's sample of a line still building up
} as const

// The weight chart's (session 1.9): two colours that say nothing about good or bad.
export const WEIGHT_COLOURS = {
  smoothed: '#2563eb', // blue-600
  day: '#a1a1aa', // zinc-400: a dot, one day's weight
} as const

// The progress charts' (batch 6): one colour for the level, the same one light for its range. No colour that judges.
export const PROGRESS_COLOURS = {
  level: '#2563eb', // blue-600
  range: 'rgba(37, 99, 235, 0.2)',
  // Greys that read on the light page and on the dark one.
  words: '#71717a', // zinc-500
  zero: 'rgba(113, 113, 122, 0.9)',
  grid: 'rgba(113, 113, 122, 0.25)',
} as const

// The sleep charts'. The three stages are told apart by eye, by a colour-blind one too, on the light page and on the
// dark one (checked: neighbours in the bar, deutan 8.8 at least); each also has its name and its length beside it. Awake is
// the grey between them. Names of things, not good or bad.
export const SLEEP_COLOURS = {
  deep: '#1d4ed8', // blue-700
  light: '#0ea5e9', // sky-500
  rem: '#a855f7', // purple-500
  awake: '#a1a1aa', // zinc-400
  asleep: '#0d9488', // teal-600: the whole night, in the chart of the nights: none of the stages
  load: '#71717a', // zinc-500: the day's training load, or the machine's events an hour, under it
  mask: '#6366f1', // indigo-500: the mask of the ResMed machine was on
  words: '#71717a', // zinc-500
  grid: 'rgba(113, 113, 122, 0.25)',
} as const
