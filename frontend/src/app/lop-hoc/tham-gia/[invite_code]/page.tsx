import React from "react";
import { JoinClassByInviteShell } from "@/components/portal/JoinClassByInviteShell";

export interface JoinClassInvitePageProps {
  params: Promise<{ invite_code: string }>;
}

export default async function JoinClassInvitePage({ params }: JoinClassInvitePageProps) {
  const { invite_code } = await params;
  return <JoinClassByInviteShell inviteCode={decodeURIComponent(invite_code)} />;
}
