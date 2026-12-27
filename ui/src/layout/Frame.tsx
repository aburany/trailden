// The app frame: Catalyst's sidebar layout. The status page is a server page (a plain link, no script), so it
// still works when a release ships a broken bundle.
import {
  AdjustmentsHorizontalIcon,
  CalendarDaysIcon,
  ChartBarIcon,
  Cog6ToothIcon,
  HomeIcon,
  MapIcon,
  QueueListIcon,
  ScaleIcon,
  ServerStackIcon,
  TrophyIcon,
} from '@heroicons/react/20/solid'
import { useQueryClient } from '@tanstack/react-query'
import { Suspense, useEffect, useLayoutEffect } from 'react'
import { Outlet, useLocation } from 'react-router'
import { FRESHNESS } from '../api/freshness'
import { Navbar, NavbarSection, NavbarSpacer } from '../catalyst/navbar'
import {
  Sidebar,
  SidebarBody,
  SidebarFooter,
  SidebarHeader,
  SidebarItem,
  SidebarLabel,
  SidebarSection,
  SidebarSpacer,
} from '../catalyst/sidebar'
import { SidebarLayout } from '../catalyst/sidebar-layout'
import { FreshnessNotice } from './FreshnessNotice'
import { PAGES } from './nav'
import { titleOf } from './titles'
import { land } from './trail'

const ICONS: Record<string, typeof HomeIcon> = {
  '/': HomeIcon,
  '/workouts': QueueListIcon,
  '/calendar': CalendarDaysIcon,
  '/fitness': ChartBarIcon,
  '/records': TrophyIcon,
  '/heatmap': MapIcon,
  '/weight': ScaleIcon,
  '/thresholds': AdjustmentsHorizontalIcon,
  '/settings': Cog6ToothIcon,
}

function isCurrent(path: string, current: string): boolean {
  return path === '/' ? current === '/' : current === path || current.startsWith(`${path}/`)
}

export function Frame() {
  const { pathname, key } = useLocation()
  const client = useQueryClient()
  // A page change asks for the freshness again when its answer is older than its staleTime (api/freshness.ts):
  // a state that started while the pages were open shows, without a poll while nothing is pending.
  useEffect(() => {
    // cancelRefetch false: a call already under way (the first one, as the page starts) is the answer.
    void client.refetchQueries({ queryKey: FRESHNESS, stale: true }, { cancelRefetch: false })
  }, [client, pathname])
  // Before the page's own effects: a page that says its title itself (useTitle) has the last word.
  useLayoutEffect(() => {
    document.title = titleOf(pathname)
  }, [pathname])
  useLayoutEffect(() => land(), [key])
  const sidebar = (
    <Sidebar>
      <SidebarHeader>
        <SidebarLabel className="px-2 text-base font-semibold text-zinc-950 dark:text-white">Trailden</SidebarLabel>
      </SidebarHeader>
      <SidebarBody>
        <SidebarSection>
          {PAGES.map(({ path, label }) => {
            const Icon = ICONS[path]
            return (
              <SidebarItem key={path} href={path} current={isCurrent(path, pathname)}>
                <Icon data-slot="icon" />
                <SidebarLabel>{label}</SidebarLabel>
              </SidebarItem>
            )
          })}
        </SidebarSection>
        <SidebarSpacer />
      </SidebarBody>
      <SidebarFooter>
        <SidebarSection>
          <SidebarItem href="/status">
            <ServerStackIcon data-slot="icon" />
            <SidebarLabel>Status</SidebarLabel>
          </SidebarItem>
        </SidebarSection>
      </SidebarFooter>
    </Sidebar>
  )
  const navbar = (
    <Navbar>
      <NavbarSpacer />
      <NavbarSection>
        <span className="text-sm font-semibold text-zinc-950 dark:text-white">Trailden</span>
      </NavbarSection>
    </Navbar>
  )
  return (
    <SidebarLayout navbar={navbar} sidebar={sidebar}>
      <FreshnessNotice />
      <Suspense fallback={<p className="text-sm text-zinc-500">Loading…</p>}>
        <Outlet />
      </Suspense>
    </SidebarLayout>
  )
}
