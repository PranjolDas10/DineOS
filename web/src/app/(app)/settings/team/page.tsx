import type { Metadata } from "next";
import { redirect } from "next/navigation";
import { Clock } from "lucide-react";

import { api, me, must } from "@/lib/api";

import { InviteForm, MemberControls, ResetLinkButton, RevokeButton } from "./team-controls";

export const metadata: Metadata = { title: "Team" };

const ROLE = { owner: "Owner", manager: "Manager", staff: "Staff" } as const;
const RANK = { staff: 0, manager: 1, owner: 2 } as const;
const day = new Intl.DateTimeFormat("en-US", { month: "short", day: "numeric", year: "numeric" });

// Owner at night: who can sign in to this restaurant, as what, and a link to bring someone in.
export default async function TeamPage() {
  const who = await me();
  if (who.role === "staff") redirect("/not-allowed");
  const client = await api();
  const [members, invites] = await Promise.all([
    client.GET("/v1/auth/members").then(must),
    client.GET("/v1/auth/invites").then(must),
  ]);
  const owner = who.role === "owner";
  const myId = who.user_id;

  return (
    <div className="rise mx-auto grid max-w-3xl gap-6 [&>*]:min-w-0">
      <div>
        <h1 className="text-2xl font-semibold">Team</h1>
        <p className="text-fg-muted">
          Everyone who can sign in to {who.restaurant}. Staff do checklists, stock counts, waste and receipt scans on the phone, and never see money.
        </p>
      </div>

      <section aria-labelledby="invite-heading" className="panel grid gap-4 p-5">
        <div>
          <h2 id="invite-heading" className="font-semibold">
            Invite someone
          </h2>
          <p className="text-sm text-fg-muted">
            You get a link to send them any way you like, and we email it to them when email is set up. It works
            once and lasts 7 days.
          </p>
        </div>
        <InviteForm canInviteOwner={owner} />
      </section>

      <section aria-labelledby="members-heading" className="panel overflow-hidden">
        <h2 id="members-heading" className="border-b border-line px-5 py-3 font-semibold">
          Members <span className="font-normal text-fg-muted tabular-nums">· {members.length}</span>
        </h2>
        <ul className="divide-y divide-line">
          {members.map((m) => (
            <li key={m.user_id} className="flex flex-wrap items-center gap-x-4 gap-y-2 px-5 py-3">
              <div className="min-w-0 flex-1">
                <p className="truncate font-medium">
                  {m.email}
                  {m.user_id === myId && <span className="font-normal text-fg-muted"> (you)</span>}
                </p>
                <p className="text-sm text-fg-muted">Joined {day.format(new Date(m.created_at))}</p>
              </div>
              {owner && m.user_id !== myId ? (
                <MemberControls userId={m.user_id} email={m.email} role={m.role} />
              ) : (
                <span className="badge bg-surface-sunken">{ROLE[m.role]}</span>
              )}
              {RANK[m.role] < RANK[who.role] && <ResetLinkButton userId={m.user_id} email={m.email} />}
            </li>
          ))}
        </ul>
      </section>

      {invites.length > 0 && (
        <section aria-labelledby="pending-heading" className="panel overflow-hidden">
          <h2 id="pending-heading" className="border-b border-line px-5 py-3 font-semibold">
            Waiting to join <span className="font-normal text-fg-muted tabular-nums">· {invites.length}</span>
          </h2>
          <ul className="divide-y divide-line">
            {invites.map((i) => (
              <li key={i.id} className="flex flex-wrap items-center gap-x-4 gap-y-2 px-5 py-3">
                <div className="min-w-0 flex-1">
                  <p className="truncate font-medium">{i.email}</p>
                  <p className="flex items-center gap-1.5 text-sm text-fg-muted">
                    <Clock aria-hidden className="size-3.5" />
                    {ROLE[i.role]} · link expires {day.format(new Date(i.expires_at))}
                  </p>
                </div>
                <RevokeButton inviteId={i.id} email={i.email} />
              </li>
            ))}
          </ul>
        </section>
      )}
    </div>
  );
}
