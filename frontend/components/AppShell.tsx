"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import type { Change, Me } from "@/lib/api";
import { canDecide } from "@/lib/changes";
import { viewLabel } from "@/lib/nav";
import { useShortcut } from "@/lib/shortcuts";
import { useChanges } from "@/lib/useChanges";
import { useRoute } from "@/lib/useRoute";
import { ToastProvider, useToast } from "@/components/ui";
import { ActivityView } from "./ActivityView";
import { ChatTiles } from "./ChatTiles";
import { ChatView } from "./ChatView";
import { CommandPalette } from "./CommandPalette";
import { ConnectView } from "./ConnectView";
import { DatabaseView } from "./DatabaseView";
import { ImportView } from "./ImportView";
import { IntelligentQueryView } from "./IntelligentQueryView";
import { DataView } from "./DataView";
import { DuplicatesView } from "./DuplicatesView";
import { NotFound } from "./NotFound";
import { Rail } from "./Rail";
import { ReviewTray } from "./ReviewTray";
import { ReviewList, SupportCard } from "./SideColumn";
import { ProfileView } from "./ProfileView";
import { ScriptsTab } from "./ScriptsTab";
import { SettingsView } from "./SettingsView";
import { SpinningSky } from "./SpinningSky";
import { TopBar } from "./TopBar";
import { UsersView } from "./UsersView";
import { atLeast } from "@/lib/nav";
import { JobsContext } from "@/lib/jobsContext";

interface Props { me: Me; onLogout: () => void }

export function AppShell(props: Props) {
  return (
    <ToastProvider>
      <Shell {...props} />
    </ToastProvider>
  );
}

