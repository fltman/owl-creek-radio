# Owl Creek Radio — Suno Production Sheet

Copy-paste prompts for batch-building KOWL's audio in the **Suno official UI**
(Custom mode). Each entry gives a **Title**, **Lyrics**, and **Music Style**:

- **Title** → the song title field.
- **Lyrics** → the lyrics box. `[Instrumental]` means toggle **Instrumental ON** and
  leave lyrics empty.
- **Music Style** → the "Style of Music" box. **Each style is complete — paste as-is.**

**Workflow:** generate 2–3 takes, keep the best, trim to length, export MP3/WAV →
drop in `backend/data/media/music/imports/` → tag via the **Music Library** admin
panel or `python scripts/batch_music_import.py` with the listed `role` + `mood`.

> Roles for import: `station_id` · `jingle` · `bed` · `stinger` · `track`.
> The station world is legally-distinct — all lyrics original, no real brands/names.
> Every style carries KOWL's fingerprint (tape-saturated, plate reverb, woody,
> lo-fi vintage, nocturnal) so the whole station sits in one consistent sound.

---

## §A — Station jingles & idents

### A1. The Owl Call  ·  role `station_id` · mood `eerie` · ~5s
**Title:** The Owl Call
**Lyrics:**
```
[soft sung, slow, drenched in reverb]
K... O... W... L
```
**Music Style:**
```
Eerie a cappella station logo, single close breathy female voice over a soft synth pad and a low owl-hoot drone, Julee Cruise dream-pop tone, a falling minor third resolving upward, slightly flat tuning, heavy plate reverb, tape-saturated lo-fi AM-radio warmth, woody, mono, very short station jingle
```

### A2. Ninety-Nine Point Three  ·  role `station_id` · mood `warm-but-uncanny` · ~8s
**Title:** Ninety-Nine Point Three
**Lyrics:**
```
[doo-wop close harmony, slow, dreamy]
Owl Creek Radio...
ninety-nine point three
```
**Music Style:**
```
1950s doo-wop vocal sting, three-part close harmony, brushed snare, vibraphone shimmer, upright bass, warm mid-century (The Flamingos / Roy Orbison), tape hiss, heavy plate reverb, lo-fi mono AM-radio warmth, ends on a held chord, very short station jingle
```

### A3. Fog Roll Bumper  ·  role `bed` · mood `dreamy` · ~20s · loopable
**Title:** Fog Roll Bumper
**Lyrics:** `[Instrumental]`
**Music Style:**
```
Dark ambient drone bed, low cello, distant sawmill hum, a single delayed water-drip, wind through firs, Tim Hecker / Badalamenti atmosphere, no melody, no drums, nocturnal slow-burning dread, tape-saturated lo-fi warmth, heavy plate reverb, woody, mono, seamless loop
```

### A4. Damn Fine  ·  role `jingle` · mood `nostalgic-uncanny` · ~6s
**Title:** Damn Fine
**Lyrics:**
```
[cheerful 1950s jingle trio, bright]
Damn... fine... cof-fee!
```
**Music Style:**
```
Bright sincere 1950s diner radio jingle, ukulele, brushed drums, vibraphone, cheerful trio vocals, mid-century advertising, a touch too earnest, final note bends slightly flat and rings too long, tape-saturated lo-fi AM-radio warmth, heavy plate reverb, woody, mono, very short station jingle
```

### A5. Lantern Road Sounder  ·  role `stinger` · mood `industrial-nocturne` · ~7s
**Title:** Lantern Road Sounder
**Lyrics:** `[Instrumental]`
**Music Style:**
```
Dark ambient transitional stinger, a slowed mechanical thunk pitched into a heartbeat pulse, fluorescent-light hum, a wordless hummed lullaby fragment buried deep in reverb, industrial nocturne, Bohren & der Club of Gore slowness, no words, tape-saturated lo-fi warmth, woody, mono, very short
```

> **Not Suno (made in-app):** *Still Here* caretaking ident (ElevenLabs spoken line over the
> Fog Roll bed) and the *2:53 time-stop* clock sting (ffmpeg sound design).

---

## §B — The Roadhouse Hour (the songs the station plays · role `track`)

Slow, dreamy, nocturnal — dream-pop, noir torch, slow surf, doo-wop ballad, dusty
Americana. These are what the DJ talks over and dedicates to callers.

### B1. Lantern Road  ·  mood `dreamy` · dream pop
**Title:** Lantern Road
**Lyrics:**
```
[Verse]
The fog comes up the valley like it's looking for my door
I left the porch light burning, like I've done a hundred nights before
[Chorus]
And the radio keeps playing, somewhere down the road
Stay a little longer — you don't have to go
[Verse 2]
There's coffee on the burner and the dark is coming down
Owls in the cedars, and the lake don't make a sound
[Outro]
Stay a little longer... you don't have to go
```
**Music Style:**
```
Dreamy reverb-drenched dream pop, breathy female vocal, slow tempo, shimmering tremolo guitar, soft brushed drums, warm bass, Beach House / Julee Cruise / Mazzy Star, hypnotic and tender, tape-saturated lo-fi vintage warmth, plate reverb, nocturnal, mono-leaning
```

