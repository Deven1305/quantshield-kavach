// Chart colours. SVG attributes cannot always read CSS variables, so the charts use the same values directly.
export const C = {
  series1: "#338ced", // Bot B, KAVACH
  series2: "#e76624", // Bot A, no KAVACH
  critical: "#dc3c3d",
  warning: "#fbb315",
  good: "#0aac23",
  brand: "#4ea1ff",
  grid: "#1c2640",
  axis: "#7c89a6",
  text: "#e8edf7",
  text2: "#a2aec6",
  surface: "#111a31",
};

export const tooltipStyle = {
  contentStyle: {
    background: C.surface,
    border: "1px solid #2f3c5e",
    borderRadius: 10,
    color: C.text,
    boxShadow: "0 10px 30px rgba(0,0,0,0.35)",
  },
  labelStyle: { color: C.text2, marginBottom: 4 },
  itemStyle: { color: C.text },
};

export const axisTick = { fill: C.axis, fontSize: 12 };
