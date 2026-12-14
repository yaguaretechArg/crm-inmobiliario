"use client";

import { Avatar } from "@/components/ui";
import { useAvatarUrl } from "@/lib/avatar-urls";

/** A person's photo (signed on demand), or their initials when they have none. */
export function UserAvatar({ person, size }: { person: { name: string; avatar_path?: string | null }; size?: number }) {
  return <Avatar name={person.name} size={size} src={useAvatarUrl(person.avatar_path)} />;
}
