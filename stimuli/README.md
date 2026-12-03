# Stimuli

Reading materials for readsync, stored as JSON with word-level frequency annotation. Every Zipf value is looked up from a frequency source when the files are built, so none is entered by hand, and `build_stimuli.py` regenerates all three files. The bundled values come from the wordfreq package (Speer, 2022), which makes the sets usable for development. A study that registers SUBTLEX-UK (van Heuven et al., 2014) as its frequency norm rebuilds them from a locally supplied export, which is not redistributed here:

```bash
python stimuli/build_stimuli.py --subtlex path/to/SUBTLEX-UK.txt
```

## Sets

`controlled_freq_en.json` is a word-frequency set. The two members of each pair are the same sentence with a different target word, and the two targets have the same number of letters, so frequency is the property deliberately varied. A high-frequency target has a Zipf value of at least 4.5 and a low-frequency target at most 3.6. The two targets of each pair belong to the same semantic category, such as two drinks, two buildings or two people, and the frame was written to suit both. The set has 15 pairs, and each target is annotated as a one-word region with the layer `vocabulary`.

`controlled_length_en.json` is the matching word-length set. The long target in each pair has at least three letters more than the short one, and their Zipf values are no more than 0.6 apart. Across pairs, the short and long targets have mean Zipf values of 4.88 and 4.85. In every pair, the long target also has more syllables, so the set contrasts length in letters and in syllables together. The two targets of each pair are close in meaning, though only some are synonyms. The set has 17 pairs, and each target is annotated as a one-word region with the layer `decoding`.

The controlled sets hold constant only what they were built to hold constant. Other properties of the chosen words, such as morphological complexity, are not controlled, and neither plausibility in the frame nor predictability has been normed. Predictability affects reading times separately from frequency (Shain, 2024), so the targets' predictability in their frames should be normed, by cloze or with a language model, before either contrast is analysed. A word read twice in a session is affected by repetition. The build therefore reports any target word, or an inflection of it, that occurs in the text or questions of a bundled item outside the target's own pair. Compounds that contain a target, such as 'farmhouse' for 'house', are not detected. The current sets contain no reused target, whether inflected or not, and no such compound.

A participant should read one member of each pair, because a frame read twice primes the second reading. `StimulusSet.presentation_list(n, seed=...)` returns list `n` of a Latin square that rotates the conditions across pairs, shuffled in an order fixed by the seed. Lists 0 and 1 together show every item once. Both sets have an odd number of pairs, so the conditions differ by one item in each list. List 0 of the frequency set has eight high-frequency targets and seven low-frequency ones, and list 1 the reverse. Passing every item to a session, as `items`, `passages()` and `load_passages` would, shows each frame twice in a row. The controlled sets carry no comprehension questions, so a study that needs an attention check should add items that do.

The frequency and length effects on fixation durations differ between readers. Both are larger in readers with weaker verbal skills (Kuperman & Van Dyke, 2011) and in dyslexic readers (Hawelka et al., 2010). An individual reader's length effect has also proved more reliable across sessions than their frequency effect (Haller et al., 2026). The sets are small, so estimates for a single reader will be noisy.

`naturalistic_en.json` holds short passages of neutral connected prose for practice and for global reading measures, each with a yes/no comprehension question and its answer. No lexical property is controlled in them, and they carry no annotated regions.

Each file is released under [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/), as it states, because its Zipf values come from wordfreq, whose data are distributed under that licence. The sentences, passages and questions are original and are also released on their own under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). wordfreq's English data include subtitles from OpenSubtitles and the freely available SUBTLEX-US (Brysbaert & New, 2009) and SUBTLEX-UK (van Heuven et al., 2014) lists. Each file credits these three sources and wordfreq. The licence section of wordfreq's documentation lists its other sources. The bundled files were built with wordfreq 3.1.1. Its changelog records no change to the data since the cited 3.0.2 release, so the values are those of that release.

## Format

