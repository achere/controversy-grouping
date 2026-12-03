# Picking real controversies for the explainer

This brief is for an LLM agent. Follow the steps in sequence. Run every
command from the repository root.

Design: [`docs/superpowers/specs/2026-12-03-explainer-real-data-design.md`](../docs/superpowers/specs/2026-12-03-explainer-real-data-design.md)

## 1. Goal

Make the explainer deck and playground from real controversies.

1. Pick 15 controversies from one business group. They must match the
   profile in step 6.
2. Propose the correct grouping (the events). Show it to the user.
3. Get the user's confirmation of the grouping.
4. Build the deck and the playground.

The confirmed grouping is the correct answer. The deck counts every mistake
against it.

## 2. Rules

- Connect to `EXPLAINER_SOURCE_URL` only in read-only transactions.
- Do not write to the source database. Do not write to the copy schema.
- Only `explainer/build.sh` writes. It writes only to the schema
  `explainer_<name>`. Do not run your own SQL that writes.
- Do not commit, push, upload or publish `explainer/datasets/<name>/`. Git
  ignores this folder. Do not change that.
- Do not edit `demo.json` or the files in `out/`. If a check fails, change
  the picks.
- Do not run `build.sh sweep` before the user confirms the grouping.
- Do not drop the scratch schema. Give the user the command (step 12).
- Do not write a number like `0.5` in a label, an event name or the wording.
  The deck tests read it as a setting value and fail the build.

`<name>` is the dataset name. Use lowercase letters, digits and `_` only, for
example `acme_2024`.

## 3. Setup

### Tools

- `uv` (Python), Go, Node 22 or later (`npm`), `psql`.
- LibreOffice, for `deck.pdf`. If it is not in `/Applications`, set
  `SOFFICE` to its `soffice` binary. Without it, `render` writes no PDF.

### Environment

The user opens the port-forward to the Postgres instance. Podman is not used.

| Variable | Value |
|---|---|
| `EXPLAINER_SOURCE_URL` | The database with the copy of the production controversy data. |
| `EXPLAINER_SOURCE_SCHEMA` | The schema in that database that holds the copy. |
| `EXPLAINER_SCRATCH_URL` | The database that gets the scratch schema `explainer_<name>`. It can be the same as `EXPLAINER_SOURCE_URL`. |
| `EMBED_MODEL` | Copy from the production pipeline's environment. Default: `text-embedding-3-large`. |
| `EMBED_DIMENSIONS` | Copy from the production pipeline's environment. |
| `EMBED_MAX_TOKENS` | Copy from the production pipeline's environment. Default: `8191`. |
| `EMBED_API_BASE_URL`, `EMBED_API_KEY` | Optional. Set them only if step 10 says that an embedding is stale. |

The three `EMBED_*` values must be the values that production embedded with.
The content hash covers them. If one value is different, all 15 hashes do not
match and step 10 fails at check 1 or check 5.

Ask the user for these values. Do not guess them.

### Test the connections

Open the source in read-only mode:

```sh
PGOPTIONS='-c default_transaction_read_only=on' psql "$EXPLAINER_SOURCE_URL"
```

In that session, find the pgvector schema and set the search path:

```sql
SELECT extnamespace::regnamespace FROM pg_extension WHERE extname = 'vector';
SET search_path TO <copy schema>, <pgvector schema>;
SET enable_indexscan = off;   -- exact nearest neighbours, not the HNSW index
SELECT to_regclass('controversies'), to_regclass('controversy_embeddings');
SELECT embed_dimensions, count(*) FROM pipeline_runs
 WHERE embed_dimensions IS NOT NULL GROUP BY 1;
```

- Both `to_regclass` values must name tables in the copy schema.
- The dimensions in `pipeline_runs` must equal `EMBED_DIMENSIONS`.

Then test the scratch database:

```sh
psql "$EXPLAINER_SCRATCH_URL" -c "SELECT has_database_privilege(current_user, current_database(), 'CREATE'), (SELECT extnamespace::regnamespace FROM pg_extension WHERE extname = 'vector')"
```

- The first value must be `t`. The user must be able to create a schema.
- The second value must not be empty. pgvector must be installed.

If a test fails, stop and tell the user what failed.

### Make the dataset folder

```sh
mkdir -p explainer/datasets/<name>
```

## 4. Find a business group

Use the read-only session from step 3.

```sql
SELECT c.bg_rmpm_id, max(c.bg_rmpm_name) AS name,
       count(*) AS records, count(e.controversy_id) AS embedded
  FROM controversies c
  LEFT JOIN controversy_embeddings e ON e.controversy_id = c.id
 GROUP BY c.bg_rmpm_id
 ORDER BY embedded DESC
 LIMIT 30;
```

Pick a group with many embedded records, so that you can find all the roles.
If the user names a group, use it.

## 5. Explore

All 15 records must come from the same business group. Use only records that
have an embedding.

Find records by words in the title:

```sql
SELECT id, title FROM controversies
 WHERE bg_rmpm_id = <bg> AND title ILIKE '%<word>%'
 ORDER BY id LIMIT 50;
```

