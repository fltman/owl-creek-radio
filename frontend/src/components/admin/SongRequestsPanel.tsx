import { useCallback, useEffect, useState } from "react";
import { api } from "../../api/client";
import type { SongRequest } from "../../api/types";

// Manage song requests: list by status, add one manually, fulfill (match a
// library track or queue an ElevenLabs Music generation), and delete.

const STATUS_STYLE: Record<string, string> = {
  pending: "tag-on",
  matched: "border-teal-deep/70 bg-teal-deep/20 text-teal-glow",
  // An ElevenLabs Music job is in flight (no library match) — distinct from the
  // finished "generated" state so the control room can see work in progress.
  generating: "border-amber-deep/70 bg-amber-deep/20 text-amber-glow",
  generated: "border-amber-deep/70 bg-amber-deep/20 text-amber-glow",
  aired: "",
};

export function SongRequestsPanel() {
  const [reqs, setReqs] = useState<SongRequest[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [note, setNote] = useState<string | null>(null);

  const [description, setDescription] = useState("");
  const [title, setTitle] = useState("");
  const [caller, setCaller] = useState("");
  const [dedication, setDedication] = useState("");
  const [saving, setSaving] = useState(false);

  const load = useCallback(async () => {
    try {
      const data = await api.listSongRequests();
      setReqs(data);
      setError(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : "could not load requests");
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const add = async () => {
    if (!description.trim()) return;
    setSaving(true);
    try {
      await api.createSongRequest({
        description: description.trim(),
        title: title.trim() || undefined,
        caller_name: caller.trim() || undefined,
        dedication: dedication.trim() || undefined,
      });
      setDescription("");
      setTitle("");
      setCaller("");
      setDedication("");
      await load();
    } catch (e) {
      setError(e instanceof Error ? e.message : "could not add request");
    } finally {
      setSaving(false);
    }
  };

  const fulfill = async (id: number) => {
    setNote(null);
    try {
      const res = await api.fulfillSongRequest(id);
      setNote(
        res.resolution === "matched"
          ? `Matched a library track (#${res.music_track_id}).`
          : "No library match — queued an ElevenLabs Music generation.",
      );
      await load();
    } catch (e) {
      setNote(e instanceof Error ? e.message : "fulfill failed");
    }
  };

  const remove = async (id: number) => {
    try {
      await api.deleteSongRequest(id);
      await load();
    } catch (e) {
      setError(e instanceof Error ? e.message : "delete failed");
    }
  };

  return (
    <div className="panel-pad">
      <h2 className="mb-4 text-lg font-semibold">Song Requests</h2>

      {error && <p className="mb-3 text-sm text-signal-red">{error}</p>}
      {note && <p className="mb-3 text-sm text-teal-glow">{note}</p>}

      <div className="mb-5 grid grid-cols-1 gap-2 md:grid-cols-2">
        <input
          className="input md:col-span-2"
          placeholder="Description / vibe — “something slow for someone not sleeping”"
          value={description}
          onChange={(e) => setDescription(e.target.value)}
        />
        <input
          className="input"
          placeholder="Title (optional)"
          value={title}
          onChange={(e) => setTitle(e.target.value)}
        />
        <input
          className="input"
          placeholder="Caller name (optional)"
          value={caller}
          onChange={(e) => setCaller(e.target.value)}
        />
        <input
          className="input md:col-span-2"
          placeholder="Dedication (optional)"
          value={dedication}
          onChange={(e) => setDedication(e.target.value)}
        />
        <div className="md:col-span-2">
          <button
            type="button"
            className="btn-primary"
            onClick={() => void add()}
            disabled={saving || !description.trim()}
          >
            {saving ? "Adding…" : "Add request"}
          </button>
        </div>
      </div>

      {reqs.length === 0 ? (
        <p className="text-sm text-fog-400">No requests yet.</p>
      ) : (
        <ul className="space-y-2">
          {reqs.map((r) => (
            <li
              key={r.id}
              className="flex flex-wrap items-start justify-between gap-3 rounded-lg border border-ink-500/60 bg-ink-900/50 px-4 py-3"
            >
              <div className="min-w-0">
                <div className="mb-1 flex flex-wrap items-center gap-2">
                  <span
                    className={`chip ${STATUS_STYLE[r.status] ?? ""}`}
                  >
                    {r.status === "generating" ? "generating…" : r.status}
                  </span>
                  {r.title && <span className="chip">{r.title}</span>}
                  {r.caller_name && (
                    <span className="chip">{r.caller_name}</span>
                  )}
                  {r.is_explicit && (
                    <span className="chip border-signal-red/50 text-signal-red">
                      explicit
                    </span>
                  )}
                  {/* The track this request resolved to (library match or EL gen). */}
                  {(r.music_track_title || r.music_track_id != null) && (
                    <span className="chip border-teal-deep/50 text-teal-glow">
                      matched: {r.music_track_title ?? `#${r.music_track_id}`}
                    </span>
                  )}
                  {/* Where the Director injected this request (docs/03 §4). */}
                  {r.used_in_slot_id != null && (
                    <span className="chip border-teal-deep/50 text-teal-glow">
                      → slot #{r.used_in_slot_seq ?? r.used_in_slot_id}
                    </span>
                  )}
                </div>
                <p className="text-sm text-fog-300">{r.description}</p>
                {r.dedication && (
                  <p className="mt-0.5 text-[11px] italic text-fog-400">
                    “{r.dedication}”
                  </p>
                )}
              </div>
              <div className="flex shrink-0 items-center gap-1.5">
                {r.status === "pending" && (
                  <button
                    type="button"
                    className="btn-teal"
                    onClick={() => void fulfill(r.id)}
                  >
                    Fulfill
                  </button>
                )}
                <button
                  type="button"
                  className="btn-danger"
                  onClick={() => void remove(r.id)}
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
