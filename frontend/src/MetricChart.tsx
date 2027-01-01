import { type KeyboardEvent, type PointerEvent, useEffect, useRef, useState } from "react";
import type { Metric, MetricDay } from "./api";
import { day as dayName } from "./words";

const HEIGHT = 220;
const PAD = { top: 12, right: 16, bottom: 26, left: 56 };

export function format(value: number | null, unit: string): string {
  if (value === null) return "No data";
  if (unit === "ratio") return `${(value * 100).toFixed(1)}%`;
  const text = Math.round(value).toLocaleString("en-US");
  return unit === "USD" ? `$${text}` : text;
}

/** Splits at missing days, so a gap in the data is a gap in the line. */
export function segments<T>(items: T[], value: (item: T) => number | null): number[][] {
  const parts: number[][] = [[]];
  items.forEach((item, i) => {
    if (value(item) === null) parts.push([]);
    else parts[parts.length - 1]!.push(i);
  });
  return parts.filter((p) => p.length > 0);
}

export function ticks(max: number): number[] {
  const rough = max / 4;
  const power = 10 ** Math.floor(Math.log10(rough));
  const step = [1, 2, 2.5, 5, 10].map((m) => m * power).find((s) => s >= rough)!;
  return Array.from({ length: Math.ceil(max / step - 1e-9) + 1 }, (_, i) => i * step);
}

export function MetricChart({ metric, days, alertDays }: { metric: Metric; days: MetricDay[]; alertDays: Set<string> }) {
  const box = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState(720);
  const [active, setActive] = useState<number | null>(null);

  useEffect(() => {
    if (!box.current || typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(([entry]) => setWidth(Math.max(280, entry!.contentRect.width)));
    observer.observe(box.current);
    return () => observer.disconnect();
  }, []);

  const scale = ticks(Math.max(...days.flatMap((d) => [d.value ?? 0, d.expected ?? 0]), 1e-9));
  const top = scale[scale.length - 1]!;
  const x = (i: number) => PAD.left + (i * (width - PAD.left - PAD.right)) / Math.max(1, days.length - 1);
  const y = (v: number) => HEIGHT - PAD.bottom - (v / top) * (HEIGHT - PAD.top - PAD.bottom);
  const path = (pick: (d: MetricDay) => number | null) =>
    segments(days, pick)
      .map((part) => part.map((i, n) => `${n ? "L" : "M"}${x(i)},${y(pick(days[i]!)!)}`).join(""))
      .join("");

  const move = (event: PointerEvent<SVGSVGElement>) => {
    const left = event.currentTarget.getBoundingClientRect().left;
    const nearest = Math.round(((event.clientX - left - PAD.left) / (width - PAD.left - PAD.right)) * (days.length - 1));
    setActive(Math.min(days.length - 1, Math.max(0, nearest)));
  };
  const key = (event: KeyboardEvent) => {
    const step = { ArrowLeft: -1, ArrowRight: 1 }[event.key];
    if (!step) return;
    event.preventDefault();
    setActive((now) => Math.min(days.length - 1, Math.max(0, (now ?? days.length) + step)));
  };
  const shown = active === null ? null : days[active]!;
  const every = Math.ceil(days.length / (width < 520 ? 3 : 6));

  return (
    <div>
      <ul className="legend">
        <li>
          <svg width="18" height="8" aria-hidden="true">
            <line x1="0" x2="18" y1="4" y2="4" className="actual" />
          </svg>
          Actual
        </li>
        <li>
          <svg width="18" height="8" aria-hidden="true">
            <line x1="0" x2="18" y1="4" y2="4" className="expected" />
          </svg>
          Expected
        </li>
        <li>
          <svg width="12" height="12" aria-hidden="true">
            <circle cx="6" cy="6" r="4.5" className="alerted" />
          </svg>
          Day with an alert
        </li>
      </ul>
      <div className="plot" ref={box}>
        <svg
          width={width}
          height={HEIGHT}
          role="img"
          tabIndex={0}
          aria-label={`${metric.label} per day, actual and expected. Use the arrow keys to read each day.`}
          onPointerMove={move}
          onPointerLeave={() => setActive(null)}
          onKeyDown={key}
          onBlur={() => setActive(null)}
        >
          {scale.map((t) => (
            <g key={t}>
              <line x1={PAD.left} x2={width - PAD.right} y1={y(t)} y2={y(t)} className="grid" />
              <text x={PAD.left - 8} y={y(t) + 4} textAnchor="end">
                {metric.unit === "ratio" ? `${Math.round(t * 100)}%` : format(t, metric.unit)}
              </text>
            </g>
          ))}
          {days.map(
            (d, i) =>
              (days.length - 1 - i) % every === 0 && (
                <text key={d.day} x={x(i)} y={HEIGHT - 6} textAnchor={i === days.length - 1 ? "end" : "middle"}>
                  {dayName(d.day).split(", ")[1]}
                </text>
              ),
          )}
          {active !== null && <line x1={x(active)} x2={x(active)} y1={PAD.top} y2={y(0)} className="crosshair" />}
          <path d={path((d) => d.expected)} className="expected" />
          <path d={path((d) => d.value)} className="actual" />
          {days.map(
            (d, i) =>
              alertDays.has(d.day) && (
                // A day without data has no height, so its mark sits on the baseline.
                <circle key={d.day} cx={x(i)} cy={y(d.value ?? 0)} r="5" className="alerted" />
              ),
          )}
          {shown?.value != null && <circle cx={x(active!)} cy={y(shown.value)} r="4" className="point" />}
        </svg>
        {shown && (
          <div className="tooltip" style={
              // Beside the crosshair, on the side with more room, so it never covers the day being read.
              x(active!) < width / 2 ? { left: x(active!) + 12 } : { right: width - x(active!) + 12 }
            } role="status">
            <div className="muted">{dayName(shown.day)}</div>
            <div>
              <strong>{format(shown.value, metric.unit)}</strong> actual
            </div>
            <div>
              <strong>{shown.expected === null ? "Unknown" : format(shown.expected, metric.unit)}</strong> expected
            </div>
            {alertDays.has(shown.day) && <div>● Alert on this day</div>}
          </div>
        )}
      </div>
      <details>
        <summary>Show as a table</summary>
        <div className="scroll">
          <table>
            <thead>
              <tr>
                <th>Day</th>
                <th className="number">Actual</th>
                <th className="number">Expected</th>
                <th>Alert</th>
              </tr>
            </thead>
            <tbody>
              {[...days].reverse().map((d) => (
                <tr key={d.day}>
                  <td>{dayName(d.day)}</td>
                  <td className="number">{format(d.value, metric.unit)}</td>
                  <td className="number">{d.expected === null ? "Unknown" : format(d.expected, metric.unit)}</td>
                  <td>{alertDays.has(d.day) ? "Yes" : ""}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </details>
    </div>
  );
}
