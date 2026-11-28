import { useMemo } from "react";

interface ChartSpec {
  type: "scatter" | "bar" | "line" | "histogram" | "box";
  x: string;
  y?: string;
  series?: string;
  bins?: number;
  data: Record<string, unknown>[];
}

const PALETTE = ["#702dff", "#12805c", "#9a6b00", "#962dff", "#d32f2f", "#3366cc", "#c2410c"];

function numeric(value: unknown): number | null {
  if (typeof value === "number" && Number.isFinite(value)) return value;
  if (typeof value === "string") {
    const parsed = Number(value);
    return Number.isFinite(parsed) ? parsed : null;
  }
  return null;
}

/**
 * Minimal dependency-free chart renderer (SVG) for authored lesson visuals.
 * It draws only what the lesson content declares; it never executes code.
 * Each chart type is its own component so hook order never depends on data.
 */
export function Chart({ spec, title, caption }: { spec: ChartSpec; title: string; caption?: string }) {
  if (spec.type === "histogram") return <Histogram spec={spec} title={title} caption={caption} />;
  if (spec.type === "box") return <BoxPlot spec={spec} title={title} caption={caption} />;
  return <XYChart spec={spec} title={title} caption={caption} />;
}

function XYChart({ spec, title, caption }: { spec: ChartSpec; title: string; caption?: string }) {
  const yKey = spec.y ?? "";
  const width = 620;
  const height = 300;
  const pad = { top: 18, right: 22, bottom: 44, left: 52 };

  const seriesNames = useMemo(() => {
    if (!spec.series) return [null];
    const names = new Set<string>();
    for (const row of spec.data) names.add(String(row[spec.series] ?? ""));
    return [null, ...Array.from(names).sort()].slice(spec.series ? 1 : 0);
  }, [spec]);

  const points = useMemo(() => {
    const parsed: { x: number; y: number; group: string | null; raw: Record<string, unknown> }[] = [];
    for (const row of spec.data) {
      const x = numeric(row[spec.x]);
      const y = numeric(row[yKey]);
      if (x === null || y === null) continue;
      parsed.push({ x, y, group: spec.series ? String(row[spec.series] ?? "") : null, raw: row });
    }
    return parsed;
  }, [spec]);

  const [xMin, xMax, yMin, yMax] = useMemo(() => {
    if (points.length === 0) return [0, 1, 0, 1];
    const xs = points.map((p) => p.x);
    const ys = points.map((p) => p.y);
    let x0 = Math.min(...xs);
    let x1 = Math.max(...xs);
    let y0 = Math.min(...ys);
    let y1 = Math.max(...ys);
    const xPad = (x1 - x0) * 0.08 || 1;
    const yPad = (y1 - y0) * 0.08 || 1;
    x0 -= xPad;
    x1 += xPad;
    y0 = Math.min(0, y0 - yPad);
    y1 += yPad;
    return [x0, x1, y0, y1];
  }, [points]);

  // For bar charts, bucket by x value and average y per group.
  const bars = useMemo(() => {
    if (spec.type !== "bar") return [];
    const buckets = new Map<string, { x: number; totals: Map<string, { sum: number; n: number }> }>();
    for (const point of points) {
      const key = String(point.x);
      if (!buckets.has(key)) buckets.set(key, { x: point.x, totals: new Map() });
      const bucket = buckets.get(key)!;
      const group = point.group ?? "";
      const entry = bucket.totals.get(group) ?? { sum: 0, n: 0 };
      entry.sum += point.y;
      entry.n += 1;
      bucket.totals.set(group, entry);
    }
    return Array.from(buckets.values()).sort((a, b) => a.x - b.x);
  }, [points, spec.type]);

  if (points.length === 0) {
    return (
      <div className="card">
        <div className="dim">No plottable data for “{title}”.</div>
      </div>
    );
  }

  const plotW = width - pad.left - pad.right;
  const plotH = height - pad.top - pad.bottom;
  const sx = (x: number) => pad.left + ((x - xMin) / (xMax - xMin)) * plotW;
  const sy = (y: number) => pad.top + plotH - ((y - yMin) / (yMax - yMin)) * plotH;

  const ticks = 4;
  const yTicks = Array.from({ length: ticks + 1 }, (_, i) => yMin + ((yMax - yMin) * i) / ticks);
  const xTicks = Array.from({ length: ticks + 1 }, (_, i) => xMin + ((xMax - xMin) * i) / ticks);

  const groups = seriesNames.length ? seriesNames : [null];


  return (
    <figure style={{ margin: 0 }}>
      <div className="card" style={{ padding: 14 }}>
        <div style={{ fontWeight: 650, marginBottom: 8 }}>{title}</div>
        <svg
          viewBox={`0 0 ${width} ${height}`}
          width="100%"
          role="img"
          aria-label={title}
          style={{ display: "block" }}
        >
          {yTicks.map((tick) => (
            <g key={`y-${tick}`}>
              <line
                x1={pad.left}
                x2={width - pad.right}
                y1={sy(tick)}
                y2={sy(tick)}
                stroke="var(--chart-grid)"
                strokeWidth={1}
              />
              <text x={pad.left - 8} y={sy(tick) + 4} textAnchor="end" fontSize={10} fill="var(--text-dim)">
                {tick.toFixed(tick % 1 === 0 ? 0 : 1)}
              </text>
            </g>
          ))}
          {xTicks.map((tick) => (
            <text
              key={`x-${tick}`}
              x={sx(tick)}
              y={height - pad.bottom + 18}
              textAnchor="middle"
              fontSize={10}
              fill="var(--text-dim)"
            >
              {tick.toFixed(tick % 1 === 0 ? 0 : 1)}
            </text>
          ))}
          <line x1={pad.left} x2={width - pad.right} y1={height - pad.bottom} y2={height - pad.bottom} stroke="var(--chart-axis)" />
          <line x1={pad.left} x2={pad.left} y1={pad.top} y2={height - pad.bottom} stroke="var(--chart-axis)" />

          {spec.type === "scatter" &&
            groups.map((group, groupIndex) => (
              <g key={String(group)}>
                {points
                  .filter((point) => (group ? point.group === group : true))
                  .map((point, index) => (
                    <circle
                      key={index}
                      cx={sx(point.x)}
                      cy={sy(point.y)}
                      r={4.5}
                      fill={PALETTE[groupIndex % PALETTE.length]}
                      opacity={0.85}
                    />
                  ))}
              </g>
            ))}

          {spec.type === "line" &&
            groups.map((group, groupIndex) => {
              const filtered = points
                .filter((point) => (group ? point.group === group : true))
                .sort((a, b) => a.x - b.x);
              const d = filtered
                .map((point, index) => `${index === 0 ? "M" : "L"}${sx(point.x)},${sy(point.y)}`)
                .join(" ");
              return (
                <path
                  key={String(group)}
                  d={d}
                  fill="none"
                  stroke={PALETTE[groupIndex % PALETTE.length]}
                  strokeWidth={2}
                />
              );
            })}

          {spec.type === "bar" &&
            bars.map((bucket, bucketIndex) => {
              const groupKeys = Array.from(bucket.totals.keys());
              const slot = plotW / Math.max(bars.length, 1);
              const barW = (slot * 0.72) / Math.max(groupKeys.length, 1);
              return groupKeys.map((group, groupIndex) => {
                const entry = bucket.totals.get(group)!;
                const value = entry.sum / Math.max(entry.n, 1);
                const x = sx(bucket.x) - (slot * 0.72) / 2 + groupIndex * barW;
                const y = sy(value);
                return (
                  <rect
                    key={`${bucketIndex}-${group}`}
                    x={x}
                    y={y}
                    width={barW}
                    height={Math.max(1, height - pad.bottom - y)}
                    fill={PALETTE[groupIndex % PALETTE.length]}
                    rx={2}
                    opacity={0.9}
                  />
                );
              });
            })}

          {/* axis labels */}
          <text x={(pad.left + width - pad.right) / 2} y={height - 6} textAnchor="middle" fontSize={11} fill="var(--text-muted)">
            {spec.x}
          </text>
          <text
            x={14}
            y={(pad.top + height - pad.bottom) / 2}
            textAnchor="middle"
            fontSize={11}
            fill="var(--text-muted)"
            transform={`rotate(-90 14 ${(pad.top + height - pad.bottom) / 2})`}
          >
            {yKey}
          </text>
        </svg>

        {spec.series && (
          <div className="row" style={{ marginTop: 10, gap: 14 }}>
            {groups.map((group, index) => (
              <span key={String(group)} className="row small muted" style={{ gap: 6 }}>
                <span
                  style={{
                    width: 10,
                    height: 10,
                    borderRadius: 3,
                    background: PALETTE[index % PALETTE.length],
                    display: "inline-block",
                  }}
                />
                {String(group)}
              </span>
            ))}
          </div>
        )}
      </div>
      {caption && (
        <figcaption className="small dim" style={{ marginTop: 8 }}>
          {caption}
        </figcaption>
      )}
    </figure>
  );
}

