import { useEffect, useState } from "react";
import { api } from "../../api/client";
import type {
  DataSource,
  Show,
  ShowCreate,
  ShowType,
} from "../../api/types";

// Create / edit a show. Voices and data_sources are JSON arrays in the schema;
// here voices is a comma-separated input of ElevenLabs voice IDs and
// data_sources is a pair of checkboxes.

const SHOW_TYPES: ShowType[] = [
  "news",
  "weather",
  "commercial",
  "talk",
  "music_block",
  "station_id",
];

const DATA_SOURCES: DataSource[] = ["hotline_tips", "song_requests"];

interface Props {
  show?: Show | null; // present → edit, absent → create
  onSaved: (show: Show) => void;
  onCancel: () => void;
}

interface FormState {
  name: string;
  type: ShowType;
  voices: string; // comma-separated voice IDs
  prompt: string;
  data_sources: DataSource[];
  cadence: string;
  duration_sec: number;
  music_mood: string;
  enabled: boolean;
}

function toForm(show?: Show | null): FormState {
  return {
    name: show?.name ?? "",
    type: show?.type ?? "talk",
    voices: (show?.voices ?? []).join(", "),
    prompt: show?.prompt ?? "",
    data_sources: show?.data_sources ?? [],
    cadence: show?.cadence ?? "",
    duration_sec: show?.duration_sec ?? 180,
    music_mood: show?.music_mood ?? "",
    enabled: show?.enabled ?? true,
  };
}

export function ShowForm({ show, onSaved, onCancel }: Props) {
  const [form, setForm] = useState<FormState>(toForm(show));
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => setForm(toForm(show)), [show]);

  const update = <K extends keyof FormState>(key: K, value: FormState[K]) =>
    setForm((f) => ({ ...f, [key]: value }));

  const toggleSource = (src: DataSource) =>
    setForm((f) => ({
      ...f,
      data_sources: f.data_sources.includes(src)
        ? f.data_sources.filter((s) => s !== src)
        : [...f.data_sources, src],
    }));

  const submit = async () => {
    setSaving(true);
    setError(null);
    const payload: ShowCreate = {
      name: form.name.trim(),
      type: form.type,
      voices: form.voices
        .split(",")
        .map((v) => v.trim())
        .filter(Boolean),
      prompt: form.prompt,
      data_sources: form.data_sources,
      cadence: form.cadence.trim() || null,
      duration_sec: Number(form.duration_sec) || 0,
      music_mood: form.music_mood.trim() || null,
      enabled: form.enabled,
    };
    try {
      const saved = show
        ? await api.updateShow(show.id, payload)
        : await api.createShow(payload);
      onSaved(saved);
    } catch (e) {
      setError(e instanceof Error ? e.message : "could not save show");
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="panel-pad">
      <h3 className="mb-4 text-lg font-semibold">
        {show ? `Edit “${show.name}”` : "New show"}
      </h3>

      <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
        <div>
          <label className="label">Name</label>
          <input
            className="input"
            value={form.name}
            onChange={(e) => update("name", e.target.value)}
            placeholder="After the Lights Go Out"
          />
        </div>
        <div>
          <label className="label">Type</label>
          <select
            className="select"
            value={form.type}
            onChange={(e) => update("type", e.target.value as ShowType)}
          >
            {SHOW_TYPES.map((t) => (
              <option key={t} value={t}>
                {t}
              </option>
            ))}
          </select>
        </div>
        <div>
          <label className="label">Voice IDs (comma-separated)</label>
          <input
            className="input"
            value={form.voices}
            onChange={(e) => update("voices", e.target.value)}
            placeholder="EXAVITQu4vr4xnSDxMaL, ..."
          />
        </div>
        <div>
          <label className="label">Cadence (Director hint)</label>
          <input
            className="input"
            value={form.cadence}
            onChange={(e) => update("cadence", e.target.value)}
            placeholder="hourly · every_6_slots · rare"
          />
        </div>
        <div>
          <label className="label">Target duration (sec)</label>
          <input
            className="input"
            type="number"
            min={1}
            value={form.duration_sec}
            onChange={(e) => update("duration_sec", Number(e.target.value))}
          />
        </div>
        <div>
          <label className="label">Music mood</label>
          <input
            className="input"
            value={form.music_mood}
            onChange={(e) => update("music_mood", e.target.value)}
            placeholder="dread-soaked twin-peaks jazz"
          />
        </div>

        <div className="md:col-span-2">
          <label className="label">Prompt (format / tone / structure)</label>
          <textarea
            className="textarea min-h-[160px]"
            value={form.prompt}
            onChange={(e) => update("prompt", e.target.value)}
            placeholder="You host…"
          />
        </div>

        <div>
          <label className="label">Data sources</label>
          <div className="flex flex-wrap gap-2">
            {DATA_SOURCES.map((src) => {
              const on = form.data_sources.includes(src);
              return (
                <button
                  key={src}
                  type="button"
                  onClick={() => toggleSource(src)}
                  className={`chip cursor-pointer ${on ? "tag-on" : ""}`}
                >
                  {src}
                </button>
              );
            })}
          </div>
        </div>

        <div className="flex items-end">
          <label className="flex cursor-pointer items-center gap-2 text-sm text-fog-300">
            <input
              type="checkbox"
              checked={form.enabled}
              onChange={(e) => update("enabled", e.target.checked)}
              className="h-4 w-4 accent-amber-glow"
            />
            Enabled (schedulable by the Director)
          </label>
        </div>
      </div>

      <div className="mt-5 flex items-center gap-3">
        <button
          type="button"
          onClick={() => void submit()}
          className="btn-primary"
          disabled={saving || !form.name.trim()}
        >
          {saving ? "Saving…" : show ? "Save changes" : "Create show"}
        </button>
        <button type="button" onClick={onCancel} className="btn-ghost">
          Cancel
        </button>
        {error && <span className="text-sm text-signal-red">{error}</span>}
      </div>
    </div>
  );
}
