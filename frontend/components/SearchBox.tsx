"use client";

import { useEffect, useRef, useState } from "react";
import { ApiError, reindexAsync, searchSchema, type SearchResult } from "@/lib/api";
import { isLive, useJob } from "@/lib/useJob";
import { REINDEX_STEPS, RunProgress } from "./ApproveProgress";

interface Props {
  /** Opens the chat with this text ready to send. */
  onAskAssistant: (text: string) => void;
  canPropose: boolean;
  /** Approvers can rebuild the whole index (needed after changing the embedding model). */
  canReindex?: boolean;
  /** Database to search in; omitted means master. */
  schema?: string;
}

export function SearchBox({ onAskAssistant, canPropose, canReindex, schema }: Props) {
  const [q, setQ] = useState("");
  const [asked, setAsked] = useState("");
  const [result, setResult] = useState<SearchResult | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [note, setNote] = useState("");

  const run = async () => {
    const query = q.trim();
    if (!query || busy) return;
    setBusy(true);
    setError("");
    try {
      setResult(await searchSchema(query, schema));
      setAsked(query);
    } catch (e) {
      setResult(null);
      setError(e instanceof ApiError ? e.message : "Search failed. Try again.");
    } finally {
      setBusy(false);
    }
  };

  const reindex = useJob(canReindex ? "reindex" : "");
  const rebuilding = isLive(reindex.job);
  const reported = useRef(0);
  useEffect(() => {
    const j = reindex.job;
    if (!j || j.state !== "done" || !j.result || reported.current === j.id) return;
    reported.current = j.id;
    setNote(`Index rebuilt: ${j.result.embedded} documents embedded.`);
  }, [reindex.job]);

  const rebuild = () => {
    setError("");
    setNote("");
    void reindex.start(() => reindexAsync(true));
  };

  return (
    <section className="search" aria-label="Find where data belongs">
      <form onSubmit={(e) => { e.preventDefault(); run(); }} role="search">
        <input
          value={q}
          onChange={(e) => setQ(e.target.value)}
          placeholder="Where does this data belong? e.g. customer phone number / เบอร์โทรลูกค้า"
          aria-label="Search the schema"
        />
        <button className="button" type="submit" disabled={busy || !q.trim()}>Search</button>
      </form>
      {canReindex && (
        <button className="link" onClick={rebuild} disabled={busy || rebuilding}>Rebuild search index</button>
      )}
      {reindex.job && reindex.job.state !== "done" && <RunProgress order={REINDEX_STEPS} run={{ job: reindex.job, lost: reindex.lost }} />}
      {!reindex.job && reindex.error && <p className="problems" role="alert">{reindex.error}</p>}
      {note && <p className="muted small">{note}</p>}
      {error && <p className="problems" role="alert">{error}</p>}
      {result && (
        <>
          <ul className="hits" aria-label="Search results">
            {result.results.map((h) => (
              <li key={`${h.schema ?? ""}.${h.table}.${h.column ?? ""}`} data-confident={result.confident && h === result.results[0]}>
                <strong>{h.column ? `${h.table}.${h.column}` : h.table}</strong>
                {h.schema && <span className="muted small"> · {h.schema}</span>}
                <span className="muted small"> · {Math.round(h.confidence * 100)}%</span>
                <p className="muted small">{h.description}</p>
              </li>
            ))}
          </ul>
          {!result.confident && (
            <p>
              <span className="muted">{result.suggestion}</span>{" "}
              {canPropose && (
                <button className="link" onClick={() => onAskAssistant(`I need to store: ${asked}${schema ? ` (in the ${schema} database)` : ""}. Is there a place for it, or should we add a new column?`)}>
                  Ask the assistant to propose a new column
                </button>
              )}
            </p>
          )}
        </>
      )}
    </section>
  );
}
