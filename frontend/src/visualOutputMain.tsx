import { createRoot } from 'react-dom/client'
import { SceneOutput } from './SceneOutput'
import './styles.css'

const params = new URLSearchParams(window.location.search)
const ids = params.getAll('newsrs_visual_scene')
const current = params.getAll('now_playing')
createRoot(document.getElementById('root')!).render(
  <SceneOutput id={ids.length === 1 ? ids[0] : ''} showCurrent={current.length === 1 && current[0] === '1'} />,
)
