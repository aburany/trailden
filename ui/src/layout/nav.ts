// The pages of the app frame, and the step that brings each one not built yet (`step`: step 7c's records and
// heatmap). A page with a step is a placeholder. The form chart (`/fitness`) is step 7c's first page. A workout's own page
// (`/workouts/<id>`, step 7b) is reached from the list and the calendar, not from the frame.
export type Page = { path: string; label: string; step?: string; what?: string }

export const PAGES: Page[] = [
  { path: '/', label: 'Home' },
  { path: '/workouts', label: 'Workouts' },
  { path: '/calendar', label: 'Calendar' },
  { path: '/fitness', label: 'Fitness' },
  { path: '/records', label: 'Records', step: '7c', what: 'best efforts and records, streaks and totals' },
  { path: '/heatmap', label: 'Heatmap', step: '7c', what: 'where the workouts went (needs the route lines first)' },
  { path: '/settings', label: 'Settings' },
]