A stimulus file is JSON with study metadata (`name`, `language`, `license`, `source`, `citation` and `design`) and an `items` list. Each item has an `id` and `text`, and may carry a `condition`, a `pair` label, a `target` (`word_index`, `word`, `zipf` and `length`), per-word `words` (`index`, `text` and `zipf`), multi-word `regions` and comprehension `questions`. The members of a matched pair share a `pair` label. Word indices count the item's whitespace-separated words from 0, with any punctuation kept on its word, so a corpus tokenised differently must be re-indexed when it is converted. The `text` of a `words` entry is the word at its `index`, and it may leave out the word's punctuation or differ from it in capitalisation.

A region is `{"id", "start", "end", "layer", "role"}`, with `start` and `end` as word indices and `end` exclusive. `layer` names the component of reading that the region is designed to tap. It is free text agreed per study: the bundled sets use `vocabulary` and `decoding`, and a study of sentence integration might add `integration`. `role` is `target`, the default, or `comparison`, which marks a region matched to a target region to control for length and position. The bundled sets have target regions only.

A question is `{"id", "text", "answer", "kind", "region"}`, where `kind` is `literal` or `inferential` and `region` names the region it probes. An item gives either a `questions` list or a single `question` with its `answer`, which loads as a one-question list. Questions are asked after the passage. An item-level `question_position` of `before` also shows them before the passage, as in the information-seeking regime of the OneStop corpus (Berzak et al., 2025; Malmaud et al., 2020). It is refused on an item without questions. OneStop assigns each participant to one regime, so a replication gives all of a participant's items the same `question_position`.

`readsync.load_stimulus_set` and `readsync.load_passages` check a file when they load it, so a malformed set is caught before a session starts. Each `id` must be a string or an integer, and each `text` a string that is not blank. `load_stimulus_set` also checks the annotation, whose region bounds and word indices must be integers. A whole number written with a decimal point, such as `3.0`, counts as an integer. Layers, roles and question texts must be strings that are not blank, and each per-word Zipf value a number or null. Spans, region references, the target word and each per-word frequency entry are checked against the text, so a text edited without rebuilding its annotation is refused. An optional field of an item that is null counts as absent, as does a null `citation`, because a spreadsheet export writes null for an empty cell.

In `load_stimulus_set`, a field whose name is close to that of a documented field missing from its object, such as `rol` for `role` or `word_idx` for `word_index`, is refused as a misspelling. Any other unknown field is refused in a region or a question. In a `target`, it is kept among the item's `properties`. At the top level of the file, in an item and in a `words` entry, it is ignored with a warning, so extra per-word annotation such as surprisal still loads. Both loaders put the text of each passage, and `load_stimulus_set` the text of each question, in Unicode NFC form. An accented letter is then one character, and takes one cell of the layout, whether it was typed precomposed or decomposed. `load_stimulus_set` returns the full annotation, and `load_passages` the passages of every item, both members of each pair included.

## Rebuilding

```bash
pip install -e ".[stimuli]"
python stimuli/build_stimuli.py
```

The script writes all three files, records the frequency source in each file's `source` field, with the wordfreq version or the SUBTLEX-UK file name, and cites that source. Frequency pairs whose targets miss the thresholds, and length pairs that are too close in length or too far apart in frequency, are dropped with a message. The build prints the mean Zipf values of the short and long targets, warns if they differ by more than 0.1 and records them in the length set's design note. A word missing from the frequency source is written with a null Zipf value, and a pair whose target is missing is dropped. A build from SUBTLEX-UK labels its files CC BY 4.0, which then covers only the sentences, passages and questions. Each such file asks the reader to check the export's terms before redistributing its Zipf values. The browser demo keeps a copy of `controlled_freq_en.json` in `web-demo/public/stimuli/`, and a test fails if the two differ, so copy the rebuilt file there too.

## Adding published corpora

Published reading corpora load through the same functions once converted to this format. None is bundled here.

