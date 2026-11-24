import React from "react";
import { PracticeSessionShell } from "@/components/practice-builder/PracticeSessionShell";

export default async function PracticeSessionPage({ params }: { params: Promise<{ session_id: string }> }) {
  const { session_id } = await params;
  return <PracticeSessionShell sessionId={session_id} />;
}
