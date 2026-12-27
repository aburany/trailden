// The browser tab's title (review report B, B21): "Calendar - Trailden", so tabs and the history can be told apart.
import { useEffect } from 'react'
import { PAGES } from './nav'

const APP = 'Trailden'

/** The title of a page of the menu; the app's own name for Home and for a page that says its own (useTitle). */
export function titleOf(pathname: string): string {
  const page = PAGES.find(({ path }) => path === pathname)
  return page === undefined || page.path === '/' ? APP : withApp(page.label)
}

const withApp = (words: string): string => `${words} - ${APP}`

/** A page that isn't in the menu (a workout) says its own title, once it knows it. */
export function useTitle(words: string | null): void {
  useEffect(() => {
    if (words !== null) document.title = withApp(words)
  }, [words])
}