// --------------------------------------------------------------------------
// Histogram and box plot (authored as `type: histogram|box` in lesson YAML)
// --------------------------------------------------------------------------
const W = 620;
const H = 300;
const PAD = { top: 18, right: 22, bottom: 44, left: 52 };

function Frame({ title, caption, xLabel, yLabel, children }: {
  title: string; caption?: string; xLabel: string; yLabel: string; children: React.ReactNode;
}) {
  return (
    <figure style={{ margin: 0 }}>
      <div className="card" style={{ padding: 14 }}>
        <div style={{ fontWeight: 650, marginBottom: 8 }}>{title}</div>
        <svg viewBox={`0 0 ${W} ${H}`} width="100%" role="img" aria-label={title} style={{ display: "block" }}>
          <line x1={PAD.left} x2={W - PAD.right} y1={H - PAD.bottom} y2={H - PAD.bottom} stroke="var(--chart-axis)" />
          <line x1={PAD.left} x2={PAD.left} y1={PAD.top} y2={H - PAD.bottom} stroke="var(--chart-axis)" />
          {children}
          <text x={(PAD.left + W - PAD.right) / 2} y={H - 6} textAnchor="middle" fontSize={11} fill="var(--text-muted)">{xLabel}</text>
          <text x={14} y={(PAD.top + H - PAD.bottom) / 2} textAnchor="middle" fontSize={11} fill="var(--text-muted)"
            transform={`rotate(-90 14 ${(PAD.top + H - PAD.bottom) / 2})`}>{yLabel}</text>
        </svg>
      </div>
      {caption && <figcaption className="small dim" style={{ marginTop: 8 }}>{caption}</figcaption>}
    </figure>
  );
}

