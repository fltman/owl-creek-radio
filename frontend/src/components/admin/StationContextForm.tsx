import { useEffect, useState } from "react";
import { api } from "../../api/client";
import type { StationContext, StationContextUpdate } from "../../api/types";

// Edit the singleton station_context — the top-level world doc injected into
// every script prompt. PUT does a partial update; we send the whole edited form.

type Field = {
  key: keyof StationContextUpdate;
  label: string;
  textarea?: boolean;
  placeholder?: string;
};

const FIELDS: Field[] = [
  { key: "name", label: "Station name", placeholder: "Owl Creek Radio" },
  { key: "call_sign", label: "Call sign", placeholder: "KOWL" },
  { key: "slogan", label: "Slogan" },
  { key: "city", label: "City / setting" },
  { key: "mood", label: "Mood" },
  { key: "era", label: "Era" },
  { key: "language", label: "Language", placeholder: "en" },
  { key: "writer_model", label: "Writer model" },
  { key: "director_model", label: "Director model" },
  {
    key: "setting",
    label: "The world — places, objects & omens the host names on air",
    textarea: true,
  },
  { key: "on_air_rules", label: "On-air rules", textarea: true },
  { key: "constraints", label: "Constraints", textarea: true },
];

export function StationContextForm() {
  const [ctx, setCtx] = useState<StationContext | null>(null);
  const [draft, setDraft] = useState<StationContextUpdate>({});
  const [status, setStatus] = useState<"idle" | "saving" | "saved" | "error">(
    "idle",
  );
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    api
      .getStationContext()
      .then((c) => {
        setCtx(c);
        setDraft(c);
      })
      .catch((e) =>
        setError(e instanceof Error ? e.message : "could not load context"),
      );
  }, []);

  const set = (key: keyof StationContextUpdate, value: string) =>
    setDraft((d) => ({ ...d, [key]: value }));

  const save = async () => {
    setStatus("saving");
    setError(null);
    try {
      const updated = await api.updateStationContext(draft);
      setCtx(updated);
      setDraft(updated);
      setStatus("saved");
      window.setTimeout(() => setStatus("idle"), 1500);
    } catch (e) {
      setStatus("error");
      setError(e instanceof Error ? e.message : "save failed");
    }
  };

  if (!ctx && !error) {
    return (
      <div className="panel-pad animate-pulse-soft text-fog-400">
        Loading station context…
      </div>
    );
  }

  return (
    <div className="panel-pad">
      <div className="mb-4 flex items-center justify-between">
        <h2 className="text-lg font-semibold">Station Context</h2>
        {ctx && (
          <span className="text-[11px] text-fog-400">
            updated {ctx.updated_at}
          </span>
        )}
      </div>

      <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
        {FIELDS.map((f) => (
          <div
            key={String(f.key)}
            className={f.textarea ? "md:col-span-2" : ""}
          >
            <label className="label">{f.label}</label>
            {f.textarea ? (
              <textarea
                className="textarea"
                value={(draft[f.key] as string) ?? ""}
                placeholder={f.placeholder}
                onChange={(e) => set(f.key, e.target.value)}
              />
            ) : (
              <input
                className="input"
                value={(draft[f.key] as string) ?? ""}
                placeholder={f.placeholder}
                onChange={(e) => set(f.key, e.target.value)}
              />
            )}
          </div>
        ))}
      </div>

      <div className="mt-4 flex items-center gap-3">
        <button
          type="button"
          onClick={() => void save()}
          className="btn-primary"
          disabled={status === "saving"}
        >
          {status === "saving" ? "Saving…" : "Save context"}
        </button>
        {status === "saved" && (
          <span className="text-sm text-teal-glow">Saved.</span>
        )}
        {error && <span className="text-sm text-signal-red">{error}</span>}
      </div>
    </div>
  );
}
