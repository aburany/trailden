/**
 * Adapted to React Router (the kit's version is a plain `<a>` placeholder; see NOTICE.md): a path of the app is
 * a client route (React Router's Link), a server page (`/status`) or another site is a plain link.
 */

import * as Headless from '@headlessui/react'
import React, { forwardRef } from 'react'
import { Link as RouterLink } from 'react-router'
import { isServerPath } from '../serverPaths'

export const Link = forwardRef(function Link(
  { href, ...props }: { href: string } & React.ComponentPropsWithoutRef<'a'>,
  ref: React.ForwardedRef<HTMLAnchorElement>
) {
  return (
    <Headless.DataInteractive>
      {isServerPath(href) ? <a href={href} {...props} ref={ref} /> : <RouterLink to={href} {...props} ref={ref} />}
    </Headless.DataInteractive>
  )
})
