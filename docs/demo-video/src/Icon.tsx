import React from "react";
import { AbsoluteFill } from "remotion";

// App icon for the Claude Desktop extension: equaliser bars on a dark rounded square.
// Render with: npm run icon
const HEIGHTS = [0.35, 0.6, 0.95, 0.7, 0.45, 0.8, 0.55];

export const Icon: React.FC = () => (
  <AbsoluteFill style={{ alignItems: "center", justifyContent: "center" }}>
    <div
      style={{
        width: 448,
        height: 448,
        borderRadius: 100,
        background: "radial-gradient(circle at 50% 30%, #1B1840 0%, #0A0E1A 70%)",
        border: "6px solid #1F2940",
        display: "flex",
        alignItems: "center",
        justifyContent: "center",
        gap: 18,
      }}
    >
      {HEIGHTS.map((h, i) => (
        <div
          key={i}
          style={{
            width: 30,
            height: 280 * h,
            borderRadius: 15,
            background: "linear-gradient(180deg, #22D3EE, #8B5CF6)",
          }}
        />
      ))}
    </div>
  </AbsoluteFill>
);