### B2. Cherry Pie at Three  ·  mood `melancholy` · noir torch ballad
**Title:** Cherry Pie at Three
**Lyrics:**
```
[Verse]
The booth in the back is always free
He used to sit and wait for me
The clock above the counter stopped
At ten to three, and never dropped
[Chorus]
So pour me one more, dark and slow
I've got nowhere left to go
[Bridge]
The pie's still warm, the night is long
The jukebox only knows sad songs
```
**Music Style:**
```
Smoky noir torch jazz ballad, sultry female croon, brushed drums, upright bass, vibraphone, muted trumpet, late-night lounge, Julee Cruise / Angelo Badalamenti, very slow, intimate, tape-saturated lo-fi warmth, heavy plate reverb, nocturnal, mono-leaning
```

### B3. Black Lake  ·  mood `eerie` · slow surf instrumental
**Title:** Black Lake
**Lyrics:** `[Instrumental]`
**Music Style:**
```
Slow reverb-soaked surf instrumental, tremolo-picked clean electric guitar, twangy and mournful, brushed drums, deep spring reverb, Chris Isaak / Santo & Johnny, desolate and dreamy, nocturnal, tape-saturated lo-fi vintage warmth, woody, mono-leaning, no vocals
```

### B4. If You're Still Awake  ·  mood `tender` · mid-century doo-wop ballad
**Title:** If You're Still Awake
**Lyrics:**
```
[Verse]
If you're still awake out there tonight
Lay your head against the window light
[Chorus]
I'll be here, I'll be near
Till the morning makes us disappear
[Verse 2]
The town's asleep, the streets are bare
But I can feel you out there, somewhere
```
**Music Style:**
```
Slow mid-century doo-wop ballad, close three-part harmony, lead tenor, triplet piano, brushed drums, upright bass, 1950s prom-night slow dance, Roy Orbison / The Flamingos, wistful, tape hiss, heavy plate reverb, lo-fi vintage mono warmth, nocturnal
```

### B5. Sawmill Lullaby  ·  mood `slow-burning dread` · dark ambient Americana
**Title:** Sawmill Lullaby
**Lyrics:**
```
[hummed, wordless, distant, half-asleep]
mm... mmm... mm-mm...
[whispered]
hush now... the night shift's humming...
```
**Music Style:**
```
Dark ambient Americana, sparse lap-steel drones, distant industrial hum, a wordless hummed lullaby, no drums, glacial tempo, Timber Timbre / Mark Lanegan stillness, ominous and consoling, tape-saturated lo-fi warmth, deep reverb, woody, nocturnal, mono-leaning
```

### B6. The Last Waltz in Glassfall  ·  mood `wistful` · slowed country waltz
**Title:** The Last Waltz in Glassfall
**Lyrics:**
```
[Verse · 3/4 time, slow]
One more turn around the floor
Before they lock the diner door
[Chorus]
We danced where the cedars lean
To a song nobody's ever seen
[Verse 2]
The band's gone home, the lights are low
But the record won't let go
```
**Music Style:**
```
Slowed vintage country waltz, 3/4 time, weeping pedal steel, brushed drums, upright bass, warm baritone lead, Cowboy Junkies / Roy Orbison, ghostly ballroom, very slow, melancholy, tape-saturated lo-fi vintage warmth, plate reverb, woody, nocturnal, mono-leaning
```

### B7. Tremolo Heart  ·  mood `nocturnal` · tape-saturated 1950s pop
**Title:** Tremolo Heart
**Lyrics:**
```
[Verse]
My tremolo heart still beats for you
Across the static, through and through
[Chorus]
Oh, the night is wide and the night is deep
And I'll be yours before I sleep
[Bridge]
Every dial I turn comes back to this —
The shape of your unfinished kiss
```
**Music Style:**
```
Tape-saturated 1950s pop crooner ballad, big dramatic male voice, tremolo guitar, lush strings, triplet feel, grand plate reverb, Roy Orbison / Chris Isaak, swelling and heartbroken, slow, lo-fi vintage mono warmth, woody, nocturnal
```

### B8. Smoke in the Booth  ·  mood `intimate` · reverb torch
**Title:** Smoke in the Booth
**Lyrics:**
```
[Verse · half-whispered]
Smoke in the booth, your coat on the chair
The neon outside dyeing the air
[Chorus]
Don't say a word, just let it play
We've got until the night gives way
```
**Music Style:**
```
Slow intimate reverb-drenched torch / dream pop, whisper-close mixed-gender vocals, minimal drum-machine pulse, deep reverb guitar, Cigarettes After Sex / Mazzy Star, narcotic, late-night, very slow, tape-saturated lo-fi vintage warmth, nocturnal, mono-leaning
```

