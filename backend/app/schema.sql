PRAGMA foreign_keys = ON;

-- station_context : singleton (CHECK id = 1)
CREATE TABLE station_context (
    id              INTEGER PRIMARY KEY CHECK (id = 1),
    name            TEXT    NOT NULL DEFAULT 'Owl Creek Radio',
    call_sign       TEXT,
    slogan          TEXT,
    city            TEXT,
    setting         TEXT,   -- the world bible: places/objects/omens the host names on air
    mood            TEXT,
    era             TEXT,
    language        TEXT    NOT NULL DEFAULT 'en',
    on_air_rules    TEXT,
    constraints     TEXT,
    writer_model    TEXT    NOT NULL DEFAULT 'google/gemini-3.5-flash',
    director_model  TEXT    NOT NULL DEFAULT 'google/gemini-3.5-flash',
    updated_at      TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now'))
);

-- shows : schedulable program definitions
CREATE TABLE shows (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    name          TEXT    NOT NULL,
    type          TEXT    NOT NULL CHECK (type IN
                    ('news','weather','commercial','talk','music_block','station_id')),
    voices        TEXT    NOT NULL DEFAULT '[]',  -- JSON array of ElevenLabs voice IDs
    prompt        TEXT    NOT NULL DEFAULT '',
    data_sources  TEXT    NOT NULL DEFAULT '[]',  -- JSON subset of hotline_tips|song_requests
    cadence       TEXT,                            -- Director hint ('hourly','every_6_slots')
    duration_sec  INTEGER NOT NULL DEFAULT 180,
    music_mood    TEXT,
    enabled       INTEGER NOT NULL DEFAULT 1 CHECK (enabled IN (0,1)),
    created_at    TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now')),
    updated_at    TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now'))
);
CREATE INDEX idx_shows_enabled ON shows(enabled);

-- music_tracks : hybrid library (Suno batch) + on-demand (ElevenLabs)
CREATE TABLE music_tracks (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    source          TEXT    NOT NULL CHECK (source IN ('library','elevenlabs')),
    role            TEXT    NOT NULL DEFAULT 'track' CHECK (role IN
                      ('bed','jingle','station_id','track','stinger','fallback')),
    title           TEXT,
    mood            TEXT,
    genre           TEXT,
    tempo           TEXT,                          -- slow|mid|fast
    bpm             INTEGER,
    is_instrumental INTEGER NOT NULL DEFAULT 1 CHECK (is_instrumental IN (0,1)),
    duration_sec    INTEGER,
    path            TEXT,                          -- relative to MEDIA_DIR; NULL while generating
    prompt          TEXT,
    prompt_hash     TEXT,                          -- sha256(prompt+length+format) → dedup/cache key
    composition_log TEXT,                          -- JSON from compose_detailed
    status          TEXT    NOT NULL DEFAULT 'ready' CHECK (status IN
                      ('generating','ready','failed')),
    output_format   TEXT,                          -- e.g. mp3_44100_128
    play_count      INTEGER NOT NULL DEFAULT 0,    -- phase-4 rotation: times aired
    last_played_at  TEXT,                          -- phase-4 rotation: least-recently-played order
    created_at      TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now'))
);
CREATE INDEX idx_music_source ON music_tracks(source);
CREATE INDEX idx_music_role   ON music_tracks(role);
CREATE INDEX idx_music_mood   ON music_tracks(mood);
CREATE INDEX idx_music_status ON music_tracks(status);
CREATE INDEX idx_music_hash   ON music_tracks(prompt_hash);
-- phase-4 rotation: least-recently-played ordering within a role.
CREATE INDEX idx_music_rotation ON music_tracks(role, status, last_played_at);

-- tips
CREATE TABLE tips (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    topic            TEXT,
    text             TEXT    NOT NULL,
    caller_name      TEXT,
    conversation_id  TEXT,
    status           TEXT    NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','used')),
    -- provisional=1 means this row came from a mid-call client-tool invocation and
    -- has NOT yet been reconciled by the durable post-call webhook. The webhook
    -- promotes it in place (sets provisional=0) keyed on conversation_id, so the
    -- two hotline paths never double-inject the same logical tip (phase 5).
    provisional      INTEGER NOT NULL DEFAULT 0 CHECK (provisional IN (0,1)),
    used_in_slot_id  INTEGER REFERENCES schedule_slots(id) ON DELETE SET NULL,
    created_at       TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now'))
);
CREATE INDEX idx_tips_status ON tips(status);
CREATE INDEX idx_tips_conv   ON tips(conversation_id);

-- song_requests
CREATE TABLE song_requests (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    description      TEXT    NOT NULL,
    title            TEXT,
    artist           TEXT,
    dedication       TEXT,
    caller_name      TEXT,
    is_explicit      INTEGER NOT NULL DEFAULT 0 CHECK (is_explicit IN (0,1)),
    conversation_id  TEXT,
    status           TEXT    NOT NULL DEFAULT 'pending' CHECK (status IN
                       ('pending','matched','generated','aired')),
    -- provisional=1 → created mid-call by the client tool, not yet reconciled by
    -- the post-call webhook (phase 5). The webhook merges/promotes in place keyed
    -- on conversation_id so client-tool + webhook never double-inject one request.
    provisional      INTEGER NOT NULL DEFAULT 0 CHECK (provisional IN (0,1)),
    music_track_id   INTEGER REFERENCES music_tracks(id) ON DELETE SET NULL,
    used_in_slot_id  INTEGER REFERENCES schedule_slots(id) ON DELETE SET NULL,
    created_at       TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now'))
);
CREATE INDEX idx_songreq_status ON song_requests(status);
CREATE INDEX idx_songreq_conv   ON song_requests(conversation_id);

