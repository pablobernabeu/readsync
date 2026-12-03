# NOTES-B: text, stimuli and the bundled sets

Implementer B, branch `impl/B`. These notes give the documentation pass what it needs after the merge. Each section says what changed, the facts the shared documentation must state and a proposed CHANGELOG sentence. **[breaks scripts]** and **[alters data]** mark sentences for the changelog's paragraph on behaviour that can break existing scripts or alter data (CHANGELOG.md:15, or :11 for the stimulus sets).

## Commits

| Commit | Subject | Findings |
|---|---|---|
| a633479 | Check the type of each value in a stimulus file | text-stimuli 3 |
| e59b1a9 | Check per-word frequency entries against the text | text-stimuli 4, docs-vs-code 4 |
| 0fd471b | Refuse unknown region roles, misspelt fields and conflicting questions | text-stimuli 6 |
| 77e8439 | Put stimulus text in NFC and keep no-break spaces on one line | text-stimuli 8 |
| 7ad84a3 | Build presentation lists that show one member of each pair | text-stimuli 2 |
| 22d6eeb | Match the length set's conditions on mean frequency | text-stimuli 5 |
| ecc246f | Add regions_at and deprecate region_at | engineering 18 (B's part) |
| bf52775 | Correct the passage docstrings and name what a region taps | prose 6, prose 12 (B's files) |
| 1acc3b7 | Clarify the stimulus README's notes on reuse, regimes and loading | text-stimuli 11, prose 13, prose 14 |
| 5638d40 | Cite the stimulus references as APA style sets them | references 6 (B's files) |
| 3aeef8c | Describe MECO's second wave and the Natural Stories realignment | references 5, text-stimuli 10 |
| 20ffb47 | Say that only load_stimulus_set checks field names | follow-up to text-stimuli 6 |

The two reference commits were requested by the coordinator during the round, after the separate reference check finished.

## Checks

- `ruff check .` and `mypy` pass.
- The full suite passed 184 tests before these changes and passes 249 now. tests/test_stimuli.py grew from 32 tests to 88 and tests/test_text.py from 5 to 14. Each behaviour change has a test that fails on the code before it.
- `node --test` in web-demo passes 17 tests after the change to the web demo's copy of the frequency set.
- No new test file was created.
- The stimulus build with wordfreq 3.1.1 is deterministic: two builds in scratch directories and the build in the worktree give byte-identical files. The reuse check reports no reused target. web-demo/public/stimuli/controlled_freq_en.json is byte-identical to stimuli/controlled_freq_en.json.

## 1. Value types in stimulus files (text-stimuli 3)

Facts for the documentation:

- Both loaders refuse an `id` that is neither a string nor an integer (a boolean is refused) and a `text` that is not a non-empty string. In 0.1.0, these were converted with `str()`: a null text was shown to the reader as "None", and a text of spaces became a trial with no words.
- `load_stimulus_set` refuses region bounds, a target's `word_index` and per-word `index` values that are not integers. In 0.1.0, a region start of 1.9 or `true` was read as word 1.
- It refuses region ids and question ids that are neither strings nor integers, and layers, roles and question texts that are not non-empty strings.
- A whole number written with a decimal point, such as `3.0`, counts as an integer, as in JSON Schema. pandas writes integer columns with missing cells that way.
- A per-word `zipf` must be a finite number or null. Before, it went through `float()`, so `"4.2"`, `true` and NaN loaded.

CHANGELOG **[breaks scripts]**: "`load_stimulus_set` and `load_passages` check the type of each value. Both refuse an `id` that is neither a string nor an integer and a `text` that is not a non-empty string, which 0.1.0 converted, showing a null text as 'None'. `load_stimulus_set` also refuses region bounds and word indices that are not integers, ids, layers, roles and question texts of the wrong type and per-word Zipf values that are neither finite numbers nor null. A whole number written with a decimal point, such as 3.0, counts as an integer."

## 2. Per-word frequency entries (text-stimuli 4, docs-vs-code 4)

Facts for the documentation:

- `load_stimulus_set` checks each entry of an item's `words` list against the text. `words` must be a list, and each entry an object whose `index` is an integer inside the passage. No index may appear twice.
- An entry's `text`, when given, must be the word at its index. Case, the Unicode normalisation form and leading or trailing punctuation are ignored, so the lookup form `pan` matches the token `pan.`.
- In 0.1.0, entries were keyed by index alone. A text edited without rebuilding its entries, or a list built with another tokenisation, loaded with Zipf values attached to the wrong words. Entries without an index were skipped, and a repeated index kept its last value.
- The error for a mismatch says that indices count the whitespace-separated words of the text from 0 and that the entries must be rebuilt when the text changes.
- The target's `word` is compared by the same rule, which also accepts an annotation that keeps only some of the token's punctuation. This is more lenient than before.
- All 1,067 per-word entries of the bundled sets pass.

CHANGELOG **[breaks scripts]**, replacing "and it refuses frequency indices outside the passage" at CHANGELOG.md:15: "and it checks each per-word frequency entry against the text. An entry's `index` must be an integer inside the passage that no other entry uses, and its `text`, when given, must be the word at that index, ignoring case, Unicode normalisation and surrounding punctuation. In 0.1.0, a text edited without rebuilding these entries loaded with its Zipf values attached to the wrong words."

## 3. Region roles, unknown fields and question fields (text-stimuli 6)

Facts for the documentation:

- A region's `role` must be `target` or `comparison`. A file that uses another role, such as `spillover`, no longer loads.
- In `load_stimulus_set`, a field whose name is close to that of a documented field missing from its object is refused as a misspelling, with a "did you mean" message. Examples are `rol` for `role` and, in an item, `region` for `regions`. The test is `difflib.get_close_matches` with a cutoff of 0.8.
- Any other unknown field is refused in a region or a question, whose fields are fixed. In an item or at the top level of the file, it is ignored with a `UserWarning` that points at the caller of `load_stimulus_set`.
- `load_passages` reads only `id` and `text` and ignores every other field, as before.
- An item gives either a `questions` list or a single `question` with its `answer`. Both together are refused, as is an `answer` without a `question` and a `question_position` of `before` on an item without questions. A null `question` and `answer`, as a spreadsheet writes them, mean no question.
- Each region and each question must be a JSON object.

CHANGELOG **[breaks scripts]**: "`load_stimulus_set` refuses a region role other than `target` or `comparison`. It refuses a misspelling of a documented field, such as `rol` for `role`, where 0.1.0 ignored the field and used its default. Any other unknown field is refused in a region or a question and ignored with a warning elsewhere. An item may no longer give both a `questions` list and a single `question`, an `answer` without a `question` or a `question_position` of `before` without questions."

## 4. Unicode normalisation and no-break spaces (text-stimuli 8)

Facts for the documentation:

- Both loaders put the text of each passage in Unicode NFC form, and `load_stimulus_set` also the text of each question. Target words and per-word texts are compared in NFC. Ids are not normalised.
- `interest_areas` refuses a word holding a character that does not take one cell of a fixed-width line. These are combining marks (Unicode category M), control, format, private-use and unassigned characters (category C, which includes the soft hyphen U+00AD and the zero-width space U+200B) and wide characters (East Asian width W or F, such as CJK ideographs). The error names the code point and suggests NFC.
- A session lays out every passage before the tracker connects, so such text fails before calibration. `interest_areas_to_csv` refuses it too. The session's `_lay_out` docstring (session.py:356 to 357, A1) could name this case beside the word too long for a line.
- `tokenise` still splits at every whitespace character, so word indices do not change. A word preceded only by no-break spaces (U+00A0, U+2007 or U+202F) has the new `Word.no_break_before` set. `interest_areas` moves such a run of words to a new line together, unless the run is longer than a line, in which case it wraps word by word.
- Word boxes change only for text that contained decomposed accents or no-break spaces. The boxes of every bundled passage are unchanged.

CHANGELOG **[alters data]** **[breaks scripts]**: "The stimulus loaders put text in Unicode NFC form, so a decomposed accent no longer widens its word's box by one cell. `interest_areas` refuses a word holding a character that does not take one cell of the layout, such as a combining mark, a soft hyphen, a zero-width space or a wide character. Words joined by no-break spaces keep their own indices and boxes but move to a new line together, and `Word` gains `no_break_before`. For text with decomposed accents or no-break spaces, the word boxes differ from those of 0.1.0, and so do the word and region events computed from them. The boxes of the bundled sets are unchanged."

For D: web-demo/public/js/app.js:326 splits a passage on `/\s+/` and joins the words with ordinary spaces, so a no-break space would not keep two words on one line in the browser demo. The bundled frequency set has no no-break space, so nothing changes now.

## 5. Presentation lists (text-stimuli 2)

Facts for the documentation:

- `StimulusSet.presentation_list(list_number, *, seed=None)` returns the items one participant reads. For items that share a `pair` label, with each pair's members ordered by condition, list n takes member (k + n) mod m of the k-th pair in file order, where m is the number of conditions.
- The conditions rotate across pairs and lists as in a Latin square. Each list shows every frame once, its condition counts differ by at most one, and lists 0 to m - 1 together show every item. `list_number` is taken modulo m, so a participant's running number can be passed directly.
- Items without a `pair` appear in every list. Only pairs advance the rotation, so fillers between pairs do not unbalance the conditions.
- The list is shuffled with `random.Random(seed)`. The default seed of None gives a different order on each call, and the session records the order in `session_start` as `planned`.
- It raises `ValueError` if two members of a pair share a condition or if the pairs do not all have the same conditions.
- Bundled sets: list 0 of the frequency set has 8 high-frequency and 7 low-frequency targets, and list 1 the reverse. List 0 of the length set has 9 long and 8 short targets, and list 1 the reverse. List 0 of the frequency set holds the members the browser demo shows (web-demo/public/js/stimuli.js), in another order.
- `StimulusSet.items`, `StimulusSet.passages()` and `load_passages` still return both members of every pair.

Documented claims to change:

- README.md:66, "load a stimulus file with `load_stimulus_set` and pass its `items` to `run_items`". For the controlled sets, this shows each frame twice in a row, and the second reading is primed. Suggested: "For annotated materials, load a stimulus file with `load_stimulus_set` and pass the items to `run_items` of a new session with its own log. For a set of matched pairs, such as the bundled controlled sets, pass `presentation_list(n, seed=...)`, which holds one member of each pair. For other sets, pass their `items`."
- ARCHITECTURE.md:12 stays true. It could also mention the lists: "Loads annotated reading materials from JSON, checks the annotation and builds presentation lists that show one member of each matched pair."

Example lines to switch after the merge (D's files):

- examples/webcam_session.py:28: import `load_stimulus_set` in place of `load_passages`.
- examples/webcam_session.py:53: replace `passages = load_passages(STIMULI)` with `items = load_stimulus_set(STIMULI).presentation_list(0, seed=1)`, with a comment that a study gives each participant a list number and a seed.
- examples/webcam_session.py:72: replace `session.run(passages)` with `session.run_items(items)`, because `run` takes passages and `run_items` takes stimulus items.
- examples/webcam_live_demo.py:48: import `load_stimulus_set` in place of `load_passages`.
- examples/webcam_live_demo.py, after :313: add `--list` (an integer, default 0) and `--seed` (an integer, default None).
- examples/webcam_live_demo.py:327: replace `passages = load_passages(args.stimuli)` with `passages = [item.passage for item in load_stimulus_set(args.stimuli).presentation_list(args.list, seed=args.seed)]`.
- examples/run_session.py:49 (C's file) uses the naturalistic set, which has no pairs, so its `items` need no change.

CHANGELOG (new features paragraph, CHANGELOG.md:7): "`StimulusSet.presentation_list(n, seed=...)` builds list n of a Latin square over a set's matched pairs. Each list holds one member of each pair, with the conditions rotated across pairs and lists, in an order fixed by the seed. The documentation and examples now use it for the controlled sets, whose matched pairs they presented in 0.1.0 with both members in a row."

## 6. The length set's frequency balance (text-stimuli 5)

Facts for the documentation:

- Three pairs changed. L08 is now pet/animal in a new frame, "The family left the pet/animal with a neighbour on Monday." (task/assignment before). L09 is now gap/distance in a new frame, "They measured the gap/distance between the two old posts." (plan/strategy before). L16 keeps aim as its short target and frame, with purpose as its long target (objective before).
- Before the change, the short targets averaged Zipf 4.94 and the long ones 4.77, a mean paired difference of +0.17 (t(16) = 2.29, p = .036), and the short target was the more frequent in 12 of 17 pairs. After it, the means are 4.88 and 4.85, a difference of +0.03 (t(16) = 0.43), with the short target the more frequent in 9 of 17 pairs.
- All 17 pairs still meet the criteria. The long target has at least three letters more than the short one and more syllables, and their Zipf values are at most 0.58 apart. No target recurs outside its own pair.
- The build prints the two means, warns when they differ by more than 0.1 and records them in the length set's `design` note. A pair exactly 0.6 apart, which float subtraction put just above the limit, is now kept, as stimuli/README.md documents.
- For comparison, the length set of 0.1.0 had 11 pairs, whose short targets averaged 5.04 and long ones 4.92 by the values in that file.

Documented claim now false: the reuse sentence at CHANGELOG.md:11 says that no target occurs "in another item of any set". The build skips the other member of the target's own pair. Suggested: "No target word, or regular inflection of it, occurs in a bundled item outside its own pair, and the build reports any that does."

CHANGELOG **[alters data]**, for the stimulus paragraph at CHANGELOG.md:11: "The short and long targets of the length set now have mean Zipf values of 4.88 and 4.85, so they are matched on average as well as within each pair. In 0.1.0, they averaged 5.04 and 4.92. The build prints the two means, warns when they differ by more than 0.1 and records them in the set's design note."

## 7. regions_at and region_at (engineering 18)

Facts for the documentation:

- `readsync.text.regions_at(regions, word_index)` returns every region containing a word, in annotation order.
- `region_at` still returns the first such region and now raises a `DeprecationWarning` that points to `regions_at`. It can be removed in a later release.

For other clusters:

- A1: export `regions_at` from src/readsync/__init__.py, in the `from .text import` block (lines 47 to 57) and in `__all__` (near line 86). Use it at session.py:266: `here = regions_at(regions, word_index)`.
- A2: use it at export.py:89: `here = regions_at(regions, area.word.index)`.
- D: the rest of engineering 18 lies in D's files and is not done here. In webcam/tracker.py, `_solve_3x3` (line 235) and `_fit_axis` (line 251) repeat `_linalg.solve` and `ridge_fit`. The finding reports results identical to `ridge_fit(design, target, 0.0)` over 2,000 random draws.
- D: webcam/calibration.py:33 and webcam/gaze.py:54 define the same `_median`, which `statistics.median` can replace.
- D: `MediaPipeIrisEstimator.feature` (webcam/tracker.py:560) has no caller.

CHANGELOG: "`regions_at` returns every region that contains a word. `region_at`, which returns only the first, is deprecated and warns when called."

## 8. Passage docstrings and what a region taps (prose 6, prose 12)

Facts: a `Passage` holds its id, text and words. `interest_areas(passage.words, layout)` derives the word boxes for a layout. A region is designed to tap one component of reading. Of the finding's two words, "tax" and "tap", I chose "tap", because it says the region engages the component without implying that it makes reading harder.

Documented claims to change:

- README.md:9: replace "each labelled with the component of reading it is built to load" with "each labelled with the component of reading it is designed to tap".
- ARCHITECTURE.md:11: "labelled by reading layer" stays true. For one wording throughout, it could read "multi-word `Region` spans labelled with the component of reading they are designed to tap".

## 9. The stimulus README's prose (text-stimuli 11, prose 13, prose 14)

stimuli/README.md now names what the sets do not contain and says that the reuse check skips the target's own pair. It calls OneStop's information-seeking reading a regime and says that a replication gives all of a participant's items the same `question_position`. Several overloaded sentences are split in two. No shared document repeats these sentences. The only related claim elsewhere is the reuse sentence at CHANGELOG.md:11, covered in section 6.

## 10. Citation style (references 6, B's files)

Facts:

- build_stimuli.py writes the page ranges of its journal citations with en dashes (977–990, 1176–1190, 372–422 and 45–50). A build from SUBTLEX-UK credits "SUBTLEX-UK (van Heuven et al., 2014)".
- The three sets were rebuilt with wordfreq 3.1.1. Only the four citation lines of each file changed, and the web demo's copy of the frequency set was updated to match.
- The text module's docstring cites "(Rayner et al., 2010, https://doi.org/10.3758/PBR.17.6.834)".
- stimuli/README.md lists the works in one parenthesis in alphabetical order.
- No test was added, because only the citation text changed and no code behaves differently.

CHANGELOG **[alters data]**, for the stimulus paragraph at CHANGELOG.md:11: "The citations in each bundled file give page ranges with en dashes, as APA style does."

## 11. MECO and Natural Stories (references 5, text-stimuli 10)

- stimuli/README.md now describes MECO's second wave and cites Siegelman et al. (2025) and Kuperman et al. (2025). The coordinator asked me to check "English among them" for the 660 English-reading participants of the second wave. Kuperman et al. (2025) report 16 samples from 13 first-language backgrounds, and one of them is the UK sample of English first-language readers (en_uk). The phrase holds, and the README says "English included", to match its sentence on the first wave.
- For Natural Stories, I used the wording of the text-stimuli 10 verifier. The shorter sentence in the reference report ("take them from the current repository") would mislead, because the current repository still holds per-word means computed with the old alignment. I checked this on the verifier's clone: `processed_wordinfo.tsv` matches the per-word means of the old reading times in all 10,256 rows and those of the corrected times in 2. `process_RTs.R`, which writes both files, was last changed in 2021.
- The README dates the correction to May 2025. The repository's notice says 12 May, and the commit (4700daa) is dated 13 May 2025, −0700.
- No reference entry is added for the realignment, because no publication describes it. No shared document mentions Natural Stories.

## Rejected and deferred

- Integral floats (text-stimuli 4 and docs-vs-code 4 proposed refusing an index of `1.0`): I followed the text-stimuli 3 verifier, who accepts them. One rule now covers every index, and refusing them would break files exported by pandas that 0.1.0 read correctly.
- Per-word Zipf values: neither proposal checked them. The check falls under text-stimuli 3, which concerns values that the loader converted without checking them.
- Null `question` and `answer`: the text-stimuli 6 fix refused the keys whenever present. I refuse only non-null values, so the null cells a spreadsheet writes still mean no question.
- Region and question entries must be objects. The text-stimuli 6 fix assumed they were, and a list or a string there would otherwise end in an `AttributeError`.
- Deferred: the `target` object and the `words` entries are not checked for unknown fields, because the text-stimuli 6 fix did not cover them. A misspelt `word_index` in a target still leaves the item without a target index, as in 0.1.0.
- Deferred: the set-level metadata (`name`, `language`, `license`, `source`, `citation` and `design`) is still read with `str()`, so a null name loads as "None". Text-stimuli 3 named only item-level values.
- The default seed of `presentation_list` stays None, as in the verifier's design. The session records the order in `session_start`, so an unseeded list can still be reconstructed.
- When the length set's means differ by more than 0.1, the build warns and carries on. By then it has written the frequency set, and stopping would leave a SUBTLEX-UK rebuild unfinished.
- Reporting the stale `processed_wordinfo.tsv` and `process_RTs.R` to the Natural Stories maintainers is outside this repository and was not done.
