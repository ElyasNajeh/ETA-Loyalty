import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { createBrowserRouter } from 'react-router'
import { SessionApp } from './app/session-app'
import { routes } from './app/router'
import { AuthProvider } from './features/auth/provider'
import './styles/theme.css'

const root = document.getElementById('root')
if (!root) throw new Error('Application root element is missing')
const router = createBrowserRouter(routes)

createRoot(root).render(
  <StrictMode>
    <AuthProvider>
      <SessionApp router={router} />
    </AuthProvider>
  </StrictMode>,
)
