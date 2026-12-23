import { useEffect, useRef, useState } from 'react'
import PaperCrumple from './PaperCrumple/PaperCrumple'

/** A sample SLD sheet you can press and hold to crumple; it springs back flat on release. */
export default function CrumpleSheet({ src, alt, ratio = 1131 / 1600, seed = 7 }: { src: string; alt: string; ratio?: number; seed?: number }) {
  const boxRef = useRef<HTMLDivElement>(null)
  const [w, setW] = useState(0)
  useEffect(() => {
    const el = boxRef.current
    if (!el) return
    const ro = new ResizeObserver(([e]) => setW(Math.round(e.contentRect.width)))
    ro.observe(el)
    return () => ro.disconnect()
  }, [])
  const h = Math.round(w * ratio)
  return (
    <div ref={boxRef} className="ld-crumple" style={{ aspectRatio: `${1 / ratio}` }}>
      {w > 0 && (
        <PaperCrumple
          src={src}
          alt={alt}
          width={w}
          height={h}
          sceneHeight={h}
          paperColor="#ffffff"
          shadow={false}
          dragRadius={24}
          dragRotation={6}
          seed={seed}
          releaseBehavior="restore"
        />
      )}
    </div>
  )
}
