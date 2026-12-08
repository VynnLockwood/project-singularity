"use client";

import { useEffect, useState } from "react";
import { ApiError, ROLES, getSchemas, getUserAccess, setUserAccess, type Grant, type User } from "@/lib/api";
import { Button, Skeleton } from "@/components/ui";

const LEVELS = ["viewer", "editor", "approver"] as const;
const fail = (e: unknown) => (e instanceof ApiError ? e.message : "Something went wrong. Try again.");

/** Which databases one person can see, and at what level. Their role is the ceiling; the server checks everything. */
export function AccessPanel({ user, onClose, onSaved }: { user: User; onClose: () => void; onSaved: () => void }) {
  const [names, setNames] = useState<string[] | null>(null);
  /** schema (or "*") -> level; no entry means inherit (or, for "*", no access) */
  const [picked, setPicked] = useState<Record<string, Grant["role"]>>({});
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    let live = true;
    Promise.all([getSchemas(), getUserAccess(user.id)]).then(([schemas, access]) => {
      if (!live) return;
      setNames(schemas.map((s) => s.name));
      setPicked(Object.fromEntries(access.grants.filter((g) => !g.stale).map((g) => [g.schema, g.role])));
    }).catch((e) => { if (live) setError(fail(e)); });
    return () => { live = false; };
  }, [user.id]);

  const save = async () => {
    setBusy(true); setError("");
    try {
      await setUserAccess(user.id, Object.entries(picked).map(([schema, role]) => ({ schema, role })));
      onSaved();
      onClose();
    } catch (e) { setError(fail(e)); setBusy(false); }
  };

  const row = (schema: string, label: string) => (
    <label key={schema} className="access-row">
      <span>{label}</span>
      <select aria-label={`${label} for ${user.email}`} value={picked[schema] ?? ""}
        onChange={(e) => {
          const role = e.target.value as Grant["role"] | "";
          setPicked((p) => { const n = { ...p }; if (role) n[schema] = role; else delete n[schema]; return n; });
        }}>
        <option value="">{schema === "*" ? "no access" : "same as all databases"}</option>
        {schema !== "*" && <option value="none">hidden</option>}
        {LEVELS.map((l) => <option key={l} value={l} disabled={ROLES.indexOf(l) > ROLES.indexOf(user.role)}>{l}</option>)}
      </select>
    </label>
  );

  return (
    <div className="access-panel" role="group" aria-label={`Databases of ${user.email}`}>
      {!names && !error && <Skeleton rows={2} />}
      {names && (
        <>
          <p className="muted small">Levels above their role ({user.role}) are unavailable.</p>
          {row("*", "All databases")}
          {names.map((n) => row(n, n))}
        </>
      )}
      {error && <p className="problems" role="alert">{error}</p>}
      <div className="users-role">
        <Button size="sm" variant="primary" disabled={!names || busy} onClick={save}>Save databases</Button>
        <Button size="sm" variant="ghost" onClick={onClose}>Cancel</Button>
      </div>
    </div>
  );
}
