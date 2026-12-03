# Methods & settings

How `fairly` normalizes metadata field values, what each knob does, and the
recommended settings per field type. This is the reference behind the summary in
the [README](../README.md).

## Contents
1. [Architecture](#1-architecture)
2. [The synonym-lustre method](#2-the-synonym-lustre-method)
3. [Abbreviation / short-token holdout](#3-abbreviation--short-token-holdout) (3.1: resolving acronyms from their definitions)
4. [ROR authority split](#4-ror-authority-split)
5. [Geocoding for place fields](#5-geocoding-for-place-fields)
6. [Deterministic cleaners](#6-deterministic-cleaners) (6.6: repairing extraction damage)
7. [Recommended HDBSCAN settings per use case](#7-recommended-hdbscan-settings-per-use-case)
8. [V-measure validation](#8-v-measure-validation)
9. [Field-path I/O](#9-field-path-io)
10. [Extending](#10-extending)

---

## 1. Architecture

Normalization runs in three tiers per field:

```
TIER 0  AUTHORITY INDICES (built once, reused)
        build_ror_index(dump) -> RorIndex        # name -> ROR id + display + geo
        nominatim_resolver()  -> resolve(place)  # place -> (country, city)

TIER 1  DETERMINISTIC CLEANING (per value, before any embedding)
        Cleaner([...steps]) -> cleaned string | None(drop)

TIER 2  GROUPING (per field)
        semantic:  embed -> HDBSCAN -> canonical, with holdout + optional authority split
        geocode:   resolve -> group by (country, city) -> "City, Country"
        => SynonymMap { variant -> canonical }
```

`Normalizer(FieldConfig)` orchestrates all three: `build()` cleans the value
counts, then groups them into a `SynonymMap`; `normalize(value, smap)` cleans a
raw value and maps it to its canonical (falling back if the cleaner drops it).

The two authorities (ROR, geocoding) are deliberately **not** embedding-based.
They inject real-world identity into a process an embedding gets wrong: an
embedding happily merges two different institutions that read alike, or two
different cities in the same country. The authority is the veto.

---

## 2. The synonym-lustre method

`fairly.cluster.synonym_lustre` is the semantic engine.

1. **Embed** the distinct cleaned terms with a SentenceTransformer
   (`Alibaba-NLP/gte-large-en-v1.5` by default), L2-normalized, batch size 256.
   Vectors are cached to disk keyed on `(cache_version, model_id, term_list)` — so
   a model change never silently reuses stale vectors.
2. **Cluster** the non-held-out terms with HDBSCAN:
   ```
   HDBSCAN(min_cluster_size=2, min_samples=1,
           cluster_selection_epsilon=eps,
           cluster_selection_method="leaf", metric="euclidean")
   ```
   Held-out terms (§3) keep label `-1` (noise) and map only to themselves.
3. **Split** each cluster by authority (§4) if one is configured.
4. **Choose a canonical** per (sub-)cluster: the **most frequent** variant, with
   the variant closest to the cluster centroid breaking ties among equally
   frequent ones. Frequency wins because the common surface form is the one users
   recognize; the centroid tie-break keeps the choice stable.
5. **Guard identity** (organization fields: `publisher`, `funderName`, `affiliation`).
   A member maps to the canonical only if the remap keeps every identifying word
   (`fairly.identity.changes_identity`). Members that fail form the next round, which
   picks its own most frequent canonical, until the cluster is used up. Without this a
   frequent generic name absorbs specific ones: in a 32k-poster corpus "Library &
   Researcher Information Services" became "Library", "The Hockaday School" became "The
   Hotchkiss School", and "Wroclaw University" became "Wroclaw University of Economics
   and Business", in about half of all affiliation remaps. The rules:
   - Stopwords (several languages), legal suffixes, address words and an acronym in
     parentheses ("(UCLA)") may be dropped or added.
   - Place words (`RorIndex.place_words`) may be dropped or added but never swapped:
     "Ohio State University" -> "Iowa State University" is blocked. Numbers and single
     letters follow the same rule: a street number may go, "Paris 1" -> "Paris 8" is
     blocked.
   - Any other word may not be dropped or added.
   - A name may not reduce to generic words only ("University", "Hospital", "State";
     `RorIndex.generic_words` plus a built-in list) while the other side has an
     identifying or place word: "Columbia University" -> "University" is blocked.
   - Words match after folding spelling variants: ae/oe/ue, -re/-er, plurals, the
     endings -ical, -ics, -ic, -ine, -al and -y, and generic words across languages
     ("Universitat" = "University", "Zentrum" = "Center"). Contractions match ("Dept.",
     "Lab", "Sci."), and so does a prefix abbreviation written with a period ("Inst.")
     or of at least 4 letters that ends in a consonant, is cut before a vowel and is not
     a generic word ("Univ", "Calif"). Stopwords, address words and place words never
     act as abbreviations, so "The" does not stand for "Theoretical". Word order is
     free.

   **Place and generic words** come from the ROR dump
   (`fairly.authorities.ror.identity_words_from_dump`). A word of a city, region or
   country name is a place word when it is in fewer than 500 organization names and at
   least 30% of the organizations named with it are located in a place of that name.
   "Antwerp" and "Stockholm" pass; "Harvard", "Emory", "National" and "State" do not. A
   country word located there at least 80% of the time has no frequency cap ("China",
   "Japan", "United States"), so country suffixes still merge; "New" and "South" stay
   identifying. A generic word is in at least 0.5% of all organization names. On ROR
   v2.15 the old rule (every country and region word, city words in fewer than 300
   names) let 30.7% of active organizations merge with another one; the new rules let
   6.1% merge, mostly through a dropped place word ("Antioch University Seattle" ->
   "Antioch University", which the ROR split covers when both are in ROR) and 1.6% that
   share an identical name. The cutoffs were picked on that measure and on which words
   pass: 300 to 1000 names gives 6.0% to 6.2%, 500 keeps "California" and "San" as
   place words and 1000 lets "South" in; the 30% location share lowers the rate by
   about 2 points against no share filter.

   Without place words (no ROR index, or a pickle from before 0.5.0) the guard is
   stricter and place suffixes do not merge; `Normalizer.build` warns. Each phrase is
   tokenized once and pair results are cached, so a 3,000 member cluster of mutually
   incompatible names takes seconds.

Only real remaps are stored (a term that is its own canonical is absent), so
applying a map is a cheap dict lookup that leaves unknown values untouched — it is
idempotent and safe to re-run.

**Why `min_cluster_size=2, min_samples=1, method="leaf"`.** We want *tight,
specific* synonym groups, not broad topical blobs. `min_cluster_size=2` lets a
pair of variants form a cluster (two spellings of one entity is the whole point);
`min_samples=1` keeps the density requirement minimal so singletons aren't
absorbed into a neighbour; `leaf` selection returns the smallest coherent leaves
of the condensed tree rather than large excess-of-mass clusters. Together they
bias toward precision — exactly what synonym collapsing needs.

**PCA** is available (`--pca-dims`) but off by default: reducing dimensions costs
the fine distinctions that keep similar-but-distinct entities apart. Use it only
when full-dimensional clustering is infeasible for a very large field, and keep
many dimensions.

---

## 3. Abbreviation / short-token holdout

A term is **held out of clustering** (mapped only to itself) when it is:

- shorter than **4 characters**, or
- an **all-caps single token** (an acronym: `ZHAW`, `MIDAS`, `UK`, `NASA`).

Short and all-caps tokens carry too little lexical signal for a sentence
embedding to place reliably, so left in the clusterer they attach to unrelated
short forms and get assigned a wrong representative — the observed failures were
`ZHAW → Z`, `LUH → HU`, `GTC → GT`. Holding them out is the single most important
precision guard for entity fields.

Held-out terms are still embedded (so an on-disk embedding cache stays valid);
they are simply masked out of the HDBSCAN input and rejoined as noise. The
threshold is configurable (`is_holdout(term, min_len=4)`).

> Trade-off: a legitimate acronym (`NASA`) will not be merged with its expansion
> (`National Aeronautics and Space Administration`). That is the intended
> precision-over-coverage stance — resolve acronyms with an authority or a
> controlled vocabulary, not with an embedding guess.

---

### 3.1 Resolving acronyms from their definitions (`fairly.acronyms`)

The holdout is right to keep `BTK` away from the embedding, but it leaves `BTK` and
`Bruton tyrosine kinase` as two values. In scientific text the resolution is usually
written down: authors define an acronym on first use, "Bruton tyrosine kinase (BTK)".
`definitions(text)` finds those with the Schwartz & Hearst (2003) algorithm: the long
form is the shortest run of words before the parenthesis whose letters match the short
form from right to left, with the first letter at the start of a word.
`count_definitions(texts)` counts, per (short form, long form), the texts that define it.

Most acronyms have more than one meaning somewhere in a large corpus. In PubMed titles
and abstracts (lower-cased) the definition pass finds 7,393,049 distinct (short form,
long form) pairs, 845,414 of them defined in at least three records, and a short form
often carries several. Shares below are of all of an acronym's definitions, with the
spellings of one meaning grouped as in step 1:

- `AMP`: adenosine monophosphate 43% (21 spellings), antimicrobial peptide 23%,
  ampicillin 9%;
- `EGFR`: epidermal growth factor receptor 55%, estimated glomerular filtration rate 35%;
- `DOX`: doxorubicin 88%, doxycycline 7%.

Mapping every definition chains such meanings together (in a first run, ampicillin,
amphetamine and amplitude ended up in one group through `AMP`). `acronym_map` therefore
maps an acronym only when one meaning dominates:

1. The long forms are grouped first, so spellings of one meaning count together: a long
   form joins the first more frequent one that the identity guard (§2) lets it map to.
   Case, punctuation, plurals and possessives fold this way ("Bruton's / Bruton /
   Brutons tyrosine kinase"); British and American spellings do not ("leukaemia",
   "leukemia"), and the semantic pass merges those. Two long forms with different
   `identity_of` ids (step 4) never share a group.
2. The largest group needs `min_share` (0.6) of the acronym's definitions, so `DOX`
   resolves to doxorubicin and `AMP` and `EGFR` stay as written. It also needs
   `min_texts` (3) texts; rarer definitions still count toward the share.
3. With `counts` (the field's value frequencies), the acronym is matched to the values
   it stands for (after `clean`, then ignoring case), and its definitions must cover
   `min_coverage` (0.1) of their occurrences. In a field whose case was lost, a
   word that is also an acronym (a lower-cased "fish" next to FISH, the hybridization
   assay) is mostly the word, and stays unmapped.
4. `identity_of` can name an authority id per term (a MeSH descriptor, a ROR id); no
   mapping joins two different ids.

The acronym and the dominant group's other spellings map to its most frequent long form;
`SynonymMap.meta` counts the acronyms left out as ambiguous, uncovered or conflicting.
Apply the acronym map before the semantic map, so the long form it produces is merged
with its other variants. Counting holds every distinct pair in memory (7.4 million for
PubMed); at that size count shards in parallel and add the Counters, or keep the counts
in a database: `acronym_map` takes any mapping.

## 4. ROR authority split

For organization fields (`affiliation`, `funderName`, org `publisher`s), an
embedding will merge lexically-close but distinct institutions. The
[Research Organization Registry](https://ror.org) resolves the ambiguity.

**Index** (`build_ror_index`, from a ROR v2 JSON dump): every org name is
normalized (`NFKD → ASCII → lowercase → [a-z0-9 ] → collapse`) into a
`name → ROR id` map, carrying the ROR display name and GeoNames location. A
normalized name that maps to **two different RORs is ambiguous and dropped**, so
it can never trigger a false split; names `< 3` chars or with no letter are
skipped.

**Split** (`RorAuthority.split`): within one semantic cluster, resolve each member
to a ROR id. If the cluster spans `≤ 1` distinct ROR it is returned intact.
Otherwise it is **partitioned per ROR**, and any member that resolves to no ROR is
assigned to the nearest per-ROR sub-group by embedding distance. Each sub-group
then gets its own canonical. This is what keeps *University of Washington* and
*Washington University* — near-identical strings — in separate entities.

The split can only ever *separate*, never *merge*, so an incomplete ROR index
degrades gracefully (fewer splits, never a wrong merge).

---

## 5. Geocoding for place fields

Location fields must not be embedded: `"Graz, Austria"` and `"Vienna, Austria"`
are near neighbours in embedding space ("a city in Austria") and would merge.

`geocode_synonyms` instead geocodes each distinct place string (via geopy's
Nominatim by default — 1 req/sec, cached to disk, `swallow_exceptions=True`) and
**groups by the resolved `(country_code, city)`**, canonicalizing to
`"City, Country"`. Variants of one place collapse; different cities in the same
country stay apart. Strings that do not resolve to both a city and a country are
left unmapped.

A geocoder answers every query with its best guess, so `nominatim_resolver` uses an
answer only when `verify_place` accepts it:

- it is a place (Nominatim class `place` or `boundary`), not a street, building or
  venue that carries the name ("Conference Location" is a social centre in Russia);
- one of its names appears in the text as whole words: its own, alternative, official,
  short or English name, or, when the text also names the country, a name in any language
  ("Wien" names Vienna; "CERN" does not name Chern, whose Italian name "Čern'" folds to
  "cern"); administrative wrappers are ignored ("City of Rochester", "Arlington County")
  and German transliterations match ("Goettingen");
- a village, suburb or other small place counts only when the text names its country or
  state ("Mars" alone is not the French village);
- a text that names no country is ambiguous, and stays as written, when the geocoder's next
  answers include a place it names in another country ranked within 0.15 importance of the
  best one ("Cambridge": England or Massachusetts);
- every country or US state the text names agrees with it ("Venice (Italy)" never
  becomes a place in Austria; "Georgia" allows both the country and the state; two-
  letter state codes count only as a comma-separated part, "Ithaca, NY").

The canonical is the verified place's own English name and country ("Milano" ->
"Milan, Italy"), never the region an address falls back to ("Pisa" -> "Tuscany"); an area
above a settlement keeps the name the text used ("Padova" -> "Padova, Italy").
Purely virtual locations ("Online", "Virtual conference", "Zoom") are never geocoded.
Everything that fails stays as written: a location left unnormalized is safer than one
moved to the wrong city.

You can inject any `resolve(place) -> {country, cc, city} | None` — a local
GeoNames dump, a commercial geocoder, or a test stub — instead of Nominatim.

---

## 6. Deterministic cleaners

Cleaners run **before** embedding. Each step transforms a string or returns
`None` to drop it as junk (the caller substitutes a field `fallback`, e.g. the
source repository). Compose them with `Cleaner([...])`; three presets ship:

- **`ORG_CLEANER`** (publishers/funders/affiliations): NFKC normalize → strip
  `"The publisher is …"` preambles and balanced surrounding quotes → drop URLs,
  placeholders, generic non-entities (`"a university"`), hedge phrases
  (`"not specified in the text"`, `"the authors"`) and author citations
  (`"… et al."`). No word-count cap — real institution names can be long.
- **`SUBJECT_CLEANER`** (keywords/subjects): light — keep short concepts (`AI`),
  drop only placeholders and letterless values.
- **`MINIMAL_CLEANER`** (rights/licenses): normalize whitespace, require a letter.
- **`TERM_CLEANER`** (scientific terms, NER entities): the subject cleaner plus
  `fold_possessive`, which drops the possessive 's the way MeSH names eponymous terms
  ("Alzheimer's disease" -> "Alzheimer disease", "Fisher's exact test" -> "Fisher exact
  test", "Graves' disease" -> "Graves disease"). It also folds the form a tokenizer leaves ("alzheimer ' s disease"); in an NER
  vocabulary over PubMed abstracts 133,392 entity forms had that shape, and a rule against
  one-letter words dropped every one of them. Prime notation ("5'-UTR") is kept, and so
  is a quoted word ("the 'cells' marker"). Not for organization names ("King's College
  London").

Notes that matter in practice:

- **Balanced-only unwrap.** Surrounding quotes are stripped only when they wrap
  the *whole* string, so `University of Campania "Luigi Vanvitelli"` (an internal
  quoted name) is left intact rather than mangled.
- **Word-boundary hedges.** Hedge phrases are anchored (`the image\b`) so a real
  name like `The IMAGEN Consortium` is not caught by `the image`.
- **Abbreviation-safe.** There is no "looks like a sentence because it has a
  period" rule — that wrongly killed `U.S. Environmental Protection Agency`. Use a
  word-count cap (`max_words`) only for known-noisy LLM output.

## 6.6 Repairing extraction damage (`fairly.repair`)

Values extracted from PDFs carry damage no cleaner can see as junk, because the text is
real. Three kinds are repaired, each without a model and each changing only the
damaged words:

- **Undecodable ligatures.** A font that draws "ti", "tt" or "ft" as one glyph with no
  Unicode mapping leaves U+FFFD. `repair_ligatures` fills each U+FFFD inside a word with
  the ligature letters (ti, tt, ft, fi, fl, ff, ffi, ffl, st, tf, th) that make a word of
  a vocabulary, the most frequent one, in the case of the surrounding letters. Build the
  vocabulary with `word_counts` from text people typed (repository titles, descriptions,
  keywords, authority names), never from the damaged extraction. A glyph at the end of a
  word can be a word split across a line ("Ins\ufffd tu\ufffd on"), so it is filled only
  when that makes a known word of six or more letters or a very common one ("multi" in
  "multi-band"); a two-letter stem only when it makes a very common word ("soft"),
  and a lone glyph (in a formula) is left alone.
- **Lost accents, scrambled capitals, doubled text.** `repair_from_reference` aligns the
  text's words with a reference that holds the same words in the same order, ignoring
  case and accents (U+FFFD stands for 1-3 letters). Only a word that lost accents or
  holds U+FFFD takes the reference's letters, in the text's own case; punctuation,
  spacing and every other word stay as extracted, so "King's College London" is not
  rewritten to a reference's "King’s", nor "healthcare" to "health care". A text that
  matches the whole reference and has scrambled capitals in two or more words
  ("AnalisE EpidemiolÓgica") takes the reference as it is. Bold type drawn twice
  ("VIAS VIAS AEREAS AEREAS") is read once first (`undouble`). An ambiguous match (the
  words occur twice in the reference) changes nothing.
- **Names in any script.** `has_word` accepts a token of two or more letters in any
  script, or two Han/Kana/Hangul characters, so a check meant to drop bare initials
  ("M., A") does not drop "李, 杰" or "Попова".

In the posters.science corpus (32,646 records) these repairs restored accents in
titles, subjects, publishers and affiliations from the deposit's own text and filled
undecodable ligatures in titles, captions and poster text.

---

## 6.5 Controlled-vocabulary normalization (licenses, codes)

Some fields are **not** free text with fuzzy synonyms — they are a *controlled
vocabulary* with a fixed set of canonical ids and many surface spellings: license
ids (SPDX / Creative Commons), country codes, units, resource types. For these,
embedding clustering is the **wrong** tool: two canonical ids can be nearly identical
strings but semantically opposite — `CC-BY-SA-4.0` (share-alike) vs `CC-BY-NC-4.0`
(non-commercial) — and an embedding merges them. The V-measure sweep (§8) shows this
directly: `rights` scores 0.82 under clustering, far below the entity fields.

The right tool is deterministic (`fairly.controlled.ControlledVocabulary`):

1. **Fold** each surface string to a key — strip diacritics, lowercase, drop every
   non-alphanumeric (`fold_key`): `CC BY 4.0` / `cc-by-4.0` / `CC_BY_4.0` → `ccby40`.
2. **Resolve** the key against the folded canonical set plus an explicit **alias map**
   for vernacular / version-less forms (`cc0`→`CC0-1.0`, `cc-by`→`CC-BY-4.0`,
   `Apache 2.0`→`Apache-2.0`), with an optional region-port strip (`cc-by-3.0-us`→`CC-BY-3.0`).

This never merges two different canonical ids, and resolves arbitrarily messy spellings
to one id. `fairly.licenses` ships a ready SPDX/CC vocabulary + a `classify()`
allowed/blocked/unknown policy; the `rights` preset uses it (`strategy="controlled"`).

```python
from fairly.licenses import LICENSES, classify
LICENSES.normalize("CC BY 4.0")     # -> "CC-BY-4.0"
classify("cc-by")                    # -> "allowed"
classify("CC-BY-NC-ND-4.0")          # -> "blocked"

from fairly import ControlledVocabulary   # roll your own (country codes, units, ...)
cc = ControlledVocabulary(["US", "GB", "DE"], aliases={"USA": "US", "United States": "US"})
cc.normalize("u.s.a.")               # -> "US"
```

> Real-world note: on the posters.science corpus, this exact approach reclassified
> ~6,100 license values that a plain whitelist match had missed (`CC BY 4.0` never
> matching the hyphenated `CC-BY-4.0`) — the single highest-impact normalization fix.

---

## 7. Recommended HDBSCAN settings per use case

`cluster_selection_epsilon` (`eps`) is the main dial: larger = more aggressive
merging. The fixed HDBSCAN params (`min_cluster_size=2, min_samples=1,
method="leaf"`) suit all these fields; only `eps`, `holdout` and `authority`
change. The `eps` values below are **V-measure validated** (§8) — each sits on its
field's optimal plateau — but re-tune for your own corpus, since the sensitive
regime is data *density*, not the sparse gold.

| Field type | eps | Holdout | Authority | Why |
|---|---:|:---:|:---:|---|
| **publisher** | 0.30 | yes | ROR | Diverse population (repositories, journals, universities, agencies). Distinct names sit far apart, so a *looser* eps safely collapses format variants; ROR split protects the org-name tail. |
| **funderName** | 0.07 | yes | ROR | **Homogeneous** — nearly every value is "science funder" boilerplate, so everything is close in embedding space and a loose eps cross-merges different countries' agencies. Needs a **tight** eps *and* ROR split. |
| **affiliation** | 0.07 | yes | ROR | Many near-identical institution strings; tight eps + holdout + ROR is the strongest guard against cross-institution merges. |
| **subject / keyword** | 0.10 | yes | — | Concepts, not entities, and no authority to fall back on — keep eps tight so distinct topics don't conflate; rely on holdout for acronyms (`AI`, `ML`). |
| **rights / license** | — | — | — | **Do not cluster.** A controlled vocabulary (§6.5) — `strategy="controlled"` with `fairly.licenses.LICENSES`. Clustering can't keep `CC-BY-SA` and `CC-BY-NC` distinct. |
| **geoLocationPlace** | — | — | geocode | Do **not** embed places. Geocode + group by `(country, city)`. |

Rules of thumb:

- **Homogeneous field → tighter eps + an authority.** The more alike the values
  look, the more the embedding over-merges, and the more you need ROR/geocoding.
- **Diverse field → looser eps is safe**, because distinct entities are already
  far apart.
- **Always keep holdout on for entity/keyword fields** — it is cheap insurance
  against the acronym failure mode.
- When unsure, err **tight** and let coverage come from a second pass; over-merge
  is the expensive, hard-to-detect mistake.

---

## 7.5 Preflight: can *any* eps work?

`validate` (§8) answers "which eps is least bad". It does not answer the prior
question: **is there an eps that works at all**, or is this field one where no
threshold can separate the cases and you need an authority or a controlled
vocabulary?

That has a closed-form answer and costs one embedding pass. A single distance
threshold can satisfy a gold set only if every pair that *must merge* is closer
than every pair that *must not*. With `within` as the largest distance inside
any true group and `between` as the smallest distance across two groups, a
workable eps exists exactly when `within < between`.

```bash
fairly preflight --gold funder_gold.tsv --preset funderName
```

```
preflight for funderName: NOT SEPARABLE. No eps can satisfy this gold set; margin -0.559.
  The requirements interleave: something that must merge is further apart than
  something that must not. Tuning eps trades one error for the other. Use an
  authority (ROR) or a controlled vocabulary for this field.
  furthest must-merge pair   0.582  'FIC NIH HHS' vs 'Fogarty International Centre'
  closest must-separate pair 0.023  'National Health and Medical Research Council'
                                    vs 'National Medical Research Council'
  574 clusterable terms, 142 groups, 113 of which must merge
```

That is a real result on 601 funder-name variants. An acronym and its expansion
for **the same** organisation sit 0.582 apart, while two **different** national
funders — Australia's NHMRC and Singapore's NMRC — sit 0.023 apart. There is no
threshold between them, and the two offending pairs are named so you can see it
rather than infer it.

Without this, the symptom is misleading: a sweep over an inseparable field
produces a **flat** V-measure curve (identical at every eps from 0.03 to 0.20 in
the case above), which reads as "this field is robust to eps" when it actually
means "eps is not the lever here". Run preflight first; if it says NOT SEPARABLE,
skip the sweep and reach for §4 (ROR) or §6.5 (controlled vocabulary).

Held-out terms (§3) are excluded from the analysis, since a threshold is never
applied to them. Exit status is `2` when no threshold can work, so CI can gate
on it. A thin positive margin is flagged too: the window exists but a corpus
denser than the gold set may close it.

---

## 8. V-measure validation

Choosing `eps` by eye does not scale. `fairly.validate` turns it into a number.

Give it a **gold set** — surface variants each labelled with their true canonical
entity (`variant<TAB>true_canonical`, or a JSON `{variant: canonical}`). A few
hundred hand-labelled rows per field is plenty. `sweep_eps` embeds the variants
exactly as the normalizer would, clusters them across a range of `eps`, and scores
each clustering against the gold labels with
`sklearn.metrics.homogeneity_completeness_v_measure`:

- **homogeneity** — each predicted cluster contains only one true entity →
  penalizes **over-merge** (the costly direction here);
- **completeness** — all variants of a true entity land in one cluster →
  penalizes **under-merge**;
- **V-measure** — their harmonic mean; pick the `eps` that maximizes it.

**Noise handling.** HDBSCAN labels some points `-1`. We explode each noise point
into its own singleton cluster before scoring, so an over-cautious `eps` that
leaves many points unclustered is penalized on completeness rather than silently
ignored — matching how the normalizer treats noise (a noise term maps only to
itself).

```bash
fairly validate --gold gold/affiliation.tsv --preset affiliation --field affiliation
#    eps   homogeneity  completeness  v_measure  clusters
#   0.05      0.945         0.973        0.959       12   <- plateau
#   0.40      0.945         0.973        0.959       12   <- plateau
#   0.50      0.864         0.970        0.914       10   <- homogeneity starts dropping
#   0.60      0.540         0.954        0.689        5   <- over-merge cliff
#   best: eps=0.05  v_measure=0.959
```

### Validation results (reference gold sets)

The `gold/` directory ships a small curated gold set per field (true synonym
groups mixed with adversarial near-misses — `University of Washington` vs
`Washington University`, US-NSF vs China-NSFC vs Swiss-SNSF, CC-BY vs CC-BY-SA).
Sweeping `eps` from 0.05 to 1.0 against them:

| Field | Ceiling V-measure | Optimal eps plateau | Over-merge cliff | Preset eps |
|---|---:|:---:|:---:|---:|
| `funderName` | 1.000 | 0.05 – 0.50 | 0.60 | 0.07 |
| `subject` | 1.000 | 0.05 – 0.30 | 0.40 | 0.10 |
| `publisher` | 0.986 | 0.05 – 0.40 | 0.50 | 0.30 |
| `affiliation` | 0.959 | 0.05 – 0.40 | 0.50 | 0.07 |
| `rights` | 0.819 | 0.05 – 0.20 | 0.30 | 0.08 |

What this tells us:

- **The preset `eps` values all sit on their field's optimal plateau** — validated,
  not just chosen by hand.
- **`eps` is insensitive while entities are well separated** (the flat plateau).
  It only bites near the *cliff*, or at real-corpus **density**, where many more
  variants pack the embedding space closer together. That density is why
  `funderName` / `affiliation` are kept tight at 0.07 even though the sparse gold
  tolerates far more — and why the cliff is a *ceiling*, not a target.
- **`rights` is the weak field (0.82)** *under clustering* — which is why the `rights`
  preset does **not** cluster; it uses the controlled vocabulary (§6.5). The embedding cannot cleanly separate
  `CC-BY-SA 4.0` / `CC-BY-NC 4.0` / `CC-BY 3.0` — near-identical strings, different
  licenses. For licenses, prefer a controlled-vocabulary map (SPDX / Creative
  Commons ids) over embedding clustering.
- Reproduce with `fairly validate --gold gold/<field>.tsv --preset <field>`.

Re-run whenever the corpus, the field, or the embedding model changes, and record
the chosen `eps` in your config. A gold set also doubles as a regression guard:
watch homogeneity, not just V-measure — a drop there means new over-merges.

---

## 9. Field-path I/O

`fairly.io` reads values out of records and writes them back:

- **CSV / TSV** — the path is the column name (scalar strings).
- **JSON array / JSON-Lines** — a dotted path that traverses nested dicts and
  lists; a segment ending in `[]` iterates a list. Examples:
  `publisher.name`, `fundingReferences[].funderName`,
  `creators[].affiliation[].name`, `subjects[].subject`.

`collect_counts(records, path)` builds the frequency Counter the Normalizer needs;
`map_values(record, path, fn)` rewrites leaves in place — a list item whose `fn`
returns `None` is removed, a scalar leaf is set to the returned value.

For very large corpora, collect counts by streaming records, build the map once,
then apply it file-by-file (the map is small and reusable).

---

## 10. Extending

- **New field** — construct a `FieldConfig` (or add to `fairly.presets.PRESETS`)
  with a strategy, `eps`, cleaner, holdout and authority. Validate its `eps`.
- **New authority** — implement `.split(idxs, phrases, emb) -> list[list[int]]`
  (see `fairly.authorities.base.Authority`) — e.g. an ISNI or Wikidata resolver —
  and pass it to `Normalizer.build(authority=...)`.
- **New cleaner step** — any `str -> str | None` callable slots into a `Cleaner`.
- **Different embedding model** — set `FieldConfig.embedding_model`; the cache key
  includes the model id, so vectors won't be confused across models.
