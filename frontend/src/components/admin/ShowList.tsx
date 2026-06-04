import { useCallback, useEffect, useState } from "react";
import { api } from "../../api/client";
import type { Show } from "../../api/types";
import { ShowForm } from "./ShowForm";

// Lists shows with quick actions (edit, render-now, delete). Also hosts the
// create/edit form inline. "Render now" inserts a manual slot for the show and
// force-renders it — the same demoable core loop as the player.

interface Props {
  onActivity?: () => void;
}

export function ShowList({ onActivity }: Props) {
  const [shows, setShows] = useState<Show[]>([]);
  const [editing, setEditing] = useState<Show | null>(null);
  const [creating, setCreating] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [note, setNote] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      const data = await api.listShows();
      setShows(data);
      setError(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : "could not load shows");
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const onSaved = async () => {
    setEditing(null);
    setCreating(false);
    await load();
  };

  const remove = async (show: Show) => {
    if (!window.confirm(`Delete “${show.name}”?`)) return;
    try {
      await api.deleteShow(show.id);
      await load();
    } catch (e) {
      setError(e instanceof Error ? e.message : "delete failed");
    }
  };

  const renderNow = async (show: Show) => {
    setNote(null);
    try {
      const slot = await api.createSlot({
        show_id: show.id,
        intent: `Manual render of “${show.name}”.`,
      });
      await api.renderSlot(slot.id);
      setNote(`Queued slot #${slot.id} for “${show.name}” and started render.`);
      onActivity?.();
    } catch (e) {
      setNote(e instanceof Error ? e.message : "render failed");
    }
  };

  if (creating || editing) {
    return (
      <ShowForm
        show={editing}
        onSaved={onSaved}
        onCancel={() => {
          setEditing(null);
          setCreating(false);
        }}
      />
    );
  }

  return (
    <div className="panel-pad">
      <div className="mb-4 flex items-center justify-between">
        <h2 className="text-lg font-semibold">Shows</h2>
        <button
          type="button"
          className="btn-primary"
          onClick={() => setCreating(true)}
        >
          + New show
        </button>
      </div>

      {error && <p className="mb-3 text-sm text-signal-red">{error}</p>}
      {note && <p className="mb-3 text-sm text-teal-glow">{note}</p>}

      {shows.length === 0 ? (
        <p className="text-sm text-fog-400">
          No shows yet. Seed the demo data or create one to start.
        </p>
      ) : (
        <ul className="space-y-2">
          {shows.map((s) => (
            <li
              key={s.id}
              className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-ink-500/60 bg-ink-900/50 px-4 py-3"
            >
              <div className="min-w-0">
                <div className="flex items-center gap-2">
                  <span className="font-medium text-fog-200">{s.name}</span>
                  <span className="chip">{s.type}</span>
                  {!s.enabled && (
                    <span className="chip border-signal-red/50 text-signal-red">
                      disabled
                    </span>
                  )}
                </div>
                <div className="mt-1 text-[11px] text-fog-400">
                  {s.duration_sec}s
                  {s.cadence ? ` · ${s.cadence}` : ""}
                  {s.voices.length ? ` · ${s.voices.length} voice(s)` : ""}
                  {s.data_sources.length
                    ? ` · ${s.data_sources.join(", ")}`
                    : ""}
                </div>
              </div>
              <div className="flex shrink-0 items-center gap-2">
                <button
                  type="button"
                  className="btn-teal"
                  onClick={() => void renderNow(s)}
                >
                  Render now
                </button>
                <button
                  type="button"
                  className="btn"
                  onClick={() => setEditing(s)}
                >
                  Edit
                </button>
                <button
                  type="button"
                  className="btn-danger"
                  onClick={() => void remove(s)}
                >
                  Delete
                </button>
              </div>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
