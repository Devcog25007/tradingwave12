"use client";
import { useEffect, useState } from "react";
import { useTheme } from "@/lib/theme";

const read = (name: string) => {
  if (typeof window === "undefined") return "0 0 0";
  return getComputedStyle(document.documentElement).getPropertyValue(`--${name}`).trim() || "0 0 0";
};
const rgb = (t: string, a = 1) => `rgba(${t.split(/\s+/).join(",")},${a})`;

export function useChartColors() {
  const { theme } = useTheme();
  const [c, setC] = useState(() => mk());
  function mk() {
    return {
      accent: rgb(read("accent")), accentSoft: rgb(read("accent"), 0.18), accent2: rgb(read("accent-2")),
      up: rgb(read("up")), down: rgb(read("down")), downSoft: rgb(read("down"), 0.2),
      fg: rgb(read("fg")), muted: rgb(read("muted")), line: rgb(read("line"), 0.6), bg: rgb(read("surface")),
    };
  }
  useEffect(() => { const id = requestAnimationFrame(() => setC(mk())); return () => cancelAnimationFrame(id); }, [theme]);
  return c;
}
