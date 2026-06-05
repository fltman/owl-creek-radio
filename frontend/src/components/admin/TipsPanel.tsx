import { useCallback, useEffect, useState } from "react";
import { api } from "../../api/client";
import type { Tip } from "../../api/types";

// Manage hotline tips: see incoming tips (pending/used), add one manually
// (admin intake), and delete. The renderer pulls pending tips into talk slots.

export function TipsPanel() {
  const [tips, setTips] = useState<Tip[]>([]);
  const [filter, setFilter] = useState<"all" | "pending" | "used">("all");
  const [error, setError] = useState<string | null>(null);

  const [topic, setTopic] = useState("");
  const [text, setText] = useState("");
  const [caller, setCaller] = useState("");
  const [saving, setSaving] = useState(false);

  const load = useCallback(async () => {
    try {
      const data = await api.listTips(filter === "all" ? undefined : filter);
      setTips(data);
      setError(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : "could not load tips");
    }
  }, [filter]);

  useEffect(() => {
    void load();
  }, [load]);

  const add = async () => {
    if (!text.trim()) return;
    setSaving(true);
    try {
      await api.createTip({
        topic: topic.trim() || undefined,
        text: text.trim(),
        caller_name: caller.trim() || undefined,
      });
      setTopic("");
      setText("");
      setCaller("");
      await load();
    } catch (e) {
      setError(e instanceof Error ? e.message : "could not add tip");
    } finally {
      setSaving(false);
    }
  };

  const remove = async (id: number) => {
    try {
      await api.deleteTip(id);
      await load();
    } catch (e) {
      setError(e instanceof Error ? e.message : "delete failed");
    }
  };

  return (
    <div className="panel-pad">
      <div className="mb-4 flex items-center justify-between">
        <h2 className="text-lg font-semibold">Tips</h2>
        <div className="flex gap-1">
          {(["all", "pending", "used"] as const).map((f) => (
            <button
              key={f}
              type="button"
              onClick={() => setFilter(f)}
              className={`chip cursor-pointer ${filter === f ? "tag-on" : ""}`}
            >
              {f}
            </button>
          ))}
        </div>
      </div>

      {error && <p className="mb-3 text-sm text-signal-red">{error}</p>}

      {/* manual intake */}
      <div className="mb-5 grid grid-cols-1 gap-2 md:grid-cols-3">
        <input
          className="input"
          placeholder="Topic (optional)"
          value={topic}
          onChange={(e) => setTopic(e.target.value)}
        />
        <input
          className="input"
          placeholder="Caller name (optional)"
          value={caller}
          onChange={(e) => setCaller(e.target.value)}
        />
        <div className="md:col-span-3">
          <textarea
            className="textarea"
            placeholder="The tip — what word came in from out past the lake…"
            value={text}
            onChange={(e) => setText(e.target.value)}
          />
        </div>
        <div className="md:col-span-3">
          <button
            type="button"
            className="btn-primary"
            onClick={() => void add()}
            disabled={saving || !text.trim()}
          >
            {saving ? "Adding…" : "Add tip"}
          </button>
        </div>
      </div>

      {tips.length === 0 ? (
        <p className="text-sm text-fog-400">No tips.</p>
      ) : (
        <ul className="space-y-2">
          {tips.map((t) => (
            <li
              key={t.id}
              className="flex items-start justify-between gap-3 rounded-lg border border-ink-500/60 bg-ink-900/50 px-4 py-3"
            >
              <div className="min-w-0">
                <div className="mb-1 flex flex-wrap items-center gap-2">
                  {t.topic && <span className="chip">{t.topic}</span>}
                  {t.caller_name && (
                    <span className="chip">{t.caller_name}</span>
                  )}
                  <span
                    className={`chip ${
                      t.status === "used" ? "" : "tag-on"
                    }`}
                  >
                    {t.status}
                  </span>
                  {/* Where the Director injected this tip (docs/03 §4). */}
                  {t.used_in_slot_id != null && (
                    <span className="chip border-teal-deep/50 text-teal-glow">
                      → slot #{t.used_in_slot_seq ?? t.used_in_slot_id}
                    </span>
                  )}
                </div>
                <p className="text-sm text-fog-300">{t.text}</p>
              </div>
              <button
                type="button"
                className="btn-danger shrink-0"
                onClick={() => void remove(t.id)}
              >
                Delete
              </button>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
