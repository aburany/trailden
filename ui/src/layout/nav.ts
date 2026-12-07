// The pages of the app frame, and the step that brings each one (step 7: (a) the workout list and calendar,
// (b) a workout's page, (c) the form chart, records, heatmap and a first dashboard).
export type Page = { path: string; label: string; step?: string; what?: string }

export const PAGES: Page[] = [
  { path: '/', label: 'Home' },
  { path: '/workouts', label: 'Workouts', step: '7a', what: 'the list of workouts, newest first' },
  { path: '/calendar', label: 'Calendar', step: '7a', what: 'the workouts of each month, by day' },
  { path: '/fitness', label: 'Fitness', step: '7c', what: 'fitness, fatigue and form, per sport and all' },
  { path: '/records', label: 'Records', step: '7c', what: 'best efforts and records, streaks and totals' },
  { path: '/heatmap', label: 'Heatmap', step: '7c', what: 'where the workouts went (needs the route lines first)' },
  { path: '/settings', label: 'Settings' },
]
