import type { CSSProperties } from "react";

const colors = ["pink", "mint", "butter", "lavender", "blue"];

export function recipientColor(id: number): CSSProperties {
  return { "--recipient": `var(--${colors[id % colors.length]})` } as CSSProperties;
}

export function firstName(name: string) {
  return name.trim().split(/\s+/)[0] || name;
}
