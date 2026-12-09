"use client";

import { useEffect, useState } from "react";
import type { Activity } from "@/lib/api";

export interface Step {
  key: string;
  /** Shown instead of the standard title of `key`. */
  title?: string;
  state: "waiting" | "active" | "done" | "failed";
  detail: string;
  /** Real counts of the active step. Without a `total` there is no percentage. */
  done?: number;
  total?: number | null;
  count?: string;
  since?: string | null;
}

const TITLE: Record<string, string> = { upload: "Upload", check: "Check", submit: "Submit", approval: "Approval" };
const MARK = { waiting: "○", active: "●", done: "✓", failed: "✕" };

function Elapsed({ since }: { since: string }) {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => { const t = setInterval(() => setNow(Date.now()), 1000); return () => clearInterval(t); }, []);
  const s = Math.max(0, Math.floor((now - Date.parse(since)) / 1000));
  return <span className="elapsed">{`${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`}</span>;
}

/** Upload → Check → Submit → Approval, with the real progress of the step that is running. */
export function ScriptProgress({ steps, activity = [] }: { steps: Step[]; activity?: Activity[] }) {
  return (
    <div className="progress">
      <ol aria-label="Progress">
        {steps.map((s) => {
          const pct = s.total ? Math.floor((Math.min(s.done ?? 0, s.total) * 100) / s.total) : null;
          return (
            <li key={s.key} data-state={s.state} aria-current={s.state === "active" ? "step" : undefined}>
              <span className="mark" aria-hidden="true">{MARK[s.state]}</span>
              <span className="title">{s.title ?? TITLE[s.key] ?? s.key}</span>
              <span className="detail" role={s.state === "active" ? "status" : undefined}>{s.detail}</span>
              {s.state === "active" && s.key !== "approval" && (
                <div className="meter">
                  <div role="progressbar" aria-label={s.title ?? TITLE[s.key] ?? s.key} className={pct === null ? "bar unknown" : "bar"}
                    {...(pct === null ? {} : { "aria-valuenow": pct, "aria-valuemin": 0, "aria-valuemax": 100 })}>
                    <span style={pct === null ? undefined : { width: `${pct}%` }} />
                  </div>
                  {pct !== null && <span className="pct">{`${pct}%`}</span>}
                  {s.since && <Elapsed since={s.since} />}
                  {s.count && <span className="count">{s.count}</span>}
                </div>
              )}
            </li>
          );
        })}
      </ol>
      {activity.length > 0 && (
        <ul className="activity" aria-label="Activity">
          {activity.slice(-6).map((a, i) => (
            <li key={`${a.at}${i}`}><time dateTime={a.at}>{new Date(a.at).toLocaleTimeString("en-GB")}</time> <span>{a.text}</span></li>
          ))}
        </ul>
      )}
    </div>
  );
}