function YAxis({ max, min = 0, fmt }: { max: number; min?: number; fmt?: (v: number) => string }) {
  const plotH = H - PAD.top - PAD.bottom;
  const ticks = Array.from({ length: 5 }, (_, i) => min + ((max - min) * i) / 4);
  return (
    <>
      {ticks.map((t) => {
        const y = PAD.top + plotH - ((t - min) / (max - min || 1)) * plotH;
        return (
          <g key={t}>
            <line x1={PAD.left} x2={W - PAD.right} y1={y} y2={y} stroke="var(--chart-grid)" />
            <text x={PAD.left - 8} y={y + 4} textAnchor="end" fontSize={10} fill="var(--text-dim)">
              {fmt ? fmt(t) : t.toFixed(t % 1 === 0 ? 0 : 1)}
            </text>
          </g>
        );
      })}
    </>
  );
}

export function binValues(values: number[], bins: number): { lo: number; hi: number; count: number }[] {
  if (values.length === 0) return [];
  const min = Math.min(...values);
  const max = Math.max(...values);
  const n = Math.max(1, Math.floor(bins));
  const width = (max - min) / n || 1;
  const out = Array.from({ length: n }, (_, i) => ({ lo: min + i * width, hi: min + (i + 1) * width, count: 0 }));
  for (const v of values) out[Math.min(n - 1, Math.floor((v - min) / width))].count += 1;
  return out;
}

