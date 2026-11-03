export type SceneTextLayer = {
  content: string
  x_percent: number
  y_percent: number
  width_percent: number
  size_percent: number
  opacity_percent: number
  color: string
  background: 'none' | 'dark'
  alignment: 'left' | 'center' | 'right'
}

/** Text is rendered by React as text, never as HTML. Later layers sit above earlier layers. */
export function SceneTextLayers({ layers }: { layers: SceneTextLayer[] }) {
  return <>{layers.map((layer, index) => <div key={index} className="scene-text-layer" style={{
    left: `${layer.x_percent}%`, top: `${layer.y_percent}%`, width: `${layer.width_percent}%`,
    fontSize: `${layer.size_percent}cqw`, opacity: layer.opacity_percent / 100, color: layer.color,
    backgroundColor: layer.background === 'dark' ? 'rgb(0 0 0 / 75%)' : 'transparent', textAlign: layer.alignment,
  }}>{layer.content}</div>)}</>
}