The nearest neighbours of one record in its business group (similarity: 1 is
the same meaning):

```sql
SELECT c.id, round((1 - (e.embedding <=> q.embedding))::numeric, 3) AS sim, c.title
  FROM controversy_embeddings e
  JOIN controversies c ON c.id = e.controversy_id
  JOIN controversy_embeddings q ON q.controversy_id = <id>
 WHERE e.bg_rmpm_id = <bg> AND e.controversy_id <> <id>
 ORDER BY e.embedding <=> q.embedding
 LIMIT 20;
```

The similarity of two records:

```sql
SELECT 1 - (a.embedding <=> b.embedding) AS sim
  FROM controversy_embeddings a, controversy_embeddings b
 WHERE a.controversy_id = <id1> AND b.controversy_id = <id2>;
```

Read the body of a record before you put it in an event:

```sql
SELECT title, body FROM controversies WHERE id = <id>;
```

The model reads the title and the body, with the company name removed.
Similarity values from the production model are lower than you may expect.
Compare them with each other, not with a fixed number.

## 6. Pick to the profile

The deck needs this shape. `build.sh check` enforces it.

| Role | Records | What to look for |
|---|---|---|
| Problem event | 3 | One event, told in clearly different words. Slide 2 lists the three titles. |
| Trap event | 2 | A different event, near the problem event in meaning (for example the same occasion, the same week, the same people). The Loose setting must put the two events in one group. |
| Under-merge event | 3 | One event. One of the three records uses words that are different enough that the Strict setting keeps it apart. |
| Other events | 3, 2, 1, 1 | Ordinary events. The two events with 1 record stand alone. |
| Compare | 3 records | Anchor and close: two records of the problem event, with high similarity. Far: a record of another event, with lower similarity to the anchor. Best: the far record shares a name or a topic word with the anchor. |

- Totals: 15 records, 7 events, one business group.
- Event sizes: 3, 3, 3, 2, 2, 1, 1.
- Two records are in the same event only if they report the same real-world
  event. Same topic is not enough.
- Labels: 30 characters or fewer. A label is the short name on the map.
- Compare titles: the anchor, close and far titles, without the company name,
  are 65 characters or fewer. Slides 3 and 4 quote them on one line.
- Problem titles: the three full titles are 90 characters or fewer. Slide 2
  quotes them.
- Do not use `discussion`. It needs a panel of people, and real data has none.

Worked example: `explainer/datasets/hlgd/selection.json`. In it:
- `apology` is the problem event: three outlets report one apology.
- `livestream` is the trap event: the same hearing, one day earlier.
- `pay` is the under-merge event: "2017 pay rose 54%" uses other words than
  "Pay jumps to $8.7M".
- Compare: 1287 and 1297 are two apology titles. 1230 is a pay title. Both
  1287 and 1230 name Zuckerberg, but they report different events.

## 7. Write `selection.json`

Write `explainer/datasets/<name>/selection.json`:

```json
{
  "source": {"kind": "postgres", "bg_rmpm_id": 1234},
  "wording": {
    "record": "controversy",
    "records": "controversies",
    "subject": "Acme",
    "grouped_by": "our team"
  },
  "events": [
    {"key": "recall", "color_slot": 0, "name": "Acme recalls the X200 heater (March 2024)"}
  ],
  "records": [
    {"id": 98765, "event": "recall", "label": "Heater recall"}
  ],
  "roles": {
    "problem": "recall",
    "trap": "fine",
    "under_merge": "strike",
    "compare": {"anchor": 98765, "close": 98770, "far": 98801}
  }
}
```

(The example shows one event and one record. Your file lists 7 events and 15
records.)

- `events[].key`: a short word, used only in this file.
- `events[].color_slot`: 0 to 6. Use each number one time.
- `events[].name`: what happened, in one line. You can add a date in
  brackets at the end, for example "(March 2024)".
- `records[].event`: the event key. This is the correct answer.
- `wording`:

  | Key | Required | Write |
  |---|---|---|
  | `record`, `records` | yes | `"controversy"`, `"controversies"` |
  | `records_described` | no | A longer form for the source line, for example `"recorded controversies"`. Default: `records`. |
  | `subject` | yes | The company name as the audience says it. The deck writes "15 controversies about <subject>". |
  | `grouped_by` | yes | Who confirmed the grouping, for example `"our team"`. The deck writes "grouped by <grouped_by>". Ask the user. |
  | `credit` | no | The end of the source line. Leave it out for internal data. |
  | `far_reason` | no | Why the far pair can look alike, for example `"both name the CEO"`. Slide 3 writes "Different events, <far_reason>: farther apart". Leave it out if there is no clear reason. |
  | `trap_reason` | no | Why the trap pair can look alike, for example `"same hearing"`. The slide 8 notes use it. |

## 8. Run the check

```sh
explainer/build.sh check <name>
```

It reads the source only. It takes seconds. Each `FAIL` line tells you what to
change. Change the picks and run it again until it shows `0 failure(s)`.

