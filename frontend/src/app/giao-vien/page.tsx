import type { Metadata } from "next";
import React from "react";
import { TeacherHome } from "@/components/teacher-home/TeacherHome";

export const metadata: Metadata = {
  title: "Không gian giáo viên — H2Edu",
  robots: { index: false, follow: false },
};

export default function TeacherHomePage() {
  return <TeacherHome />;
}
