import { character, icons } from "../../icons";
import { useEffect, useRef, useState, type PointerEvent, type ReactNode } from "react";
import { timeAgo } from "../../config";
import type { Feedback } from "../../types";
import { RatingScale, Tag } from "../../ui";

export function RateButtons({ fb, onRate }: { fb: Feedback; onRate: (helpful: boolean) => void }) {
  return (
    <div className="fb-rate">
      <span>Was this helpful?</span>
      <button className={`icon-btn ${fb.student_helpful === true ? "sel" : ""}`} title="Helpful" onClick={() => onRate(true)}>{icons.helpful}</button>
      <button className={`icon-btn ${fb.student_helpful === false ? "sel" : ""}`} title="Not helpful" onClick={() => onRate(false)}>{icons.unhelpful}</button>
    </div>
  );
}

/** MAB6: the 1–5 score is the bandit reward. Students can change it; only on-demand feedback is scored. */
export function ScoreScale({ fb, onScore }: { fb: Feedback; onScore: (score: number) => void }) {
  return (
    <div className="fb-score">
      <RatingScale label="How useful was this feedback?" value={fb.student_score} onChange={onScore}
        low="Not useful" high="Very useful" />
    </div>
  );
}

/** Score (1–5) and helpfulness (👍/👎) controls; each is switched by its own module. */
export interface FeedbackActions {
  canRate: boolean; onRate: (f: Feedback, helpful: boolean) => void;
  canScore: boolean; onScore: (f: Feedback, score: number) => void;
}

function Actions({ fb, act }: { fb: Feedback; act: FeedbackActions }) {
  return (
    <>
      {act.canScore && fb.venue === "on_demand" && <ScoreScale fb={fb} onScore={(s) => act.onScore(fb, s)} />}
      {act.canRate && <RateButtons fb={fb} onRate={(h) => act.onRate(fb, h)} />}
    </>
  );
}

/** `compact` (real-time tips): skip the summary line and show the items directly. */
export function FeedbackBody({ fb, compact = false }: { fb: Feedback; compact?: boolean }) {
  const items = compact ? fb.content.items : fb.content.items.filter((it) => it.comment !== fb.content.summary);
  return (
    <>
      {!(compact && items.length) && (
        <div style={{ fontWeight: 500, marginBottom: items.length ? 6 : 0 }}>{fb.content.summary}</div>
      )}
      {items.map((it, i) => (
        <div className="fb-item" key={i}>
          <Tag color="purple">{it.rubric_area}</Tag>
          {it.quote && <div className="fb-quote">“{it.quote}”</div>}
          <div style={{ marginTop: 4 }}>{it.comment}</div>
          {it.suggestion && <div className="muted" style={{ marginTop: 2 }}>{it.suggestion}</div>}
        </div>
      ))}
    </>
  );
}

/** S15 condition "chat panel" */
export function ChatPanel({ items, act }: { items: Feedback[]; act: FeedbackActions }) {
  if (!items.length) {
    return <div className="empty">No feedback yet.<br />Click <b>Request feedback</b> when you want a second pair of eyes.</div>;
  }
  return (
    <>
      {items.map((f) => (
        <div key={f.id} style={{ marginBottom: 16 }}>
          <div className="row small faint" style={{ marginBottom: 4 }}>
            <span>{icons.writing} Writing tutor</span>
            {f.venue === "realtime" && <Tag color="orange">pop-up</Tag>}
            <span className="spacer" />
            <span>{timeAgo(f.created_at)}</span>
          </div>
          <div className="chat-bubble"><FeedbackBody fb={f} /></div>
          <Actions fb={f} act={act} />
        </div>
      ))}
    </>
  );
}

/** S15 condition "character with a speech bubble" */
export function CharacterPanel({ items, act, characterKey }: {
  items: Feedback[]; act: FeedbackActions; characterKey?: unknown;
}) {
  const [latest, ...rest] = items;
  const ch = character(characterKey);
  return (
    <>
      <div className="character">
        <div className="character-avatar" aria-label={ch.name}>{ch.emoji}</div>
        <div className="speech">
          {latest ? <FeedbackBody fb={latest} /> : <span>{ch.hello} I'm {ch.name}. Ask me for feedback whenever you're ready.</span>}
          {latest && <Actions fb={latest} act={act} />}
        </div>
      </div>
      {rest.length > 0 && <div className="sb-section" style={{ paddingLeft: 0 }}>Earlier</div>}
      {rest.map((f) => (
        <div key={f.id} className="fb-card">
          <div className="small faint" style={{ marginBottom: 4 }}>{timeAgo(f.created_at)}</div>
          <FeedbackBody fb={f} />
          <Actions fb={f} act={act} />
        </div>
      ))}
    </>
  );
}

