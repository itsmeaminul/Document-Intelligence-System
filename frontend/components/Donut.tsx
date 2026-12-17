type Seg = { label: string; value: number; color: string };

/** Small SVG donut: the share of documents in each state. No chart library needed. */
export default function Donut({ segs, center, sub }: { segs: Seg[]; center: string | number; sub: string }) {
  const total = segs.reduce((a, s) => a + s.value, 0);
  const r = 42, c = 2 * Math.PI * r;
  let off = 0;
  return (
    <div className="donut" role="img" aria-label={segs.map((s) => `${s.label}: ${s.value}`).join(", ")}>
      <svg viewBox="0 0 100 100" width="132" height="132">
        <circle cx="50" cy="50" r={r} fill="none" stroke="var(--line)" strokeWidth="11" />
        {total > 0 && segs.filter((s) => s.value > 0).map((s) => {
          const len = (s.value / total) * c;
          const el = (
            <circle key={s.label} cx="50" cy="50" r={r} fill="none" stroke={s.color} strokeWidth="11"
              strokeDasharray={`${Math.max(len - 1.5, 0.5)} ${c}`} strokeDashoffset={-off} transform="rotate(-90 50 50)">
              <title>{`${s.label}: ${s.value}`}</title>
            </circle>
          );
          off += len;
          return el;
        })}
      </svg>
      <div className="dc"><b>{center}</b><span>{sub}</span></div>
    </div>
  );
}
