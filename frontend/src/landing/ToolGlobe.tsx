import { useEffect, useRef, useState } from "react";
import { canUseWebGL } from "./Hero3D";

export interface ToolCluster {
  label: string;
  tools: string[];
}

const reducedMotion = () => window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;

/** Evenly spread points on a sphere (Fibonacci lattice). */
function fibonacci(n: number, r: number): [number, number, number][] {
  const pts: [number, number, number][] = [];
  const golden = Math.PI * (3 - Math.sqrt(5));
  for (let i = 0; i < n; i++) {
    const y = 1 - (i / Math.max(n - 1, 1)) * 2;
    const rad = Math.sqrt(1 - y * y);
    const th = golden * i;
    pts.push([Math.cos(th) * rad * r, y * r, Math.sin(th) * rad * r]);
  }
  return pts;
}

/**
 * Interactive 3D constellation: one hub per tool category, tool nodes orbiting their hub,
 * all linked to a glowing core. Drag to rotate. Category labels are HTML elements projected
 * from 3D every frame, so they stay crisp and readable by screen readers.
 */
export function ToolGlobe({ clusters }: { clusters: ToolCluster[] }) {
  const mountRef = useRef<HTMLDivElement>(null);
  const labelRefs = useRef<(HTMLSpanElement | null)[]>([]);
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

    // Only download three.js once the section is close to the viewport.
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
          const camera = new THREE.PerspectiveCamera(45, 1, 0.1, 100);
          camera.position.set(0, 0, 9);
          const world = new THREE.Group();
          scene.add(world);

          const disposables: { dispose(): void }[] = [];
          const track = <T extends { dispose(): void }>(x: T) => (disposables.push(x), x);

          // Core
          const core = new THREE.Mesh(
            track(new THREE.IcosahedronGeometry(0.55, 3)),
            track(new THREE.MeshBasicMaterial({ color: "#3987e5", wireframe: true, transparent: true, opacity: 0.55 })),
          );
          world.add(core);
          const glow = new THREE.Mesh(
            track(new THREE.SphereGeometry(0.42, 32, 32)),
            track(new THREE.MeshBasicMaterial({ color: "#1baf7a", transparent: true, opacity: 0.35 })),
          );
          world.add(glow);

          const hubPos = fibonacci(clusters.length, 2.6);
          const hubGeo = track(new THREE.SphereGeometry(0.16, 24, 24));
          const toolGeo = track(new THREE.SphereGeometry(0.075, 16, 16));
          const hubMat = track(new THREE.MeshBasicMaterial({ color: "#9fc8ff" }));
          const toolMat = track(new THREE.MeshBasicMaterial({ color: "#6da7ec" }));
          const linePts: number[] = [];
          const hubs: InstanceType<typeof THREE.Object3D>[] = [];
          const orbiters: { mesh: InstanceType<typeof THREE.Mesh>; hub: [number, number, number]; phase: number; speed: number; radius: number; tilt: number }[] = [];

          clusters.forEach((c, ci) => {
            const [hx, hy, hz] = hubPos[ci];
            const hub = new THREE.Mesh(hubGeo, hubMat);
            hub.position.set(hx, hy, hz);
            world.add(hub);
            hubs.push(hub);
            linePts.push(0, 0, 0, hx, hy, hz);
            c.tools.forEach((_, ti) => {
              const m = new THREE.Mesh(toolGeo, toolMat);
              world.add(m);
              orbiters.push({ mesh: m, hub: hubPos[ci], phase: (ti / c.tools.length) * Math.PI * 2, speed: 0.35 + (ti % 3) * 0.08, radius: 0.55 + (ti % 2) * 0.18, tilt: ci * 0.7 });
            });
          });
          const lineGeo = track(new THREE.BufferGeometry());
          lineGeo.setAttribute("position", new THREE.Float32BufferAttribute(linePts, 3));
          world.add(new THREE.LineSegments(lineGeo, track(new THREE.LineBasicMaterial({ color: "#86b6ef", transparent: true, opacity: 0.35 }))));

          // Spokes hub -> tool, updated every frame
          const spokeArr = new Float32Array(orbiters.length * 6);
          const spokeGeo = track(new THREE.BufferGeometry());
          spokeGeo.setAttribute("position", new THREE.BufferAttribute(spokeArr, 3));
          world.add(new THREE.LineSegments(spokeGeo, track(new THREE.LineBasicMaterial({ color: "#6da7ec", transparent: true, opacity: 0.25 }))));

          // Starfield
          const starArr = new Float32Array(900 * 3);
          for (let i = 0; i < starArr.length; i++) starArr[i] = (Math.random() - 0.5) * 30;
          const starGeo = track(new THREE.BufferGeometry());
          starGeo.setAttribute("position", new THREE.BufferAttribute(starArr, 3));
          scene.add(new THREE.Points(starGeo, track(new THREE.PointsMaterial({ color: "#9ec5f4", size: 0.03, transparent: true, opacity: 0.6 }))));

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

          // Drag to rotate, with inertia
          let dragging = false;
          let lastX = 0;
          let lastY = 0;
          let velX = 0.0025;
          let velY = 0;
          const down = (e: PointerEvent) => {
            dragging = true;
            lastX = e.clientX;
            lastY = e.clientY;
            mount.setPointerCapture(e.pointerId);
          };
          const move = (e: PointerEvent) => {
            if (!dragging) return;
            velX = (e.clientX - lastX) * 0.005;
            velY = (e.clientY - lastY) * 0.005;
            lastX = e.clientX;
            lastY = e.clientY;
          };
          const up = () => (dragging = false);
          mount.addEventListener("pointerdown", down);
          mount.addEventListener("pointermove", move);
          mount.addEventListener("pointerup", up);
          mount.addEventListener("pointercancel", up);

          const v = new THREE.Vector3();
          const clock = new THREE.Clock();
          let raf = 0;
          const frame = () => {
            const t = clock.getElapsedTime();
            world.rotation.y += velX;
            world.rotation.x = Math.max(-0.8, Math.min(0.8, world.rotation.x + velY));
            if (!dragging) {
              velX += (0.0025 - velX) * 0.02;
              velY *= 0.92;
            }
            core.rotation.y = t * 0.4;
            glow.scale.setScalar(1 + Math.sin(t * 2.2) * 0.08);
            orbiters.forEach((o, i) => {
              const a = o.phase + t * o.speed;
              const x = o.hub[0] + Math.cos(a) * o.radius;
              const y = o.hub[1] + Math.sin(a) * o.radius * Math.cos(o.tilt);
              const z = o.hub[2] + Math.sin(a) * o.radius * Math.sin(o.tilt);
              o.mesh.position.set(x, y, z);
              spokeArr.set([o.hub[0], o.hub[1], o.hub[2], x, y, z], i * 6);
            });
            spokeGeo.attributes.position.needsUpdate = true;
            renderer.render(scene, camera);
            // Project hub labels into 2D.
            const w = mount.clientWidth;
            const h = mount.clientHeight;
            hubs.forEach((hub, i) => {
              const el = labelRefs.current[i];
              if (!el) return;
              hub.getWorldPosition(v);
              const depth = v.z;
              v.project(camera);
              el.style.transform = `translate(-50%, -140%) translate(${((v.x + 1) / 2) * w}px, ${((1 - v.y) / 2) * h}px)`;
              el.style.opacity = String(Math.max(0.25, Math.min(1, (depth + 3) / 5)));
            });
          };
          const loop = () => {
            frame();
            raf = requestAnimationFrame(loop);
          };
          const reduced = reducedMotion();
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
            mount.removeEventListener("pointerdown", down);
            mount.removeEventListener("pointermove", move);
            mount.removeEventListener("pointerup", up);
            mount.removeEventListener("pointercancel", up);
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
  }, [clusters]);

  return (
    <div className={`tool-globe ${mode}`} ref={mountRef} title="Drag to rotate">
      {mode === "webgl" &&
        clusters.map((c, i) => (
          <span key={c.label} ref={(el) => void (labelRefs.current[i] = el)} className="globe-label">
            {c.label} · {c.tools.length}
          </span>
        ))}
      {mode === "fallback" && (
        <div className="globe-fallback" aria-hidden="true">
          {clusters.map((c, i) => (
            <span key={c.label} style={{ transform: `rotate(${(i / clusters.length) * 360}deg) translateY(-110px) rotate(-${(i / clusters.length) * 360}deg)` }}>
              {c.label}
            </span>
          ))}
        </div>
      )}
    </div>
  );
}
