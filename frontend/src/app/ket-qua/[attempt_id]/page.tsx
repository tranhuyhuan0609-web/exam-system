import React from "react";
import { ExamResultReportShell } from "@/components/exam-room/ExamResultReportShell";

export interface ResultPageProps {
  params: Promise<{ attempt_id: string }>;
}

export default async function ExamResultPage({ params }: ResultPageProps) {
  const { attempt_id } = await params;
  return <ExamResultReportShell attemptId={attempt_id} />;
}
