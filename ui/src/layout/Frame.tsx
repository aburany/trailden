// The app frame: Catalyst's sidebar layout. The status page is a server page (a plain link, no script), so it
// still works when a release ships a broken bundle.
import {
  CalendarDaysIcon,
  ChartBarIcon,
  Cog6ToothIcon,
  HomeIcon,
  MapIcon,
  QueueListIcon,
  ServerStackIcon,
  TrophyIcon,
} from '@heroicons/react/20/solid'
import { Suspense } from 'react'
import { Outlet, useLocation } from 'react-router'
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
import { PAGES } from './nav'

const ICONS: Record<string, typeof HomeIcon> = {
  '/': HomeIcon,
  '/workouts': QueueListIcon,
  '/calendar': CalendarDaysIcon,
  '/fitness': ChartBarIcon,
  '/records': TrophyIcon,
  '/heatmap': MapIcon,
  '/settings': Cog6ToothIcon,
}

function isCurrent(path: string, current: string): boolean {
  return path === '/' ? current === '/' : current === path || current.startsWith(`${path}/`)
}

export function Frame() {
  const { pathname } = useLocation()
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
      <Suspense fallback={<p className="text-sm text-zinc-500">Loading…</p>}>
        <Outlet />
      </Suspense>
    </SidebarLayout>
  )
}
