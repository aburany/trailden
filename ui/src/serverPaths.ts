// The first parts of a path the server answers itself (web/src/trailden_web/views.py, RESERVED): the status
// page, the health check, the API, the built files and the address Withings sends him back to. A link to one of them is a plain link (a full page
// load), never a client route, and no client route may start with one. A test holds this list to the server's.
export const SERVER_PREFIXES = ['status', 'healthz', 'api', 'assets', 'withings'] as const

export function isServerPath(href: string): boolean {
  // "?page=2" and "#lap-3": the current page, with another query or at another place (a list's paging): the
  // router's.
  if (href.startsWith('?') || href.startsWith('#')) return false
  if (!href.startsWith('/') || href.startsWith('//')) return true // another site, mailto:, ...: never the router
  const first = href.slice(1).split(/[/?#]/, 1)[0]
  return (SERVER_PREFIXES as readonly string[]).includes(first)
}