| Failure | Change |
|---|---|
| a format error | Correct `selection.json` (step 7). |
| `record … is not in the source` | Correct the id. |
| `record … is in business group …` | Pick only from one business group. |
| `record … has no embedding` | Pick another record. The pipeline has not processed it. |
| `event sizes are …` | Move or replace records to get 3, 3, 3, 2, 2, 1, 1. |
| `colour slots must be …` | Use 0 to 6, each one time. |
| `roles.… must have … records` | Problem 3, trap 2, under-merge 3. |
| `roles.compare.…` | Anchor and close in the problem event, far in another event. |
| `… more similar to its far record …` | Pick a closer close record or a farther far record. |
| `the label of … has … characters` | Make the label shorter. |
| `the title of … has … characters` | Pick another record with a shorter title. You cannot edit a title. |
| `the title of … has the number …` | Pick another record. A slide quotes this title. |
| `roles.discussion …` | Remove `discussion`. |

Warnings are predictions. Fix them if you can:
- `event … is nearer the problem event than the trap event`: Loose can merge
  the wrong pair. Pick a trap event nearer the problem event, or move that
  other event farther away.
- `the under-merge event's weakest pair is stronger …`: Strict can split the
  problem event first. Pick an under-merge record with more different words.

The report also prints the similarity matrix and, for each record, its
nearest record in another event. Use them to choose.

## 9. Show the user the grouping

Show the user:
1. Each event: its name, then the full title of each record.
2. The roles: the problem, trap and under-merge events, and the three compare
   records.
3. The wording values.

Ask: "Is this grouping correct?" Then stop. Wait for the answer.

- If the user changes the grouping, change `selection.json`, run step 8
  again, and show the new grouping.
- Continue only after the user confirms.

## 10. Run the sweep

```sh
explainer/build.sh sweep <name>
```

It runs the check again, then:
1. Creates the schema `explainer_<name>` in `EXPLAINER_SCRATCH_URL`.
2. Copies the 15 records and their stored embeddings into it.
3. Runs the pipeline over a grid of the two knobs (default 12 × 12).
4. Writes `explainer/datasets/<name>/demo.json`.

It stops on a failed build check. Change the picks, not the code.

| Failure | Change |
|---|---|
| a guard: `refusing`, `resolves to`, `idx_embeddings_hnsw`, `tuning_marker`, `holds business groups` | Stop. Tell the user. Do not work around a guard. |
| `ingest -stage=… exited …` | Read the Go output above it. If it is a connection or permission error, tell the user. |
| `check 1: records without an embedding` | Set the `EMBED_*` values from production (step 3). If the user agrees, set `EMBED_API_BASE_URL` and `EMBED_API_KEY` to re-embed. |
| `check 5: … does not reproduce its content_hash` | `EMBED_MODEL`, `EMBED_DIMENSIONS` or `EMBED_MAX_TOKENS` is not the production value. Ask the user. |
| `no run finds a duplicate without a wrong merge` | The events are too near each other. Pick events that are more different. |
| `no run finds every duplicate pair` | One event has a record that is too far from the others. Pick a nearer record. |
| `presets are not three different runs`, `recall must rise …` | Make the under-merge record more different, or run again with `STEPS=16`. |
| `loose has no wrong merges`, `loose has no mixed group`, `check 4: …` | Pick a trap event nearer the problem event. |
| `strict splits no event` | Make the under-merge record more different. |
| `check 6: the close pair (…) does not pass …` | Pick a closer close record. |
| `check 6: the close pair passes … but is not an edge …` | Pick another close record. |
| `check 6: the far pair …` | Pick a farther far record. |
| `check 2: …` | Stop. Tell the user. This is a pipeline error, not a pick error. |

Warnings:
- `the over-merge shown at Loose is …, not the trap pair`: the deck shows
  another pair and leaves out `trap_reason`. Pick a nearer trap event, or
  accept it.
- `the under-merge shown at Strict is …`: the deck shows another event. Accept
  it, or make the under-merge record more different.

If you change the grouping, go back to step 9.

## 11. Render

```sh
explainer/build.sh render <name>
```

It writes `deck.pptx`, `deck.pdf` and `playground.html` into
`explainer/datasets/<name>/out/`, then runs the tests on them. All tests must
pass.

Then:
1. Convert each PDF page to an image and look at all 9 pages. Look for text
   that overflows its box, labels that touch, and lines that wrap badly.
2. Open the playground. Press 1, 2 and 3. Move each knob to both ends. Put
   the pointer on a dot and read the panel.
3. Tell the user what you checked and what you found. Give the paths of the
   three files.

If a label or an event name is too long on a slide, make it shorter in
`selection.json`. If a title is too long, pick another record: titles come
from the source. Then run steps 8, 10 and 11 again.

## 12. Cleanup

The scratch schema stays after the build. When the user does not need it,
give the user this command:

```sh
psql "$EXPLAINER_SCRATCH_URL" -c 'DROP SCHEMA explainer_<name> CASCADE'
```

Do not run it yourself unless the user tells you to.