function Histogram({ spec, title, caption }: { spec: ChartSpec; title: string; caption?: string }) {
  const values = spec.data.map((r) => numeric(r[spec.x])).filter((v): v is number => v !== null);
  const bins = binValues(values, spec.bins ?? 10);
  if (bins.length === 0) return <div className="card"><div className="dim">No plottable data for “{title}”.</div></div>;
  const maxCount = Math.max(...bins.map((b) => b.count));
  const plotW = W - PAD.left - PAD.right;
  const plotH = H - PAD.top - PAD.bottom;
  const bw = plotW / bins.length;
  return (
    <Frame title={title} caption={caption} xLabel={spec.x} yLabel="count">
      <YAxis max={maxCount} fmt={(v) => String(Math.round(v))} />
      {bins.map((b, i) => {
        const h = (b.count / (maxCount || 1)) * plotH;
        return (
          <g key={i}>
            <rect x={PAD.left + i * bw + 1} y={PAD.top + plotH - h} width={Math.max(1, bw - 2)} height={h} fill={PALETTE[0]} opacity={0.85} rx={2}>
              <title>{`${b.lo.toFixed(2)} – ${b.hi.toFixed(2)}: ${b.count}`}</title>
            </rect>
            {(i % Math.ceil(bins.length / 6) === 0) && (
              <text x={PAD.left + i * bw} y={H - PAD.bottom + 18} textAnchor="middle" fontSize={10} fill="var(--text-dim)">{b.lo.toFixed(1)}</text>
            )}
          </g>
        );
      })}
    </Frame>
  );
}

export function quartiles(sorted: number[]): [number, number, number, number, number] {
  const q = (p: number) => {
    const idx = (sorted.length - 1) * p;
    const lo = Math.floor(idx);
    const hi = Math.ceil(idx);
    return sorted[lo] + (sorted[hi] - sorted[lo]) * (idx - lo);
  };
  return [sorted[0], q(0.25), q(0.5), q(0.75), sorted[sorted.length - 1]];
}

function BoxPlot({ spec, title, caption }: { spec: ChartSpec; title: string; caption?: string }) {
  const yKey = spec.y ?? "";
  const groups = new Map<string, number[]>();
  for (const row of spec.data) {
    const v = numeric(row[yKey]);
    if (v === null) continue;
    const g = String(row[spec.x] ?? "");
    groups.set(g, [...(groups.get(g) ?? []), v]);
  }
  const names = Array.from(groups.keys());
  if (names.length === 0) return <div className="card"><div className="dim">No plottable data for “{title}”.</div></div>;
  const all = Array.from(groups.values()).flat();
  const min = Math.min(...all);
  const max = Math.max(...all);
  const lo = min - (max - min) * 0.08;
  const hi = max + (max - min) * 0.08 || max + 1;
  const plotW = W - PAD.left - PAD.right;
  const plotH = H - PAD.top - PAD.bottom;
  const sy = (v: number) => PAD.top + plotH - ((v - lo) / (hi - lo)) * plotH;
  const slot = plotW / names.length;
  return (
    <Frame title={title} caption={caption} xLabel={spec.x} yLabel={yKey}>
      <YAxis min={lo} max={hi} />
      {names.map((name, i) => {
        const [mn, q1, med, q3, mx] = quartiles([...groups.get(name)!].sort((a, b) => a - b));
        const cx = PAD.left + slot * (i + 0.5);
        const bw = Math.min(70, slot * 0.5);
        const color = PALETTE[i % PALETTE.length];
        return (
          <g key={name}>
            <title>{`${name}: min ${mn}, Q1 ${q1.toFixed(2)}, median ${med.toFixed(2)}, Q3 ${q3.toFixed(2)}, max ${mx}`}</title>
            <line x1={cx} x2={cx} y1={sy(mx)} y2={sy(q3)} stroke={color} strokeWidth={1.5} />
            <line x1={cx} x2={cx} y1={sy(q1)} y2={sy(mn)} stroke={color} strokeWidth={1.5} />
            <line x1={cx - bw / 4} x2={cx + bw / 4} y1={sy(mx)} y2={sy(mx)} stroke={color} />
            <line x1={cx - bw / 4} x2={cx + bw / 4} y1={sy(mn)} y2={sy(mn)} stroke={color} />
            <rect x={cx - bw / 2} y={sy(q3)} width={bw} height={Math.max(1, sy(q1) - sy(q3))} fill={color} opacity={0.25} stroke={color} />
            <line x1={cx - bw / 2} x2={cx + bw / 2} y1={sy(med)} y2={sy(med)} stroke={color} strokeWidth={2.5} />
            <text x={cx} y={H - PAD.bottom + 18} textAnchor="middle" fontSize={11} fill="var(--text-dim)">{name}</text>
          </g>
        );
      })}
    </Frame>
  );
}