function Shell({ me, onLogout }: Props) {
  const [route, navigate] = useRoute();
  const toast = useToast();
  const [trayOpen, setTrayOpen] = useState(false);
  const [paletteOpen, setPaletteOpen] = useState(false);
  const [draft, setDraft] = useState("");
  /** Changes proposed from this browser: their owner is already looking at them, so they get no "needs review" toast. */
  const own = useRef(new Set<number>());
  const openTray = useCallback(() => setTrayOpen(true), []);
  const openPalette = useCallback(() => setPaletteOpen(true), []);
  const closePalette = useCallback(() => setPaletteOpen(false), []);

  const changes = useChanges(me, (change, prev) => {
    const mineToDecide = canDecide(me, change);
    if (mineToDecide && !prev && !own.current.has(change.id)) {
      toast.info(`Change #${change.id} needs your review`, { action: { label: "Review", onClick: openTray } });
    }
    if (change.requester === me.email && prev?.status === "pending" && change.status !== "pending") {
      if (change.status === "applied") toast.success(`Change #${change.id} applied`);
      else if (change.status === "rejected" || change.status === "failed") toast.error(`Change #${change.id} ${change.status}`);
    }
  });
  const { live, mine, online, deciding, schemaKey } = changes;

  // A change made here is the next thing its author wants to act on: open the tray for it.
  const onProposed = useCallback((c: Change) => {
    own.current.add(c.id);
    changes.add(c);
    if (canDecide(me, c)) setTrayOpen(true);
  }, [changes, me]);

  const wasOnline = useRef<boolean | null>(null);
  useEffect(() => {
    if (wasOnline.current === false && online) toast.info("Reconnected");
    if (wasOnline.current !== null || online) wasOnline.current = online;
  }, [online, toast]);

  useEffect(() => {
    document.title = route.view === "notfound" ? "Page not found – Singularity" : `${viewLabel(route.view)} – Singularity`;
  }, [route.view]);

  // The background picture is in the root layout; mark the page as the app.
  useEffect(() => {
    document.documentElement.dataset.app = "true";
    return () => { delete document.documentElement.dataset.app; };
  }, []);

  useShortcut("g r", openTray);
  useShortcut("mod+k", openPalette);

  const configWaiting = live.filter((c) => c.kind === "config" && c.status === "pending").length;
  const configApplied = live.filter((c) => c.kind === "config" && c.status === "applied").length;
  const appliedCount = live.filter((c) => c.status === "applied").length;
  // an approve that runs as a job does not hold up deciding other changes: its own card shows it
  const busy = deciding !== null && !changes.jobs[deciding];
  const view = route.view;

  return (
    <JobsContext.Provider value={changes.jobs}>
    <div className="shell" data-tray={trayOpen ? "open" : "closed"}>
      <a className="shell-skip" href="#content">Skip to content</a>
      <SpinningSky />
      <Rail me={me} route={route} navigate={navigate} waiting={mine.length} online={online} onLogout={onLogout} />
      <div className="shell-main">
        <TopBar route={route} waiting={mine.length} onOpenTray={openTray} onOpenPalette={openPalette} />
        {changes.error && <p className="problems" role="alert">{changes.error}</p>}
        <main id="content" className="content" tabIndex={-1}>
          {view === "chat" && (
            <div className="with-aside">
              <div className="chat-page">
                <ChatTiles role={me.role} waiting={mine.length} />
                <ChatView me={me} live={live} onDecide={changes.decide} busy={busy} draft={draft} onDraftUsed={() => setDraft("")} />
              </div>
              <aside className="side-column" aria-label="Beside the chat">
                <ReviewList changes={mine} onOpen={openTray} />
                {me.role !== "viewer" && (
                  <SupportCard title="Connect your AI" text="Use the same tools from Claude or Gemini over MCP." action="Create a link"
                    onClick={() => navigate({ view: "connect" })} />
                )}
              </aside>
            </div>
          )}
          {view === "database" && (
            <DatabaseView me={me} live={live} route={route} navigate={navigate} refreshKey={schemaKey} onProposed={onProposed}
              onAskAssistant={(t) => { setDraft(t); navigate({ view: "chat" }); }} />
          )}
          {view === "data" && <DataView me={me} live={live} route={route} navigate={navigate} refreshKey={schemaKey} onProposed={onProposed} />}
          {route.view === "query" && <IntelligentQueryView me={me} route={route} navigate={navigate} />}
          {route.view === "import" && me.role !== "viewer" && (
            <div className="with-aside">
              <ImportView me={me} route={route} navigate={navigate} />
              <aside className="side-column" aria-label="About import">
                <SupportCard title="How it works" text="The assistant matches your columns and plans the mapping. You check it and submit it for approval."
                  action="Open Activity" onClick={() => navigate({ view: "activity" })} />
              </aside>
            </div>
          )}
          {view === "import" && me.role === "viewer" && <NotFound path="/import" onHome={() => navigate({ view: "chat" })} />}
          {view === "duplicates" && <DuplicatesView me={me} refreshKey={appliedCount} onProposed={onProposed} />}
          {view === "scripts" && me.role !== "viewer" && <ScriptsTab canEdit />}
          {view === "scripts" && me.role === "viewer" && <NotFound path="/scripts" onHome={() => navigate({ view: "chat" })} />}
          {view === "connect" && <ConnectView me={me} />}
          {view === "settings" && (
            <SettingsView me={me} refreshKey={configApplied} waiting={configWaiting} onOpenQueue={() => navigate({ view: "activity" })}
              onOpenUsers={() => navigate({ view: "users" })} />
          )}
          {view === "users" && atLeast(me.role, "admin") && <UsersView me={me} />}
          {view === "users" && !atLeast(me.role, "admin") && <NotFound path="/users" onHome={() => navigate({ view: "chat" })} />}
          {view === "profile" && <ProfileView me={me} navigate={navigate} />}
          {route.view === "activity" && (
            <ActivityView me={me} tab={route.tab === "history" ? "history" : "queue"} navigate={navigate} pending={mine} live={live}
              onDecide={changes.decide} busy={busy} />
          )}
          {view === "notfound" && <NotFound path={route.path} onHome={() => navigate({ view: "chat" })} />}
        </main>
      </div>
      <CommandPalette me={me} open={paletteOpen} onClose={closePalette} navigate={navigate} refreshKey={schemaKey} onLogout={onLogout} />
      <ReviewTray me={me} changes={mine} open={trayOpen} onClose={() => setTrayOpen(false)} onDecide={changes.decide} deciding={deciding} />
    </div>
    </JobsContext.Provider>
  );
}
