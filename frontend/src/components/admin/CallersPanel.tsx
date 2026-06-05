import { useState } from "react";
import { api } from "../../api/client";
import type { CallerLookup } from "../../api/types";

// Admin caller lookup: type a caller name (e.g. "Anders") to find every tip,
// shoutout and song dedication they left — and which slot each aired in.

function localTime(iso: string | null): string {
  if (!iso) return "";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "";
  return d.toLocaleString([], {
    month: "short",
    day: "numeric",
    hour: "numeric",
    minute: "2-digit",
  });
}

const KIND_LABEL: Record<string, string> = {
  shoutout: "✶ shoutout",
  song_request: "♪ request",
  tip: "✎ tip",
};

export function CallersPanel() {
  const [name, setName] = useState("");
  const [result, setResult] = useState<CallerLookup | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  const search = async (e?: React.FormEvent) => {
    e?.preventDefault();
    const q = name.trim();
    if (!q) return;
    setLoading(true);
    setError(null);
    try {
      setResult(await api.searchCallers(q));
    } catch (err) {
      setError(err instanceof Error ? err.message : "search failed");
      setResult(null);
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="space-y-4">
      <div className="panel-pad">
        <h3 className="label">Find a caller's shoutouts</h3>
        <form onSubmit={search} className="flex flex-wrap items-center gap-2">
          <input
            className="input min-w-[14rem] flex-1"
            value={name}
            onChange={(e) => setName(e.target.value)}
            placeholder="caller name — e.g. Anders"
            aria-label="Caller name"
          />
          <button
            type="submit"
            className="btn-primary"
            disabled={loading || !name.trim()}
          >
            {loading ? "Searching…" : "Search"}
          </button>
        </form>
        <p className="mt-2 text-xs text-fog-400">
          Searches tips, shoutouts and song dedications by caller name (substring,
          case-insensitive) and shows which slot each one aired in.
        </p>
      </div>

      {error && <div className="panel-pad text-sm text-signal-red">{error}</div>}

      {result && (
        <div className="panel-pad">
          {result.count === 0 ? (
            <p className="text-sm text-fog-400">
              No tips, shoutouts or dedications found for “{result.caller}”.
            </p>
          ) : (
            <>
              <p className="mb-3 text-sm text-fog-300">
                {result.count} item{result.count !== 1 ? "s" : ""} for “
                {result.caller}” — {result.aired_count} aired.
              </p>
              <ol className="space-y-2">
                {result.items.map((it, i) => (
                  <li
                    key={i}
                    className="rounded-lg border border-ink-500/50 bg-ink-900/50 px-3 py-2"
                  >
                    <div className="flex items-center gap-2">
                      <span className="chip shrink-0">
                        {KIND_LABEL[it.kind] ?? it.kind}
                      </span>
                      <span className="truncate text-sm text-fog-200">
                        {it.text || "—"}
                      </span>
                      {it.caller_name && (
                        <span className="ml-auto shrink-0 text-[11px] text-fog-400">
                          {it.caller_name}
                        </span>
                      )}
                    </div>
                    <div className="mt-1 text-xs text-fog-400">
                      {it.slot_id ? (
                        <>
                          aired in{" "}
                          <span className="text-amber-glow">
                            slot #{it.slot_id}
                          </span>
                          {it.slot_seq != null && <> (seq {it.slot_seq})</>} on{" "}
                          {it.show_name ?? "—"}
                          {it.slot_status ? ` · ${it.slot_status}` : ""}
                          {it.aired_at ? ` · ${localTime(it.aired_at)}` : ""}
                        </>
                      ) : (
                        <span className="italic">
                          not yet aired — status: {it.status}
                        </span>
                      )}
                    </div>
                  </li>
                ))}
              </ol>
            </>
          )}
        </div>
      )}
    </div>
  );
}
