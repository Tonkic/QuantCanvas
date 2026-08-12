import type { EquityPoint } from "./types";

export type EquitySeries = {
  id: string;
  label: string;
  color: string;
  points: EquityPoint[];
};

export function EquityChart({
  points,
  series,
}: {
  points?: EquityPoint[];
  series?: EquitySeries[];
}) {
  const lines = series ?? (points ? [{ id: "equity", label: "权益", color: "#6f8dff", points }] : []);
  const drawable = lines.filter((item) => item.points.length >= 2);
  if (!drawable.length) return <div className="empty-chart">暂无权益曲线</div>;
  const width = 760;
  const height = 130;
  const values = drawable.flatMap((item) => item.points.map((point) => point.equity));
  const low = Math.min(...values);
  const high = Math.max(...values);
  const range = high - low || 1;
  const paths = drawable.map((item) => ({
    ...item,
    path: item.points.map((point, index) => {
      const x = index / (item.points.length - 1) * width;
      const y = height - ((point.equity - low) / range) * (height - 12) - 6;
      return `${index ? "L" : "M"} ${x.toFixed(1)} ${y.toFixed(1)}`;
    }).join(" "),
  }));
  return <div className="equity-comparison">
    <div className="equity-legend">
      {paths.map((item) => <span key={item.id}><i style={{ background: item.color }} />{item.label}</span>)}
    </div>
    <svg className="equity-chart" viewBox={`0 0 ${width} ${height}`} preserveAspectRatio="none" aria-label="权益曲线">
      {paths.length === 1 && <path className="equity-area" d={`${paths[0].path} L ${width} ${height} L 0 ${height} Z`} />}
      {paths.map((item) => <path key={item.id} className="equity-line" style={{ stroke: item.color }} d={item.path} />)}
    </svg>
  </div>;
}
