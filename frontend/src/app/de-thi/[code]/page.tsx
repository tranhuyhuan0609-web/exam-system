import React from "react";
import { EnterExamByCodeShell } from "@/components/exam-room/EnterExamByCodeShell";

export interface ExamShareCodePageProps {
  params: Promise<{ code: string }>;
}

export default async function ExamShareCodePage({ params }: ExamShareCodePageProps) {
  const { code } = await params;
  return <EnterExamByCodeShell code={decodeURIComponent(code)} />;
}