Natural Stories (Futrell et al., 2021) is a set of ten English stories with self-paced reading times. It is distributed under CC BY-NC-SA 4.0, whose non-commercial term does not fit the MIT licence of the code or the CC BY-SA 4.0 licence of the bundled sets, so fetch it from its repository under its own terms. In May 2025, its maintainers corrected the self-paced reading times in `naturalstories_RTS/processed_RTs.tsv`, which had been misaligned with the words by one position. The texts did not change. The per-word means in `processed_wordinfo.tsv` and the script `process_RTs.R`, in the same folder, still use the old alignment. Take reading times from the corrected `processed_RTs.tsv` and compute any per-word means from it.

GECO (Cop et al., 2017) records eye movements during the reading of Agatha Christie's novel The Mysterious Affair at Styles (Cop et al., 2015). Its bilingual participants read half of the novel in their first language, Dutch, and half in English. The novel was first published in 1920 and is in the public domain in the United States, but it remains in copyright in the United Kingdom and the European Union until the end of 2046. The Dutch translation is a separate work with its own rights, so check the position in your jurisdiction before redistributing either text.

MECO (Kuperman et al., 2023; Siegelman et al., 2022) is a multilingual eye-tracking corpus of text reading. Its first wave has first-language data in thirteen languages and English data from readers of twelve first languages, English included. The English first-language readers serve as a control for the eleven groups who read English as a second language. The second wave added first-language data from 654 readers of thirteen languages, seven of them new to the corpus (Siegelman et al., 2025). It also added English data from 660 readers of thirteen first languages, English included (Kuperman et al., 2025). In the first-language component, each text is followed by four yes/no comprehension questions, which this format represents directly. In the second-language component, each text is followed by two multiple-choice questions with four options each. This format cannot represent them, because its answers are yes or no. The data and materials of both waves are on OSF under CC BY 4.0, so they can be converted and redistributed with attribution. The first-language component is at https://doi.org/10.17605/OSF.IO/3527A and the second-language component at https://doi.org/10.17605/OSF.IO/Q9H43.

## References

Berzak, Y., Malmaud, J., Shubi, O., Meiri, Y., Lion, E., & Levy, R. (2025). OneStop: A 360-participant English eye tracking dataset with different reading regimes. *Scientific Data*, *12*(1), Article 1995. https://doi.org/10.1038/s41597-025-06272-2

Brysbaert, M., & New, B. (2009). Moving beyond Kučera and Francis: A critical evaluation of current word frequency norms and the introduction of a new and improved word frequency measure for American English. *Behavior Research Methods*, *41*(4), 977–990. https://doi.org/10.3758/BRM.41.4.977

Cop, U., Dirix, N., Drieghe, D., & Duyck, W. (2017). Presenting GECO: An eyetracking corpus of monolingual and bilingual sentence reading. *Behavior Research Methods*, *49*(2), 602–615. https://doi.org/10.3758/s13428-016-0734-0

Cop, U., Drieghe, D., & Duyck, W. (2015). Eye movement patterns in natural reading: A comparison of monolingual and bilingual reading of a novel. *PLOS ONE*, *10*(8), Article e0134008. https://doi.org/10.1371/journal.pone.0134008

Futrell, R., Gibson, E., Tily, H. J., Blank, I., Vishnevetsky, A., Piantadosi, S. T., & Fedorenko, E. (2021). The Natural Stories corpus: A reading-time corpus of English texts containing rare syntactic constructions. *Language Resources and Evaluation*, *55*(1), 63–77. https://doi.org/10.1007/s10579-020-09503-7

Haller, P., Ding, C., Stegenwallner-Schütz, M., Reich, D. R., Koncic, I., Makowski, S., & Jäger, L. A. (2026). Replicate me if you can: Assessing measurement reliability of individual differences in reading across measurement occasions and methods. *Cognitive Science*, *50*(1), Article e70121. https://doi.org/10.1111/cogs.70121

Hawelka, S., Gagl, B., & Wimmer, H. (2010). A dual-route perspective on eye movements of dyslexic readers. *Cognition*, *115*(3), 367–379. https://doi.org/10.1016/j.cognition.2009.11.004

