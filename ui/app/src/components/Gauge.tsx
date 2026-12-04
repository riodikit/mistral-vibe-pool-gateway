import { useLens } from "./useLens"
import { pct, usd } from "../format"

type Props = {
  name: string
  budget: number
  usage: number
  threshold?: number
  /** When true the capsule says plainly that the pool has nothing left. */
  drained?: boolean
}

/**
 * One quota capsule.
 *
 * The CSS underneath is the real reading, not decoration: the track is the full
 * five-stop ramp and a cover in the empty-surface colour is drawn *up to* the
 * percentage. So at 3.87% the bar is almost entirely cover with a teal stub at the
 * very left — which is what 3.87% looks like. (The bug this replaces put the whole
 * gradient inside a 3%-wide element, so the reading rendered as a rainbow.)
 */
export function Gauge({ name, budget, usage, threshold, drained }: Props) {
  const clamped = Math.max(0, Math.min(100, usage))
  const { canvasRef } = useLens(clamped)
  const spent = (clamped / 100) * budget

  return (
    <div className="gauge">
      <div className="gauge-head">
        <div className="gauge-name">
          {name}
          <span className="tag">${budget.toFixed(0)}</span>
          {drained && <span className="tag warn">habis</span>}
        </div>
        <div className="gauge-read">
          <div className="big">{pct(usage)}</div>
          <div className="of">
            {usd(spent)} dari ${budget.toFixed(0)}
          </div>
        </div>
      </div>

      <div className="capsule">
        <canvas ref={canvasRef} aria-hidden="true" />
        <div className="track" />
        <div className="cover" style={{ width: `${100 - clamped}%` }} />
        {threshold != null && <span className="thresh" style={{ left: `${threshold}%` }} />}
      </div>

      <div className="scale" aria-hidden="true">
        <span>0</span>
        <span>25</span>
        <span>50</span>
        <span>75</span>
        <span>100%</span>
      </div>
    </div>
  )
}
