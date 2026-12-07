// The app: React Router for the pages, TanStack Query for the server's answers.
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { lazy } from 'react'
import { createBrowserRouter, RouterProvider, type RouteObject } from 'react-router'
import { ApiError, ServerUnreachable } from './api/client'
import { Frame } from './layout/Frame'
import { PAGES } from './layout/nav'
import Home from './pages/Home'
import { NotFound, Placeholder } from './pages/Placeholder'
import Settings from './pages/Settings'

// MapLibre and ECharts load only with the page that draws them (their own chunks): the list doesn't load them.
const Probe = lazy(() => import('./probe/ProbePage'))

const queries = new QueryClient({
  defaultOptions: {
    queries: {
      // An answer of the API (a 4xx, a 5xx) is the answer: asking again changes nothing. A page that reloads
      // itself (ServerUnreachable) must not be asked again either.
      retry: (count, error) => !(error instanceof ApiError || error instanceof ServerUnreachable) && count < 2,
      refetchOnWindowFocus: false,
    },
  },
})

const children: RouteObject[] = [
  { index: true, element: <Home /> },
  { path: 'settings', element: <Settings /> },
  ...PAGES.filter((page) => page.step).map((page) => ({ path: page.path.slice(1), element: <Placeholder page={page} /> })),
  // The check of the content policy draws a map and a chart here (step 7.0); linked from nowhere.
  { path: 'probe', element: <Probe /> },
  { path: '*', element: <NotFound /> },
]

const router = createBrowserRouter([{ path: '/', element: <Frame />, children }])

export function App() {
  return (
    <QueryClientProvider client={queries}>
      <RouterProvider router={router} />
    </QueryClientProvider>
  )
}
