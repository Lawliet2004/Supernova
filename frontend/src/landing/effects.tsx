import { useEffect, useRef, useState, type CSSProperties, type ReactNode } from "react";

const reduced = () =>
  typeof window !== "undefined" && window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;

/** Thin progress bar showing how far the page has been scrolled (2D). */
export function ScrollProgress() {
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    let raf = 0;
    const update = () => {
      raf = 0;
      const max = document.documentElement.scrollHeight - window.innerHeight;
      const p = max > 0 ? window.scrollY / max : 0;
      if (ref.current) ref.current.style.transform = `scaleX(${p})`;
    };
    const onScroll = () => {
      if (!raf) raf = requestAnimationFrame(update);
    };
    update();
    window.addEventListener("scroll", onScroll, { passive: true });
    return () => {
      window.removeEventListener("scroll", onScroll);
      cancelAnimationFrame(raf);
    };
  }, []);
  return <div className="scroll-progress" ref={ref} aria-hidden="true" />;
}

/** Typewriter that cycles through words (2D). Screen readers get the full list once. */
export function RotatingWords({ words }: { words: string[] }) {
  const [text, setText] = useState(words[0]);
  useEffect(() => {
    if (reduced()) return;
    // Show a word, delete it letter by letter, type the next one, pause, repeat.
    let i = 0;
    let pos = words[0].length;
    let deleting = true;
    let timer = 0;
    const tick = () => {
      if (deleting) {
        pos -= 1;
        setText(words[i].slice(0, pos));
        if (pos === 0) {
          deleting = false;
          i = (i + 1) % words.length;
        }
        timer = window.setTimeout(tick, 45);
      } else {
        pos += 1;
        setText(words[i].slice(0, pos));
        if (pos === words[i].length) {
          deleting = true;
          timer = window.setTimeout(tick, 1800);
        } else {
          timer = window.setTimeout(tick, 85);
        }
      }
    };
    timer = window.setTimeout(tick, 1800);
    return () => window.clearTimeout(timer);
  }, [words]);
  return (
    <>
      <span className="rotating" aria-hidden="true">
        {text}
        <span className="caret" />
      </span>
      <span className="sr-only">{words.join(", ")}</span>
    </>
  );
}

/** Card that tilts in 3D toward the pointer, with a moving glare highlight. */
export function TiltCard({ children, className = "", style }: { children: ReactNode; className?: string; style?: CSSProperties }) {
  const ref = useRef<HTMLElement>(null);
  useEffect(() => {
    const el = ref.current;
    if (!el || reduced() || !window.matchMedia?.("(pointer: fine)").matches) return;
    let raf = 0;
    const onMove = (e: PointerEvent) => {
      const r = el.getBoundingClientRect();
      const x = (e.clientX - r.left) / r.width;
      const y = (e.clientY - r.top) / r.height;
      cancelAnimationFrame(raf);
      raf = requestAnimationFrame(() => {
        el.style.setProperty("--rx", `${(0.5 - y) * 10}deg`);
        el.style.setProperty("--ry", `${(x - 0.5) * 12}deg`);
        el.style.setProperty("--gx", `${x * 100}%`);
        el.style.setProperty("--gy", `${y * 100}%`);
        el.classList.add("tilting");
      });
    };
    const onLeave = () => {
      cancelAnimationFrame(raf);
      el.style.setProperty("--rx", "0deg");
      el.style.setProperty("--ry", "0deg");
      el.classList.remove("tilting");
    };
    el.addEventListener("pointermove", onMove);
    el.addEventListener("pointerleave", onLeave);
    return () => {
      el.removeEventListener("pointermove", onMove);
      el.removeEventListener("pointerleave", onLeave);
      cancelAnimationFrame(raf);
    };
  }, []);
  return (
    <article ref={ref} className={`tilt ${className}`} style={style} data-reveal>
      <div className="tilt-inner">{children}</div>
      <span className="glare" aria-hidden="true" />
    </article>
  );
}

