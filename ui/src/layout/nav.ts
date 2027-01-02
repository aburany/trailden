// The pages of the app frame, and the step that brings each one not built yet (`step`: a page with one is a
// placeholder; none is left since step 7c's form chart, records and heatmap). A workout's own page
// (`/workouts/<id>`, step 7b) is reached from the list and the calendar, not from the frame.
export type Page = { path: string; label: string; step?: string; what?: string }

export const PAGES: Page[] = [
  { path: '/', label: 'Home' },
  { path: '/workouts', label: 'Workouts' },
  { path: '/calendar', label: 'Calendar' },
  { path: '/fitness', label: 'Fitness' },
  { path: '/progress', label: 'Progress' },
  { path: '/records', label: 'Records' },
  { path: '/heatmap', label: 'Heatmap' },
  { path: '/weight', label: 'Weight' },
  { path: '/sleep', label: 'Sleep' },
  { path: '/health', label: 'Health' },
  { path: '/thresholds', label: 'Thresholds' },
  { path: '/settings', label: 'Settings' },
]
