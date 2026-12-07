import './boot' // first: the reload guards (api/client.ts), before the app and its router start
import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { App } from './App'
import './app.css'

const root = document.getElementById('root')
if (root === null) throw new Error('no #root in the shell')
createRoot(root).render(
  <StrictMode>
    <App />
  </StrictMode>
)