/** Animated SVG pipeline: data packets travel between stages (2D, SMIL). */
export function VoicePipeline() {
  const [animate, setAnimate] = useState(false);
  useEffect(() => setAnimate(!reduced()), []);
  const stages = [
    { x: 60, label: "You speak", sub: "any language" },
    { x: 230, label: "Transcribe", sub: "speech → text" },
    { x: 400, label: "LangGraph agent", sub: "plans steps" },
    { x: 570, label: "Tools", sub: "validated" },
    { x: 740, label: "Answer", sub: "text + voice" },
  ];
  const path = "M60 90 C140 30, 150 150, 230 90 S320 30, 400 90 S490 150, 570 90 S660 30, 740 90";
  return (
    <figure className="pipeline" data-reveal>
      <svg viewBox="0 0 800 180" role="img" aria-labelledby="pipe-title">
        <title id="pipe-title">Voice request flow: you speak, it is transcribed, the agent plans, tools run, and the answer comes back as text and voice.</title>
        <path id="pipe-path" d={path} className="pipe-track" />
        <path d={path} className="pipe-glow" />
        {animate &&
          [0, 1, 2, 3].map((i) => (
            <circle key={i} r="5" className="packet">
              <animateMotion dur="4s" repeatCount="indefinite" begin={`${i}s`}>
                <mpath href="#pipe-path" />
              </animateMotion>
            </circle>
          ))}
        {stages.map((s) => (
          <g key={s.label} className="stage">
            <circle cx={s.x} cy="90" r="18" />
            <circle cx={s.x} cy="90" r="18" className="ring" />
            <text x={s.x} y="138" textAnchor="middle" className="st-label">
              {s.label}
            </text>
            <text x={s.x} y="156" textAnchor="middle" className="st-sub">
              {s.sub}
            </text>
          </g>
        ))}
      </svg>
    </figure>
  );
}

/** 3D card that flips on hover, focus or tap. */
export function FlipCard({ front, back, icon }: { front: string; back: ReactNode; icon: ReactNode }) {
  const [flipped, setFlipped] = useState(false);
  return (
    <div className={`flip ${flipped ? "flipped" : ""}`} data-reveal>
      <button className="flip-inner" onClick={() => setFlipped((f) => !f)} aria-pressed={flipped} aria-label={`${front}: show ${flipped ? "summary" : "details"}`}>
        <span className="flip-face front">
          <span className="flip-icon" aria-hidden="true">
            {icon}
          </span>
          <span className="flip-title">{front}</span>
          <span className="flip-hint small">Hover or tap</span>
        </span>
        <span className="flip-face back">{back}</span>
      </button>
    </div>
  );
}

/** Isometric CSS-3D stack of the architecture's layers; separates when revealed. */
export function ArchitectureStack() {
  const layers = [
    { name: "Voice & web interface", detail: "React · streaming SSE · push-to-talk" },
    { name: "LangGraph agent", detail: "plans, calls tools, streams answers" },
    { name: "Guardrails", detail: "validation · budgets · rate limits · audit" },
    { name: "Tools & data", detail: "43 tools · your database · your keys" },
  ];
  return (
    <div className="arch" data-reveal>
      <div className="arch-scene" aria-hidden="true">
        {layers.map((l, i) => (
          <div key={l.name} className={`arch-layer l${i}`} style={{ ["--i" as string]: i } as CSSProperties}>
            <span>{l.name}</span>
          </div>
        ))}
      </div>
      <ol className="arch-legend">
        {layers.map((l, i) => (
          <li key={l.name}>
            <span className={`arch-dot l${i}`} aria-hidden="true" />
            <div>
              <strong>{l.name}</strong>
              <p className="muted small">{l.detail}</p>
            </div>
          </li>
        ))}
      </ol>
    </div>
  );
}
