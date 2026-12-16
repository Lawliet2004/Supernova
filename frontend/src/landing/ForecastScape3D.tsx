import { useEffect, useRef, useState } from "react";
import { canUseWebGL } from "./Hero3D";

const reducedMotion = () => window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;

const COLS = 30; // time
const ROWS = 9; // product lines
const HIST = 19; // columns that are history; the rest is forecast

/** Height of product line z at time x (deterministic, so it reads like real data). */
function baseHeight(x: number, z: number) {
  const amp = 0.25 + (z % 3) * 0.12;
  const trend = 0.035 + ((z * 7) % 5) * 0.012;
  return 0.35 + trend * x + amp * (1 + Math.sin(x * 0.52 + z * 0.9)) + (z === 4 ? 0.35 : 0);
}

/**
 * A 3D "forecast landscape": one bar per product line per period. History bars are solid
 * blue; forecast bars are green and breathe within their prediction interval. A glowing
 * ridge line traces the total, and a translucent "today" plane separates past from future.
 */
export function ForecastScape3D() {
  const mountRef = useRef<HTMLDivElement>(null);
  const [mode, setMode] = useState<"idle" | "webgl" | "fallback">("idle");

  useEffect(() => {
    const mount = mountRef.current;
    if (!mount) return;
    if (!canUseWebGL()) {
      setMode("fallback");
      return;
    }
    let disposed = false;
    let cleanup = () => {};
    const gate = new IntersectionObserver(
      ([entry]) => {
        if (!entry.isIntersecting) return;
        gate.disconnect();
        void import("three").then((THREE) => {
          if (disposed) return;
          let renderer: InstanceType<typeof THREE.WebGLRenderer>;
          try {
            renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true, powerPreference: "low-power" });
          } catch {
            setMode("fallback");
            return;
          }
          renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
          mount.appendChild(renderer.domElement);
          renderer.domElement.setAttribute("aria-hidden", "true");
          const scene = new THREE.Scene();
          const camera = new THREE.PerspectiveCamera(38, 1, 0.1, 200);
          const disposables: { dispose(): void }[] = [];
          const track = <T extends { dispose(): void }>(x: T) => (disposables.push(x), x);

          scene.add(new THREE.AmbientLight(0xffffff, 0.55));
          const sun = new THREE.DirectionalLight(0xffffff, 1.3);
          sun.position.set(-6, 12, 8);
          scene.add(sun);
          const rim = new THREE.DirectionalLight(0x6da7ec, 0.6);
          rim.position.set(8, 4, -10);
          scene.add(rim);

          const world = new THREE.Group();
          scene.add(world);
          const gap = 0.62;
          const ox = ((COLS - 1) * gap) / 2;
          const oz = ((ROWS - 1) * gap) / 2;

          // Instanced bars
          const geo = track(new THREE.BoxGeometry(0.48, 1, 0.48));
          geo.translate(0, 0.5, 0);
          const mat = track(new THREE.MeshStandardMaterial({ roughness: 0.45, metalness: 0.15, transparent: true, opacity: 0.95 }));
          const bars = new THREE.InstancedMesh(geo, mat, COLS * ROWS);
          const colHist = new THREE.Color("#2a78d6");
          const colHistHi = new THREE.Color("#9fc8ff");
          const colFc = new THREE.Color("#1baf7a");
          const colFcHi = new THREE.Color("#7ff0c4");
          const c = new THREE.Color();
          for (let x = 0; x < COLS; x++) {
            for (let z = 0; z < ROWS; z++) {
              const k = x * ROWS + z;
              const h = baseHeight(x, z) / 2.6;
              if (x < HIST) c.copy(colHist).lerp(colHistHi, Math.min(1, h));
              else c.copy(colFc).lerp(colFcHi, Math.min(1, h * 0.8));
              bars.setColorAt(k, c);
            }
          }
          world.add(bars);

          // Floor grid + "today" plane
          const grid = new THREE.GridHelper(COLS * gap + 2, COLS + 2, 0x3b4660, 0x232836);
          (grid.material as InstanceType<typeof THREE.Material>).transparent = true;
          (grid.material as InstanceType<typeof THREE.Material>).opacity = 0.5;
          disposables.push(grid.geometry, grid.material as InstanceType<typeof THREE.Material>);
          world.add(grid);
          const today = new THREE.Mesh(
            track(new THREE.PlaneGeometry(ROWS * gap + 1.2, 4.2)),
            track(new THREE.MeshBasicMaterial({ color: "#9fc8ff", transparent: true, opacity: 0.08, side: THREE.DoubleSide, depthWrite: false })),
          );
          today.rotation.y = Math.PI / 2;
          today.position.set((HIST - 0.5) * gap - ox, 2.1, 0);
          world.add(today);
          const todayEdge = new THREE.LineSegments(
            track(new THREE.EdgesGeometry(today.geometry)),
            track(new THREE.LineBasicMaterial({ color: "#9fc8ff", transparent: true, opacity: 0.45 })),
          );
          todayEdge.rotation.copy(today.rotation);
          todayEdge.position.copy(today.position);
          world.add(todayEdge);

          // Ridge line over the tallest row, plus an interval ribbon over the forecast.
          const ridgeArr = new Float32Array(COLS * 3);
          const ridgeGeo = track(new THREE.BufferGeometry());
          ridgeGeo.setAttribute("position", new THREE.BufferAttribute(ridgeArr, 3));
          const ridge = new THREE.Line(ridgeGeo, track(new THREE.LineBasicMaterial({ color: "#ffffff", transparent: true, opacity: 0.85 })));
          world.add(ridge);
          const ribbonCount = COLS - HIST + 1;
          const ribbonArr = new Float32Array(ribbonCount * 2 * 3);
          const ribbonGeo = track(new THREE.BufferGeometry());
          ribbonGeo.setAttribute("position", new THREE.BufferAttribute(ribbonArr, 3));
          const idx: number[] = [];
          for (let i = 0; i < ribbonCount - 1; i++) idx.push(i * 2, i * 2 + 1, i * 2 + 2, i * 2 + 1, i * 2 + 3, i * 2 + 2);
          ribbonGeo.setIndex(idx);
          const ribbon = new THREE.Mesh(
            ribbonGeo,
            track(new THREE.MeshBasicMaterial({ color: "#1baf7a", transparent: true, opacity: 0.22, side: THREE.DoubleSide, depthWrite: false })),
          );
          world.add(ribbon);

          // Sparkles rising from the forecast zone
          const sparkN = 140;
          const sparkArr = new Float32Array(sparkN * 3);
          const sparkSeed = Array.from({ length: sparkN }, (_, i) => ((i * 2654435761) % 1000) / 1000);
          const sparkGeo = track(new THREE.BufferGeometry());
          sparkGeo.setAttribute("position", new THREE.BufferAttribute(sparkArr, 3));
          world.add(
            new THREE.Points(
              sparkGeo,
              track(new THREE.PointsMaterial({ color: "#7ff0c4", size: 0.06, transparent: true, opacity: 0.8, depthWrite: false, blending: THREE.AdditiveBlending })),
            ),
          );

          const resize = () => {
            const w = mount.clientWidth || 1;
            const h = mount.clientHeight || 1;
            renderer.setSize(w, h, false);
            camera.aspect = w / h;
            camera.updateProjectionMatrix();
          };
          resize();
          const ro = new ResizeObserver(resize);
          ro.observe(mount);
          const pointer = { x: 0, y: 0 };
          const onPointer = (e: PointerEvent) => {
            const r = mount.getBoundingClientRect();
            pointer.x = ((e.clientX - r.left) / r.width - 0.5) * 2;
            pointer.y = ((e.clientY - r.top) / r.height - 0.5) * 2;
          };
          mount.addEventListener("pointermove", onPointer);

          const target = new THREE.Vector3(0, 1.4, 0);
          const m4 = new THREE.Matrix4();
          const pos = new THREE.Vector3();
          const quat = new THREE.Quaternion();
          const scl = new THREE.Vector3();
          const clock = new THREE.Clock();
          const reduced = reducedMotion();
          let raf = 0;
          const frame = () => {
            const t = reduced ? 10 : clock.getElapsedTime();
            for (let x = 0; x < COLS; x++) {
              // Build-in wave: bars rise from left to right on first view.
              const grow = Math.min(1, Math.max(0, (t * 1.6 - x * 0.06) / 1.2));
              const ease = 1 - Math.pow(1 - grow, 3);
              const future = x >= HIST ? (x - HIST + 1) / (COLS - HIST) : 0;
              let ridgeH = 0;
              for (let z = 0; z < ROWS; z++) {
                const k = x * ROWS + z;
                const breathe = future ? Math.sin(t * 1.4 + x * 0.6 + z * 0.8) * 0.35 * future : 0;
                const h = Math.max(0.04, (baseHeight(x, z) + breathe) * ease);
                pos.set(x * gap - ox, 0, z * gap - oz);
                scl.set(1, h, 1);
                m4.compose(pos, quat, scl);
                bars.setMatrixAt(k, m4);
                if (z === 4) ridgeH = h;
              }
              ridgeArr.set([x * gap - ox, ridgeH + 0.08, 0], x * 3);
              if (x >= HIST - 1) {
                const i = x - (HIST - 1);
                const spread = 0.12 + 0.55 * future;
                const base = baseHeight(x, 4) * ease;
                ribbonArr.set([x * gap - ox, base - spread, 0, x * gap - ox, base + spread, 0], i * 6);
              }
            }
            bars.instanceMatrix.needsUpdate = true;
            ridgeGeo.attributes.position.needsUpdate = true;
            ribbonGeo.attributes.position.needsUpdate = true;
            ribbonGeo.computeBoundingSphere();
            for (let i = 0; i < sparkN; i++) {
              const s = sparkSeed[i];
              const life = (t * 0.25 + s) % 1;
              const x = HIST + s * (COLS - HIST);
              sparkArr.set([x * gap - ox, 0.5 + life * 4, ((s * 97) % 1) * ROWS * gap - oz], i * 3);
            }
            sparkGeo.attributes.position.needsUpdate = true;
            const orbit = reduced ? 0.5 : 0.5 + Math.sin(t * 0.12) * 0.35;
            camera.position.set(Math.sin(orbit) * 21 + pointer.x * 1.2, 10.5 - pointer.y * 1.2, Math.cos(orbit) * 21);
            camera.lookAt(target);
            renderer.render(scene, camera);
          };
          const loop = () => {
            frame();
            raf = requestAnimationFrame(loop);
          };
          const start = () => {
            if (!raf && !reduced && !document.hidden) raf = requestAnimationFrame(loop);
          };
          const stop = () => {
            cancelAnimationFrame(raf);
            raf = 0;
          };
          const vis = new IntersectionObserver(([en]) => (en.isIntersecting ? start() : stop()));
          vis.observe(mount);
          const onVis = () => (document.hidden ? stop() : start());
          document.addEventListener("visibilitychange", onVis);
          frame();
          start();
          setMode("webgl");

          cleanup = () => {
            stop();
            vis.disconnect();
            ro.disconnect();
            document.removeEventListener("visibilitychange", onVis);
            mount.removeEventListener("pointermove", onPointer);
            bars.dispose();
            disposables.forEach((d) => d.dispose());
            renderer.dispose();
            renderer.domElement.remove();
          };
        });
      },
      { rootMargin: "300px" },
    );
    gate.observe(mount);
    return () => {
      disposed = true;
      gate.disconnect();
      cleanup();
    };
  }, []);

  return (
    <div className={`scape3d ${mode}`} ref={mountRef}>
      {mode === "webgl" && (
        <div className="scape-legend" aria-hidden="true">
          <span className="hist">History</span>
          <span className="fc">Forecast ± interval</span>
        </div>
      )}
      {mode === "fallback" && (
        <div className="scape-fallback" aria-hidden="true">
          {Array.from({ length: COLS }, (_, x) => (
            <span key={x} className={x >= HIST ? "fc" : ""} style={{ height: `${(baseHeight(x, 4) / 3.4) * 100}%`, animationDelay: `${x * 40}ms` }} />
          ))}
        </div>
      )}
    </div>
  );
}
