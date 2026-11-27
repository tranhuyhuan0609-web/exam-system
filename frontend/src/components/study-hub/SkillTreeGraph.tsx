"use client";

import "@xyflow/react/dist/style.css";
import { Background, Controls, type Edge, type Node, ReactFlow } from "@xyflow/react";
import React, { useMemo } from "react";
import { SafeKatexText } from "@/components/workspace/SafeKatexText";
import type { LearningPathTaskItem } from "./types";

export interface SkillTreeGraphProps {
  tasks: readonly LearningPathTaskItem[];
  onSelectTask?: (slug: string) => void;
}

export function SkillTreeGraph({ tasks, onSelectTask }: SkillTreeGraphProps) {
  const { nodes, edges } = useMemo(() => {
    const builtNodes: Node[] = tasks.map((task, idx) => {
      const ratio = task.mastery.masteryRatio;
      const borderColor =
        ratio >= 0.8 ? "#10b981" : ratio >= 0.5 ? "#f59e0b" : "#f43f5e";
      return {
        id: task.id,
        position: { x: (idx % 2) * 280 + 40, y: idx * 115 + 30 },
        data: {
          label: (
            <div className="text-left leading-snug">
              <div className="font-mono text-[10px] text-slate-300">
                #{task.order} · {task.nodeCode} · {Math.round(ratio * 100)}%
              </div>
              <div className="mt-0.5 text-xs font-bold text-white">
                <SafeKatexText text={task.targetTitle} />
              </div>
            </div>
          ),
          slug: task.targetSlug,
        },
        style: {
          background: "#0f172a",
          color: "#f8fafc",
          border: `2px solid ${borderColor}`,
          borderRadius: "14px",
          padding: "10px 14px",
          fontSize: "12px",
          fontWeight: 700,
          width: 240,
          boxShadow: `0 0 14px -4px ${borderColor}`,
        },
      };
    });

    const builtEdges: Edge[] = tasks.slice(1).flatMap((task, idx) => {
      const prev = tasks[idx];
      if (!prev) return [];
      return [
        {
          id: `edge-${prev.id}-${task.id}`,
          source: prev.id,
          target: task.id,
          animated: true,
          style: { stroke: "#0d9488", strokeWidth: 2 },
        },
      ];
    });

    return { nodes: builtNodes, edges: builtEdges };
  }, [tasks]);

  return (
    <div
      data-testid="skill-tree-dag-canvas"
      className="h-[460px] w-full overflow-hidden rounded-2xl border border-slate-700/80 bg-[#0b1120]"
    >
      <ReactFlow
        nodes={nodes}
        edges={edges}
        fitView
        onNodeClick={(_, node) => {
          const slug = node.data?.slug;
          if (typeof slug === "string" && onSelectTask) {
            onSelectTask(slug);
          }
        }}
      >
        <Background color="#334155" gap={20} />
        <Controls />
      </ReactFlow>
    </div>
  );
}
