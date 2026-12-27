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
