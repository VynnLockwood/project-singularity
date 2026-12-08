import type { Change } from "@/lib/api";
import { Button, Panel } from "@/components/ui";

/** The changes waiting for this person, each a way into the review tray. */
export function ReviewList({ changes, onOpen }: { changes: Change[]; onOpen: () => void }) {
  return (
    <Panel title="Needs review">
      {changes.length === 0 ? (
        <p className="muted">Nothing is waiting for you.</p>
      ) : (
        <ul className="side-list">
          {changes.slice(0, 4).map((c) => (
            <li key={c.id}>
              <button type="button" className="side-item" onClick={onOpen}>
                <strong>#{c.id}</strong> {c.prompt.split("\n")[0] || c.tables.join(", ")}
              </button>
            </li>
          ))}
        </ul>
      )}
    </Panel>
  );
}

/** A short explanation with one thing to do next, under a small orbit drawing. */
export function SupportCard({ title, text, action, onClick }: { title: string; text: string; action: string; onClick: () => void }) {
  return (
    <Panel title={title}>
      <div className="side-orbit" aria-hidden="true" />
      <p className="muted">{text}</p>
      <Button onClick={onClick}>{action}</Button>
    </Panel>
  );
}