-- schedule_slots : the playout queue / clock wheel (ordered by seq, free-running)
CREATE TABLE schedule_slots (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    seq             REAL    NOT NULL,             -- monotonic order key (REAL → gap-inserts)
    show_id         INTEGER REFERENCES shows(id) ON DELETE SET NULL,
    intent          TEXT,                          -- Director's note on what this slot should do
    status          TEXT    NOT NULL DEFAULT 'planned' CHECK (status IN
                      ('planned','rendering','ready','aired','failed')),
    script          TEXT,                          -- generated script (with emotion tags)
    audio_path      TEXT,
    duration_sec    INTEGER,
    music_track_id  INTEGER REFERENCES music_tracks(id) ON DELETE SET NULL,
    composition_log TEXT,                          -- JSON: voices, mix params, music plan
    error           TEXT,
    render_attempts INTEGER NOT NULL DEFAULT 0,
    planned_at      TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now')),
    rendered_at     TEXT,
    aired_at        TEXT
);
CREATE UNIQUE INDEX idx_slots_seq    ON schedule_slots(seq);
CREATE INDEX        idx_slots_status ON schedule_slots(status);
CREATE INDEX        idx_slots_ready  ON schedule_slots(status, seq);  -- fast "next ready"

-- many-to-many audit: which tips/requests fed which slot
CREATE TABLE slot_tips (
    slot_id INTEGER NOT NULL REFERENCES schedule_slots(id) ON DELETE CASCADE,
    tip_id  INTEGER NOT NULL REFERENCES tips(id)           ON DELETE CASCADE,
    PRIMARY KEY (slot_id, tip_id)
);
CREATE TABLE slot_song_requests (
    slot_id         INTEGER NOT NULL REFERENCES schedule_slots(id) ON DELETE CASCADE,
    song_request_id INTEGER NOT NULL REFERENCES song_requests(id)  ON DELETE CASCADE,
    PRIMARY KEY (slot_id, song_request_id)
);

-- playout_state : singleton moving playhead (survives reloads)
CREATE TABLE playout_state (
    id              INTEGER PRIMARY KEY CHECK (id = 1),
    current_slot_id INTEGER REFERENCES schedule_slots(id) ON DELETE SET NULL,
    current_seq     REAL,
    offset_sec      REAL    NOT NULL DEFAULT 0,
    is_fallback     INTEGER NOT NULL DEFAULT 0 CHECK (is_fallback IN (0,1)),
    playing         INTEGER NOT NULL DEFAULT 0 CHECK (playing IN (0,1)),
    started_at      TEXT,
    updated_at      TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now'))
);

-- station_memory : singleton running-state doc (continuity)
CREATE TABLE station_memory (
    id          INTEGER PRIMARY KEY CHECK (id = 1),
    state       TEXT    NOT NULL DEFAULT '{}',
    updated_at  TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now'))
);
CREATE TABLE station_memory_events (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    kind        TEXT    NOT NULL CHECK (kind IN ('aired','caller','note','request')),
    slot_id     INTEGER REFERENCES schedule_slots(id) ON DELETE SET NULL,
    summary     TEXT,
    data        TEXT    NOT NULL DEFAULT '{}',
    created_at  TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now'))
);
CREATE INDEX idx_mem_events_kind ON station_memory_events(kind);

-- evergreens : phase-2.5 pre-rendered, in-world community announcements that
-- bridge buffer gaps instead of the plain ambient bed (rung 2 of the gap ladder).
-- Built once in batch (LLM script → ElevenLabs TTS → mp3), reused forever, rotated
-- least-recently-played so they never repeat back-to-back. Zero cost at gap-time.
CREATE TABLE evergreens (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    topic           TEXT,                          -- stable idempotency key (seed topic)
    title           TEXT,
    script          TEXT,                          -- the spoken announcement (emotion tags inline)
    voice_id        TEXT,                          -- ElevenLabs voice used
    audio_path      TEXT,                          -- relative to MEDIA_DIR (evergreens/<id>.mp3)
    duration_sec    INTEGER,
    status          TEXT    NOT NULL DEFAULT 'ready' CHECK (status IN
                      ('generating','ready','failed')),
    play_count      INTEGER NOT NULL DEFAULT 0,
    last_played_at  TEXT,
    created_at      TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now'))
);
CREATE INDEX idx_evergreens_rotation ON evergreens(status, last_played_at);

-- seed singletons (idempotent on fresh DB)
INSERT INTO station_context (id) VALUES (1);
INSERT INTO playout_state   (id) VALUES (1);
INSERT INTO station_memory  (id) VALUES (1);
