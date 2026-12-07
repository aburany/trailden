// Runs first: main.tsx imports it before the app, so the reload guards are in place (and ?reloaded=1 is out of
// the address) before the router reads the address and before any page file is asked for.
import { installReloadGuards } from './api/client'

installReloadGuards()