### B9. Cedar & Rain  ·  mood `hypnotic` · minimalist piano & cello
**Title:** Cedar & Rain
**Lyrics:** `[Instrumental]`
**Music Style:**
```
Minimalist nocturnal instrumental, sparse felt piano, bowed cello, faint rain and room tone, long pauses, Tim Hecker / contemporary ambient classical, fragile and dreamlike, no drums, tape-saturated lo-fi warmth, deep reverb, woody, mono-leaning, no vocals
```

### B10. Roadhouse, 3 A.M.  ·  mood `slow-burning dread` · doom-jazz lounge
**Title:** Roadhouse, 3 A.M.
**Lyrics:** `[Instrumental]`
**Music Style:**
```
Glacial doom-jazz lounge instrumental, smoky tenor saxophone, brushed drums at a crawl, upright bass, Rhodes, vibraphone, Bohren & der Club of Gore, narcotic and menacing, very slow, heavy plate reverb, tape-saturated lo-fi warmth, woody, nocturnal, mono-leaning, no vocals
```

### B11. Dust on the Needle  ·  mood `melancholy` · dusty Mazzy Star ballad
**Title:** Dust on the Needle
**Lyrics:**
```
[Verse]
There's dust on the needle, dust on the door
Dust on the love we don't talk about anymore
[Chorus]
And the night keeps turning, slow and blue
I keep this record spinning just for you
```
**Music Style:**
```
Dusty, narcotic slowcore ballad, hazy female vocal, slide guitar, tambourine, organ drone, Mazzy Star / Hope Sandoval / Cowboy Junkies, washed-out, very slow, tape-saturated lo-fi vintage warmth, plate reverb, woody, nocturnal, mono-leaning
```

### B12. Don't Drive Home Yet  ·  mood `tender` · lifting dream pop (request-friendly)
**Title:** Don't Drive Home Yet
**Lyrics:**
```
[Verse]
Don't drive home yet, the fog's too low
Stay for one more on the radio
[Chorus]
Let it carry you, let it hold you near
The morning's miles from here
[Bridge]
Headlights fading down the lane
Come back inside, out of the rain
```
**Music Style:**
```
Warm dream pop with a gentle lift, breathy mixed vocals, chiming reverb guitar, soft brushed drums, melodic bass, Beach House, hopeful but haunted, mid-slow tempo, lush plate reverb, tape-saturated lo-fi vintage warmth, nocturnal, mono-leaning
```

---

## §C — Show beds (instrumental, duck under speech · role `bed`)

These play *under* the hosts. Keep them sparse, no strong melody, loop-friendly.

### C1. Bulletin Bed  ·  mood `tense ambient` · for The Midnight Bulletin (news)
**Title:** Bulletin Bed
**Lyrics:** `[Instrumental]`
**Music Style:**
```
Tense ambient underscore, low sustained synth pad, faint heartbeat pulse, distant short-wave static, a single recurring piano note, Badalamenti newsroom-at-midnight unease, no melody, no drums, tape-saturated lo-fi warmth, deep reverb, woody, nocturnal, mono-leaning, loopable, no vocals
```

### C2. After the Lights (bed)  ·  mood `dread-soaked twin-peaks jazz` · for the talk hour
**Title:** After the Lights (bed)
**Lyrics:** `[Instrumental]`
**Music Style:**
```
Dread-soaked slow jazz bed, vibraphone, brushed drums whispering, upright bass walking slowly, smoky Rhodes, Angelo Badalamenti / Twin-Peaks lounge, hypnotic, very slow, deep plate reverb, tape-saturated lo-fi warmth, woody, nocturnal, mono-leaning, loopable, no vocals
```

### C3. Fog Report (bed)  ·  mood `dreamy ambient drone` · for the weather
**Title:** Fog Report (bed)
**Lyrics:** `[Instrumental]`
**Music Style:**
```
Dreamy ambient drone, warm analog pad, soft glassy bells, gentle wind, no rhythm, Julee Cruise / Stars of the Lid, tender and weightless, bedtime, tape-saturated lo-fi warmth, deep reverb, nocturnal, mono-leaning, loopable, no vocals
```

### C4. Damn Fine (under-score)  ·  mood `vintage AM` · under the commercials
**Title:** Damn Fine (under-score)
**Lyrics:** `[Instrumental]`
**Music Style:**
```
Light vintage 1950s AM-radio under-score, soft ukulele, vibraphone, brushed drums, cheerful but faded, mid-century advertising bed, a touch melancholy under the cheer, tape-saturated lo-fi warmth, plate reverb, woody, mono, loopable, no vocals
```

---

## §D — Made in-app (not Suno)

- **Still Here ident** — ElevenLabs spoken line ("You're still awake. So are we. This is KOWL.") over **A3 Fog Roll Bumper**, A1 Owl Call tucked underneath.
- **2:53 time-stop sting** — ffmpeg sound design (out-of-phase clock ticks stopping on a chime).
- **Fallback / ambient bed** — synthesized in-app (phase 2) so gaps never go silent;
  a Suno **A3 Fog Roll Bumper** can replace it for extra richness once imported.
