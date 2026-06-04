import { useState } from "react";
import { ConversationProvider } from "@elevenlabs/react";
import { PlayerPage } from "./pages/PlayerPage";
import { AdminPage } from "./pages/AdminPage";

// Top-level shell: two tabs (Player / Admin) under the KOWL masthead. The whole
// app is wrapped in ConversationProvider so the hotline hook can register its
// client tools and open a session (required by @elevenlabs/react 1.x).

type Tab = "player" | "admin";

export default function App() {
  const [tab, setTab] = useState<Tab>("player");

  return (
    <ConversationProvider>
      <div className="mx-auto flex min-h-full max-w-6xl flex-col px-4 pb-16 pt-6">
        <header className="mb-6 flex flex-wrap items-end justify-between gap-4 border-b border-ink-500/60 pb-4">
          <div>
            <div className="flex items-baseline gap-3">
              <h1 className="text-2xl font-semibold tracking-[0.2em] text-amber-glow">
                KOWL
              </h1>
              <span className="font-mono text-sm text-teal-glow animate-flicker">
                99.3
              </span>
              <span className="text-sm text-fog-400">Owl Creek Radio</span>
            </div>
            <p className="mt-1 text-xs italic text-fog-400">
              The signal that keeps you company after the lights go out.
            </p>
          </div>

          <nav className="flex gap-1 rounded-xl border border-ink-500/60 bg-ink-800/60 p-1">
            {(["player", "admin"] as const).map((t) => (
              <button
                key={t}
                type="button"
                onClick={() => setTab(t)}
                className={`rounded-lg px-5 py-2 text-sm font-medium capitalize transition ${
                  tab === t
                    ? "bg-amber-deep/40 text-amber-glow shadow-glow"
                    : "text-fog-300 hover:bg-ink-700"
                }`}
              >
                {t}
              </button>
            ))}
          </nav>
        </header>

        <main className="flex-1">
          {tab === "player" ? <PlayerPage /> : <AdminPage />}
        </main>
      </div>
    </ConversationProvider>
  );
}
