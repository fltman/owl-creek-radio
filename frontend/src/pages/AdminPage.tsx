import { useState } from "react";
import { StationContextForm } from "../components/admin/StationContextForm";
import { ShowList } from "../components/admin/ShowList";
import { ClockWheel } from "../components/admin/ClockWheel";
import { TipsPanel } from "../components/admin/TipsPanel";
import { SongRequestsPanel } from "../components/admin/SongRequestsPanel";
import { CallersPanel } from "../components/admin/CallersPanel";
import { MusicLibrary } from "../components/admin/MusicLibrary";
import { MemoryEditor } from "../components/admin/MemoryEditor";
import { BufferMeter } from "../components/BufferMeter";

// The control room: sub-tabbed admin surfaces, each wired to its endpoints.

type AdminTab =
  | "context"
  | "shows"
  | "wheel"
  | "tips"
  | "requests"
  | "callers"
  | "music"
  | "memory";

const TABS: { id: AdminTab; label: string }[] = [
  { id: "context", label: "Station" },
  { id: "shows", label: "Shows" },
  { id: "wheel", label: "Clock Wheel" },
  { id: "tips", label: "Tips" },
  { id: "requests", label: "Requests" },
  { id: "callers", label: "Callers" },
  { id: "music", label: "Music" },
  { id: "memory", label: "Memory" },
];

export function AdminPage() {
  const [tab, setTab] = useState<AdminTab>("context");
  // shared refresh signal so render-now from Shows nudges the wheel view
  const [refreshKey, setRefreshKey] = useState(0);
  const bump = () => setRefreshKey((k) => k + 1);

  return (
    <div className="grid grid-cols-1 gap-5 lg:grid-cols-[1fr_3fr]">
      {/* left rail: section nav + live buffer */}
      <aside className="space-y-5">
        <nav className="panel-pad">
          <h3 className="label">Control room</h3>
          <ul className="space-y-1">
            {TABS.map((t) => (
              <li key={t.id}>
                <button
                  type="button"
                  onClick={() => setTab(t.id)}
                  className={`w-full rounded-lg px-3 py-2 text-left text-sm transition ${
                    tab === t.id
                      ? "bg-amber-deep/30 text-amber-glow"
                      : "text-fog-300 hover:bg-ink-700"
                  }`}
                >
                  {t.label}
                </button>
              </li>
            ))}
          </ul>
        </nav>
        <BufferMeter />
      </aside>

      <section>
        {tab === "context" && <StationContextForm />}
        {tab === "shows" && <ShowList onActivity={bump} />}
        {tab === "wheel" && (
          <ClockWheel onActivity={bump} refreshKey={refreshKey} />
        )}
        {tab === "tips" && <TipsPanel />}
        {tab === "requests" && <SongRequestsPanel />}
        {tab === "callers" && <CallersPanel />}
        {tab === "music" && <MusicLibrary />}
        {tab === "memory" && <MemoryEditor />}
      </section>
    </div>
  );
}