Kuperman, V., Schroeder, S., Acartürk, C., Agrawal, N., Alexandre, D. M., Bolliger, L. S., Brasser, J., Campos-Rojas, C., Drieghe, D., Filipović Đurđević, D., Gadelha de Freitas, L. V., Goldina, S., Ibáñez Orellana, R., Jäger, L. A., Jóhannesson, Ó. I., Khare, A., Kharlamov, N., Knudsen, H. B. S., Kristjánsson, Á., … Siegelman, N. (2025). New data on text reading in English as a second language: The Wave 2 expansion of the Multilingual Eye-Movement Corpus (MECO). *Studies in Second Language Acquisition*, *47*(2), 677–695. https://doi.org/10.1017/S0272263125000105

Kuperman, V., Siegelman, N., Schroeder, S., Acartürk, C., Alexeeva, S., Amenta, S., Bertram, R., Bonandrini, R., Brysbaert, M., Chernova, D., Da Fonseca, S. M., Dirix, N., Duyck, W., Fella, A., Frost, R., Gattei, C. A., Kalaitzi, A., Lõo, K., Marelli, M., … Usal, K. A. (2023). Text reading in English as a second language: Evidence from the Multilingual Eye-Movements Corpus. *Studies in Second Language Acquisition*, *45*(1), 3–37. https://doi.org/10.1017/S0272263121000954

Kuperman, V., & Van Dyke, J. A. (2011). Effects of individual differences in verbal skills on eye-movement patterns during sentence reading. *Journal of Memory and Language*, *65*(1), 42–73. https://doi.org/10.1016/j.jml.2011.03.002

Malmaud, J., Levy, R., & Berzak, Y. (2020). Bridging information-seeking human gaze and machine reading comprehension. In R. Fernández & T. Linzen (Eds.), *Proceedings of the 24th Conference on Computational Natural Language Learning* (pp. 142–152). Association for Computational Linguistics. https://doi.org/10.18653/v1/2020.conll-1.11

Shain, C. (2024). Word frequency and predictability dissociate in naturalistic reading. *Open Mind*, *8*, 177–201. https://doi.org/10.1162/opmi_a_00119

Siegelman, N., Schroeder, S., Acartürk, C., Ahn, H.-D., Alexeeva, S., Amenta, S., Bertram, R., Bonandrini, R., Brysbaert, M., Chernova, D., Da Fonseca, S. M., Dirix, N., Duyck, W., Fella, A., Frost, R., Gattei, C. A., Kalaitzi, A., Kwon, N., Lõo, K., … Kuperman, V. (2022). Expanding horizons of cross-linguistic research on reading: The Multilingual Eye-movement Corpus (MECO). *Behavior Research Methods*, *54*(6), 2843–2863. https://doi.org/10.3758/s13428-021-01772-6

Siegelman, N., Schroeder, S., Bao, Y. B., Acartürk, C., Agrawal, N., Bolliger, L. S., Brasser, J., Campos-Rojas, C., Drieghe, D., Filipović Đurđević, D., Goldina, S., Ibáñez Orellana, R., Jäger, L. A., Jóhannesson, Ó. I., Khare, A., Kharlamov, N., Knudsen, H. B. S., Kristjánsson, Á., Lee, C. E., … Kuperman, V. (2025). Wave 2 of the Multilingual Eye-Movement Corpus (MECO): New text reading data across languages. *Scientific Data*, *12*(1), Article 1183. https://doi.org/10.1038/s41597-025-05453-3

Speer, R. (2022). *rspeer/wordfreq: v3.0* (Version 3.0.2) [Computer software]. Zenodo. https://doi.org/10.5281/zenodo.7199437

van Heuven, W. J. B., Mandera, P., Keuleers, E., & Brysbaert, M. (2014). SUBTLEX-UK: A new and improved word frequency database for British English. *Quarterly Journal of Experimental Psychology*, *67*(6), 1176–1190. https://doi.org/10.1080/17470218.2013.850521
