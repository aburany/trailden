// The app: React Router for the pages, TanStack Query for the server's answers.
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createBrowserRouter, RouterProvider, type RouteObject } from 'react-router'
import { ApiError, ServerUnreachable } from './api/client'
import { Frame } from './layout/Frame'
import { PAGES } from './layout/nav'
import { lazyPage } from './lazyPage'
import Home from './pages/Home'
import { NotFound, Placeholder } from './pages/Placeholder'
import { RouteError } from './pages/RouteError'
import Settings from './pages/Settings'

// The pages of step 7 come from chunks of their own, so the entry chunk (every page loads it) stays small; the
// list, the calendar, a workout's page, the form chart, the records page, the heatmap, the thresholds, the weight and
// the blocks they use load with them. MapLibre loads only with a map (the workout page's for a workout with a line, the
// heatmap's; one chunk for both), ECharts only with a chart (the workout page's, the form chart's and the weight's, one
// chunk for all): the list loads neither.
const Workouts = lazyPage(() => import('./pages/Workouts'))
const Calendar = lazyPage(() => import('./pages/Calendar'))
const Workout = lazyPage(() => import('./pages/Workout'))
const Fitness = lazyPage(() => import('./pages/Fitness'))
const Records = lazyPage(() => import('./pages/Records'))
const Heatmap = lazyPage(() => import('./pages/Heatmap'))
const Thresholds = lazyPage(() => import('./pages/Thresholds'))
const Weight = lazyPage(() => import('./pages/Weight'))

const queries = new QueryClient({
  defaultOptions: {
    queries: {
      // An answer of the API (a 4xx, a 5xx) is the answer: asking again changes nothing. A page that reloads
      // itself (ServerUnreachable) must not be asked again either.
      retry: (count, error) => !(error instanceof ApiError || error instanceof ServerUnreachable) && count < 2,
      refetchOnWindowFocus: false,
      // Always ask, also when the browser says it is offline: the fetch wrapper decides what a failed call
      // means (offline: the page's "Try again", never a reload). TanStack's default would hold the query
      // back and show "Loading…" until the network is back.
      networkMode: 'always',
      // Back online, a shown query that failed (or is stale) is asked again. TanStack switches this off by
      // itself under networkMode 'always' (query-core's defaultQueryOptions): set on purpose.
      refetchOnReconnect: true,
    },
    mutations: { networkMode: 'always' },
  },
})

const children: RouteObject[] = [
  { index: true, element: <Home /> },
  { path: 'settings', element: <Settings /> },
  { path: 'workouts', element: <Workouts /> },
  { path: 'workouts/:id', element: <Workout /> },
  { path: 'calendar', element: <Calendar /> },
  { path: 'fitness', element: <Fitness /> },
  { path: 'records', element: <Records /> },
  { path: 'heatmap', element: <Heatmap /> },
  { path: 'thresholds', element: <Thresholds /> },
  { path: 'weight', element: <Weight /> },
  ...PAGES.filter((page) => page.step).map((page) => ({ path: page.path.slice(1), element: <Placeholder page={page} /> })),
  { path: '*', element: <NotFound /> },
]

// The errorElement catches what a page throws while it renders, and a page file that can't be loaded: our own
// screen (pages/RouteError.tsx), never React Router's.
const router = createBrowserRouter([{ path: '/', element: <Frame />, errorElement: <RouteError />, children }])

export function App() {
  return (
    <QueryClientProvider client={queries}>
      <RouterProvider router={router} />
    </QueryClientProvider>
  )
}
