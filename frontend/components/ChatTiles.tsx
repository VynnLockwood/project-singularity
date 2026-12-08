"use client";

import { useEffect, useState } from "react";
import { getSchemas, listTokens, type Role } from "@/lib/api";

function Tile({ n, one, many }: { n: number; one: string; many: string }) {
  const label = n === 1 ? one : many;
  return (
    <div className="chat-tile" role="group" aria-label={`${n} ${label}`}>
      <span className="chat-tile-orbit" aria-hidden="true" />
      <strong>{n}</strong>
      <span className="muted">{label}</span>
    </div>
  );
}

/** Where things stand, above the chat. A count that cannot be loaded is left out. */
export function ChatTiles({ role, waiting }: { role: Role; waiting: number }) {
  const [databases, setDatabases] = useState<number | null>(null);
  const [connections, setConnections] = useState<number | null>(null);
  useEffect(() => {
    let on = true;
    getSchemas().then((s) => { if (on) setDatabases(s?.length ?? null); }).catch(() => {});
    if (role !== "viewer") listTokens().then((t) => { if (on) setConnections(t?.length ?? null); }).catch(() => {});
    return () => { on = false; };
  }, [role]);
  return (
    <div className="chat-tiles">
      {databases !== null && <Tile n={databases} one="database" many="databases" />}
      <Tile n={waiting} one="change waiting" many="changes waiting" />
      {connections !== null && <Tile n={connections} one="AI connection" many="AI connections" />}
    </div>
  );
}
