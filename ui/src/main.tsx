import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { App } from './App'
import { installReloadGuards } from './api/client'
import './app.css'

installReloadGuards()

const root = document.getElementById('root')
if (root === null) throw new Error('no #root in the shell')
createRoot(root).render(
  <StrictMode>
    <App />
  </StrictMode>
)
