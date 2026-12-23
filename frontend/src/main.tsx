import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import '@fontsource-variable/archivo/wdth.css'
import './index.css'
import { applyUiZoom } from './uiZoom'
import App from './App.tsx'

const root = document.getElementById('root')!
applyUiZoom(root)
createRoot(root).render(
  <StrictMode>
    <App />
  </StrictMode>,
)
