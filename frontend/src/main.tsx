import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import './index.css'
import App from './App.tsx'
import AdminRoot from './admin/AdminRoot.tsx'

// Phase 4.7: /admin is a path-gated foundation shell (no router dependency).
// Every other path keeps the public chatbot exactly as before.
const isAdminRoute = window.location.pathname.startsWith('/admin')

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    {isAdminRoute ? <AdminRoot /> : <App />}
  </StrictMode>,
)
