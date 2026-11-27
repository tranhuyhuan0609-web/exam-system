"use client";

import React from "react";
import {
  PolarAngleAxis,
  PolarGrid,
  PolarRadiusAxis,
  Radar,
  RadarChart,
  ResponsiveContainer,
  Tooltip,
} from "recharts";

export interface TopicMasteryPoint {
  readonly topic: string;
  readonly score: number;
}

const DEFAULT_RADAR_DATA: readonly TopicMasteryPoint[] = [
  { topic: "Hàm số", score: 82 },
  { topic: "Mũ & Logarit", score: 74 },
  { topic: "Nguyên hàm - Tích phân", score: 65 },
  { topic: "Hình học Oxyz", score: 78 },
  { topic: "Xác suất", score: 58 },
  { topic: "Số phức / Tổ hợp", score: 71 },
];

export interface TopicRadarChartProps {
  data?: readonly TopicMasteryPoint[];
}

export function TopicRadarChart({ data = DEFAULT_RADAR_DATA }: TopicRadarChartProps) {
  return (
    <div className="h-64 w-full" data-testid="topic-radar-chart">
      <ResponsiveContainer width="100%" height="100%">
        <RadarChart data={[...data]}>
          <PolarGrid stroke="#cbd5e1" />
          <PolarAngleAxis dataKey="topic" tick={{ fill: "#334155", fontSize: 11, fontWeight: 600 }} />
          <PolarRadiusAxis angle={30} domain={[0, 100]} tick={{ fill: "#64748b", fontSize: 10 }} />
          <Tooltip />
          <Radar
            name="Năng lực (%)"
            dataKey="score"
            stroke="#4f46e5"
            fill="#0d9488"
            fillOpacity={0.35}
          />
        </RadarChart>
      </ResponsiveContainer>
    </div>
  );
}
