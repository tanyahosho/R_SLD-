import { useEffect, useRef } from 'react'

/*
 * Linked particles behind the whole landing page (a fixed layer): particles spawn at the pointer, drift on a turbulence field and
 * each one is wired to its two nearest neighbours, like a network of feeders. Adapted from the three.js example
 * "webgpu_tsl_vfx_linkedparticles" (MIT, based on work by Christophe Choffel).
 *
 * Matched to the drafting desk theme: colours come from --accent (drafting blue) and --copper, the canvas is
 * transparent over the desk, and on a light desk the particles are drawn as ink (normal blending, no glow).
 * On a dark desk they glow (additive blending + bloom), as in the original.
 *
 * Needs WebGPU (each particle reads every other particle in a compute shader). Without it, or with reduced
 * motion, nothing is drawn and the hero stays as it is. three.js is loaded only when the landing page opens.
 */

const NB_PARTICLES = 2 ** 11

function cssColor(el: Element, name: string, fallback: string) {
  return getComputedStyle(el).getPropertyValue(name).trim() || fallback
}

export function LinkedParticles() {
  const hostRef = useRef<HTMLDivElement>(null)

  useEffect(() => {
    const host = hostRef.current
    if (!host) return
    if (!('gpu' in navigator)) return
    if (window.matchMedia('(prefers-reduced-motion: reduce)').matches) return

    let disposed = false
    let cleanup = () => {}

    ;(async () => {
      const THREE = await import('three/webgpu')
      const T = await import('three/tsl')
      const { bloom } = await import('three/addons/tsl/display/BloomNode.js')
      if (disposed) return

      const {
        atan, cos, float, max, min, mix, PI, TWO_PI, sin, vec2, vec3, Fn, hash, If, instanceIndex, Loop,
        mx_fractal_noise_float, mx_fractal_noise_vec3, pass, pcurve, storage, deltaTime, time, uv, uniform, step,
      } = T

      const dark = window.matchMedia('(prefers-color-scheme: dark)').matches
      const themeEl = host.closest('.ld') ?? document.documentElement
      const blue = new THREE.Color(cssColor(themeEl, '--accent', dark ? '#6ea3ea' : '#1f5faf'))
      const copper = new THREE.Color(cssColor(themeEl, '--copper', '#b4682b'))

      const renderer = new THREE.WebGPURenderer({ antialias: true, alpha: true })
      try {
        await renderer.init()
      } catch {
        return
      }
      // the WebGL fallback cannot run the neighbour search: leave the hero as it is
      const backend = (renderer as unknown as { backend: { isWebGPUBackend?: boolean } }).backend
      if (disposed || !backend.isWebGPUBackend) {
        renderer.dispose()
        return
      }

      renderer.setClearColor(0x000000, 0)
      renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2))
      renderer.toneMapping = THREE.NoToneMapping
      const canvas = renderer.domElement
      canvas.className = 'ld-fx-canvas'
      host.appendChild(canvas)

      const camera = new THREE.PerspectiveCamera(60, 1, 0.1, 200)
      camera.position.set(0, 0, 10)
      const scene = new THREE.Scene()

      // ------------------------------------------------------------ parameters
      const timeScale = uniform(1.0)
      const particleLifetime = uniform(0.5)
      const particleSize = uniform(dark ? 1.0 : 1.15)
      const linksWidth = uniform(dark ? 0.005 : 0.007)
      const colorOffset = uniform(0.0)
      const colorVariance = uniform(2.0)
      const blueU = uniform(blue)
      const copperU = uniform(copper)
      const spawnIndex = uniform(0)
      const nbToSpawn = uniform(4)
      const spawnPosition = uniform(new THREE.Vector3())
      const previousSpawnPosition = uniform(new THREE.Vector3())
      const turbFrequency = uniform(0.5)
      const turbAmplitude = uniform(0.5)
      const turbOctaves = uniform(2)
      const turbLacunarity = uniform(2.0)
      const turbGain = uniform(0.5)
      const turbFriction = uniform(0.01)

      // each particle sits somewhere between drafting blue and copper, slowly drifting along that line
      // eslint-disable-next-line @typescript-eslint/no-explicit-any
      const getInstanceColor = Fn(([i]: any[]) => {
        const n = mx_fractal_noise_float(i.toFloat().mul(0.1), 2, 2.0, 0.5, colorVariance)
        const k = sin(n.add(colorOffset).mul(PI)).mul(0.5).add(0.5)
        return mix(blueU, copperU, k.pow(2.2))
      })

      // ------------------------------------------------------------ particles
      const particlePositions = storage(new THREE.StorageInstancedBufferAttribute(NB_PARTICLES, 4), 'vec4', NB_PARTICLES)
      const particleVelocities = storage(new THREE.StorageInstancedBufferAttribute(NB_PARTICLES, 4), 'vec4', NB_PARTICLES)

      renderer.compute(
        Fn(() => {
          particlePositions.element(instanceIndex).xyz.assign(vec3(10000.0))
          particlePositions.element(instanceIndex).w.assign(-1.0) // life in w; < 0 means dead
        })().compute(NB_PARTICLES),
      )

      const particleMaterial = new THREE.SpriteNodeMaterial()
      particleMaterial.transparent = true
      particleMaterial.blending = dark ? THREE.AdditiveBlending : THREE.NormalBlending
      particleMaterial.depthWrite = false
      particleMaterial.positionNode = particlePositions.toAttribute()
      particleMaterial.scaleNode = vec2(particleSize)
      particleMaterial.rotationNode = atan(particleVelocities.toAttribute().y, particleVelocities.toAttribute().x)
      particleMaterial.colorNode = Fn(() => {
        if (!dark) return getInstanceColor(instanceIndex)
        const life = particlePositions.toAttribute().w
        const modLife = pcurve(life.oneMinus(), 8.0, 1.0)
        const pulse = pcurve(
          sin(hash(instanceIndex).mul(TWO_PI).add(time.mul(0.5).mul(TWO_PI))).mul(0.5).add(0.5),
          0.25,
          0.25,
        ).mul(10.0).add(1.0)
        return getInstanceColor(instanceIndex).mul(pulse.mul(modLife))
      })()
      particleMaterial.opacityNode = Fn(() => {
        const circle = step(uv().xy.sub(0.5).length(), 0.5)
        return circle.mul(particlePositions.toAttribute().w)
      })()

      const particleMesh = new THREE.InstancedMesh(new THREE.PlaneGeometry(0.05, 0.05), particleMaterial, NB_PARTICLES)
      particleMesh.frustumCulled = false
      scene.add(particleMesh)

      // ------------------------------------------------------------ links: two quads per particle
      const linksIndices: number[] = []
      for (let i = 0; i < NB_PARTICLES; i++) {
        for (let j = 0; j < 2; j++) {
          const o = i * 8 + j * 4
          linksIndices.push(o, o + 1, o + 2, o, o + 2, o + 3)
        }
      }
      const linksVerticesSBA = new THREE.StorageBufferAttribute(NB_PARTICLES * 8, 4)
      const linksColorsSBA = new THREE.StorageBufferAttribute(NB_PARTICLES * 8, 4)
      const linksGeom = new THREE.BufferGeometry()
      linksGeom.setAttribute('position', linksVerticesSBA)
      linksGeom.setAttribute('color', linksColorsSBA)
      linksGeom.setIndex(linksIndices)

      const linksMaterial = new THREE.MeshBasicNodeMaterial()
      linksMaterial.vertexColors = true
      linksMaterial.side = THREE.DoubleSide
      linksMaterial.transparent = true
      linksMaterial.depthWrite = false
      linksMaterial.depthTest = false
      linksMaterial.blending = dark ? THREE.AdditiveBlending : THREE.NormalBlending
      linksMaterial.opacityNode = storage(linksColorsSBA, 'vec4', NB_PARTICLES * 8).toAttribute().w.mul(dark ? 1.0 : 0.75)

      const linksMesh = new THREE.Mesh(linksGeom, linksMaterial)
      linksMesh.frustumCulled = false
      scene.add(linksMesh)

      // ------------------------------------------------------------ compute
      const updateParticles = Fn(() => {
        const position = particlePositions.element(instanceIndex).xyz
        const life = particlePositions.element(instanceIndex).w
        const velocity = particleVelocities.element(instanceIndex).xyz
        const dt = deltaTime.mul(0.1).mul(timeScale)

        If(life.greaterThan(0.0), () => {
          const localVel = mx_fractal_noise_vec3(position.mul(turbFrequency), turbOctaves, turbLacunarity, turbGain, turbAmplitude).mul(life.add(0.01))
          velocity.addAssign(localVel)
          velocity.mulAssign(turbFriction.oneMinus())
          position.addAssign(velocity.mul(dt))
          life.subAssign(dt.mul(particleLifetime.reciprocal()))

          // the two nearest living particles
          const closestDist1 = float(10000.0).toVar()
          const closestPos1 = vec3(0.0).toVar()
          const closestLife1 = float(0.0).toVar()
          const closestDist2 = float(10000.0).toVar()
          const closestPos2 = vec3(0.0).toVar()
          const closestLife2 = float(0.0).toVar()

          Loop(NB_PARTICLES, ({ i }) => {
            const other = particlePositions.element(i)
            If(i.notEqual(instanceIndex).and(other.w.greaterThan(0.0)), () => {
              const dist = position.sub(other.xyz).lengthSq()
              const moreThanZero = dist.greaterThan(0.0)
              If(dist.lessThan(closestDist1).and(moreThanZero), () => {
                closestDist1.assign(dist)
                closestPos1.assign(other.xyz)
                closestLife1.assign(other.w)
              }).ElseIf(dist.lessThan(closestDist2).and(moreThanZero), () => {
                closestDist2.assign(dist)
                closestPos2.assign(other.xyz)
                closestLife2.assign(other.w)
              })
            })
          })

          const linksPositions = storage(linksVerticesSBA, 'vec4', NB_PARTICLES * 8)
          const linksColors = storage(linksColorsSBA, 'vec4', NB_PARTICLES * 8)
          const first = instanceIndex.mul(8)
          const second = first.add(4)
          const quad = (base: typeof first, to: typeof closestPos1) => {
            linksPositions.element(base).xyz.assign(position)
            linksPositions.element(base).y.addAssign(linksWidth)
            linksPositions.element(base.add(1)).xyz.assign(position)
            linksPositions.element(base.add(1)).y.addAssign(linksWidth.negate())
            linksPositions.element(base.add(2)).xyz.assign(to)
            linksPositions.element(base.add(2)).y.addAssign(linksWidth.negate())
            linksPositions.element(base.add(3)).xyz.assign(to)
            linksPositions.element(base.add(3)).y.addAssign(linksWidth)
          }
          quad(first, closestPos1)
          quad(second, closestPos2)

          const linkColor = getInstanceColor(instanceIndex)
          const l1 = max(0.0, min(closestLife1, life)).pow(0.8)
          const l2 = max(0.0, min(closestLife2, life)).pow(0.8)
          Loop(4, ({ i: k }) => {
            const i = k.toUint()
            linksColors.element(first.add(i)).xyz.assign(linkColor)
            linksColors.element(first.add(i)).w.assign(l1)
            linksColors.element(second.add(i)).xyz.assign(linkColor)
            linksColors.element(second.add(i)).w.assign(l2)
          })
        })
      })().compute(NB_PARTICLES)

      const spawnParticles = Fn(() => {
        const particleIndex = spawnIndex.add(instanceIndex).mod(NB_PARTICLES).toInt()
        const position = particlePositions.element(particleIndex).xyz
        const life = particlePositions.element(particleIndex).w
        const velocity = particleVelocities.element(particleIndex).xyz
        life.assign(1.0)

        const rTheta = hash(particleIndex).mul(TWO_PI)
        const rPhi = hash(particleIndex.add(1)).mul(PI)
        const rDir = vec3(sin(rTheta).mul(cos(rPhi)), sin(rTheta).mul(sin(rPhi)), cos(rTheta))
        const pos = mix(previousSpawnPosition, spawnPosition, instanceIndex.toFloat().div(nbToSpawn.sub(1).toFloat()).clamp())
        position.assign(pos.add(rDir.mul(0.01)))
        velocity.assign(rDir.mul(5.0))
      })().compute(nbToSpawn.value)

      // ------------------------------------------------------------ output: glow only on a dark desk
      let pipeline: InstanceType<typeof THREE.RenderPipeline> | null = null
      if (dark) {
        pipeline = new THREE.RenderPipeline(renderer)
        const sceneColor = pass(scene, camera).getTextureNode('output')
        pipeline.outputNode = sceneColor.add(bloom(sceneColor, 0.75, 0.1, 0.5))
      }

      // ------------------------------------------------------------ size, pointer, idle path
      const resize = () => {
        const { width, height } = host.getBoundingClientRect()
        if (!width || !height) return
        renderer.setSize(width, height, false)
        camera.aspect = width / height
        camera.updateProjectionMatrix()
      }
      resize()
      const ro = new ResizeObserver(resize)
      ro.observe(host)

      const ndc = new THREE.Vector2()
      const target = new THREE.Vector3()
      const plane = new THREE.Plane(new THREE.Vector3(0, 0, 1), 0)
      const raycaster = new THREE.Raycaster()
      let lastPointer = -Infinity
      let lastMoved = -Infinity
      const prevNdc = new THREE.Vector2()
      const onPointerMove = (e: PointerEvent) => {
        const r = host.getBoundingClientRect()
        if (e.clientY < r.top || e.clientY > r.bottom) return
        const x = ((e.clientX - r.left) / r.width) * 2 - 1, y = -((e.clientY - r.top) / r.height) * 2 + 1
        lastPointer = performance.now()
        // a real move (not tiny jitter) is what counts as the cursor moving
        ndc.set(x, y)
        if (Math.hypot(x - prevNdc.x, y - prevNdc.y) > 0.004) { lastMoved = lastPointer; prevNdc.set(x, y) }
      }
      window.addEventListener('pointermove', onPointerMove, { passive: true })

      // only run while the hero is on screen
      let visible = true
      const io = new IntersectionObserver(([entry]) => {
        visible = entry.isIntersecting
      })
      io.observe(host)

      const timer = new THREE.Timer()
      timer.connect(document)

      renderer.setAnimationLoop(() => {
        if (!visible) return
        timer.update()
        const t = timer.getElapsed()

        // without a moving pointer the pen wanders on its own: as soon as the cursor rests, so it never piles up a cluster
        if (performance.now() - lastMoved > 150) {
          ndc.set(Math.sin(t * 0.37) * 0.85, Math.sin(t * 0.61 + 1.2) * 0.6)
        }
        raycaster.setFromCamera(ndc, camera)
        raycaster.ray.intersectPlane(plane, target)

        renderer.compute(updateParticles)
        renderer.compute(spawnParticles)
        spawnIndex.value = (spawnIndex.value + nbToSpawn.value) % NB_PARTICLES

        previousSpawnPosition.value.copy(spawnPosition.value)
        spawnPosition.value.lerp(target, 0.1)
        colorOffset.value += timer.getDelta() * 0.25

        if (pipeline) pipeline.render()
        else renderer.render(scene, camera)
      })
      canvas.classList.add('is-on')

      cleanup = () => {
        renderer.setAnimationLoop(null)
        window.removeEventListener('pointermove', onPointerMove)
        ro.disconnect()
        io.disconnect()
        timer.dispose()
        pipeline?.dispose()
        particleMesh.geometry.dispose()
        particleMaterial.dispose()
        linksGeom.dispose()
        linksMaterial.dispose()
        renderer.dispose()
        canvas.remove()
      }
    })().catch(() => {
      /* no effect is fine: the hero works without it */
    })

    return () => {
      disposed = true
      cleanup()
    }
  }, [])

  return <div ref={hostRef} className="ld-fx" aria-hidden />
}
