// The pages of the app frame, and the step that brings each one not built yet (`step`: step 7c's heatmap). A
// page with a step is a placeholder. The form chart (`/fitness`) and the records (`/records`) are step 7c's. A workout's own page
// (`/workouts/<id>`, step 7b) is reached from the list and the calendar, not from the frame.
export type Page = { path: string; label: string; step?: string; what?: string }

export const PAGES: Page[] = [
  { path: '/', label: 'Home' },
  { path: '/workouts', label: 'Workouts' },
  { path: '/calendar', label: 'Calendar' },
  { path: '/fitness', label: 'Fitness' },
  { path: '/records', label: 'Records' },
  { path: '/heatmap', label: 'Heatmap', step: '7c', what: 'where the workouts went (needs the route lines first)' },
  { path: '/settings', label: 'Settings' },
]