/**
 * Real-time presentations (popup / window / highlight note) — itself an A/B variable.
 * `anchorTop`: popup is placed just below the text that triggered it (px from the top of `.editor-wrap`).
 */
export function RealtimeView({ fb, mode, canRate, onRate, onDismiss, anchorTop, besidePanel }: {
  fb: Feedback; mode: string; canRate: boolean; onRate: (h: boolean) => void; onDismiss: () => void;
  anchorTop?: number | null; besidePanel?: boolean;
}) {
  const popRef = useRef<HTMLDivElement>(null);
  const anchored = mode === "popup" && anchorTop != null;
  useEffect(() => {
    if (anchored) popRef.current?.scrollIntoView({ block: "nearest", behavior: "smooth" });
  }, [anchored, fb.id]);
  const body = (
    <>
      <FeedbackBody fb={fb} compact />
      <div className="row" style={{ marginTop: 6 }}>
        {canRate && <RateButtons fb={fb} onRate={onRate} />}
        <span className="spacer" />
        <button className="btn sm" onClick={onDismiss}>Dismiss</button>
      </div>
    </>
  );
  if (mode === "window") return <TipWindow besidePanel={besidePanel} onDismiss={onDismiss}>{body}</TipWindow>;
  if (mode === "highlight") {
    return <div className="rt-highlight-note"><div className="small faint" style={{ marginBottom: 4 }}>{icons.highlight} About the highlighted text</div>{body}</div>;
  }
  return (
    <div ref={popRef} className={`rt-popup${anchored ? " anchored" : ""}`} style={anchored ? { top: anchorTop! } : undefined}>
      <div className="small faint" style={{ marginBottom: 4 }}>{icons.realtime} Quick tip</div>{body}
    </div>
  );
}

/** Where the student last dragged the window; kept for the rest of the page session. */
let lastWindowPos: { x: number; y: number } | null = null;

/** Window presentation: a small movable window, dragged by its title bar and kept inside the viewport. */
function TipWindow({ besidePanel, onDismiss, children }: { besidePanel?: boolean; onDismiss: () => void; children: ReactNode }) {
  const ref = useRef<HTMLDivElement>(null);
  const grab = useRef<{ dx: number; dy: number } | null>(null);
  const posRef = useRef(lastWindowPos);
  const [pos, setPos] = useState(lastWindowPos);
  const [dragging, setDragging] = useState(false);

  const clamp = (x: number, y: number) => {
    const el = ref.current, m = 8;
    if (!el) return { x, y };
    return { x: Math.min(Math.max(m, x), window.innerWidth - el.offsetWidth - m),
             y: Math.min(Math.max(m, y), window.innerHeight - el.offsetHeight - m) };
  };
  const move = (p: { x: number; y: number }) => { posRef.current = p; setPos(p); };

  useEffect(() => {
    const onResize = () => { if (posRef.current) move(clamp(posRef.current.x, posRef.current.y)); };
    onResize();
    window.addEventListener("resize", onResize);
    return () => window.removeEventListener("resize", onResize);
  }, []);

  const onDown = (e: PointerEvent<HTMLDivElement>) => {
    if (e.button !== 0 || (e.target as HTMLElement).closest("button") || !ref.current) return;
    const r = ref.current.getBoundingClientRect();
    grab.current = { dx: e.clientX - r.left, dy: e.clientY - r.top };
    e.currentTarget.setPointerCapture(e.pointerId);
    setDragging(true);
  };
  const onMove = (e: PointerEvent<HTMLDivElement>) => {
    if (grab.current) move(clamp(e.clientX - grab.current.dx, e.clientY - grab.current.dy));
  };
  const onUp = () => {
    if (!grab.current) return;
    grab.current = null;
    lastWindowPos = posRef.current;
    setDragging(false);
  };

  return (
    <div ref={ref} className={`rt-window${besidePanel ? " beside-panel" : ""}${dragging ? " dragging" : ""}`}
         style={pos ? { left: pos.x, top: pos.y, right: "auto", bottom: "auto" } : undefined}>
      <div className="rt-window-bar" title="Drag to move"
           onPointerDown={onDown} onPointerMove={onMove} onPointerUp={onUp} onPointerCancel={onUp}>
        <span className="rt-window-grip" aria-hidden>{icons.grip}</span>
        <span>{icons.realtime} Writing tip</span><span className="spacer" />
        <button className="icon-btn sm" title="Dismiss writing tip" onClick={onDismiss}>{icons.close}</button>
      </div>
      <div className="rt-window-body">{children}</div>
    </div>
  );
}
