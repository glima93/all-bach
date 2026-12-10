# All Bach

An open archive of recordings of Johann Sebastian Bach, catalogued by BWV number, with links to where each recording can be heard.

The pilot covers the Well-Tempered Clavier (BWV 846–893), the Goldberg Variations (BWV 988), Bach's music for unaccompanied strings (the Sonatas and Partitas for solo violin, BWV 1001–1006, and the Cello Suites, BWV 1007–1012) the Brandenburg Concertos (BWV 1046–1051), the Orchestral Suites (BWV 1066–1070), the Violin Concertos (BWV 1041–1045) the Harpsichord Concertos (BWV 1052–1065), the English Suites (BWV 806–811), the French Suites (BWV 813, 814, 816 and 817 so far), the Partitas (BWV 825–830), the Inventions and Sinfonias (BWV 772–801), the Italian Concerto and French Overture (BWV 971 and 831), the Art of Fugue (BWV 1080), the Musical Offering (BWV 1079) and the Sonatas for violin and harpsichord with the other violin sonatas (BWV 1014–1018 and 1021–1024 so far), the Sonatas for viola da gamba and harpsichord (BWV 1028 and 1029 so far), the Flute Sonatas and Partita (BWV 1013 and 1030–1035), the Trio Sonatas (BWV 1036–1040), the Works for lute (BWV 995, 996 and 998–1000 so far), the Toccatas (BWV 910–916) the Fantasias, Preludes and Fugues for keyboard (BWV 894–909, 917–923 and 944–962) the Little Preludes (BWV 924–943), the concerto transcriptions for keyboard (BWV 972–987) and the Sonatas, Variations and Capriccios (BWV 963–967, 969 and 989–994 so far) the Preludes and Fugues for organ (BWV 531–542 and 544–551 so far), the Eight Short Preludes and Fugues (BWV 553–560), the other suites and pieces for keyboard (BWV 818–823, 832–834, 836–839, 844 and 845 so far) the Toccatas, Fantasias and other free works for organ (BWV 561–583, 585, 586, 588–591 and 1121 so far), the Trio Sonatas for organ (BWV 525–530) the concerto transcriptions for organ (BWV 593, 597 and 598 so far) the Orgelbüchlein (BWV 600–644 so far), the Schübler Chorales (BWV 645–650) the Great Eighteen Chorale Preludes (BWV 652–659, 661–663 and 665–668 so far) Clavier-Übung III (BWV 552, 669–676, 678–689 and 802–805 so far) the Kirnberger Chorale Preludes (BWV 690–713), the Chorale Partitas and Variations (BWV 766–771), the other chorale preludes for organ (BWV 714–750, 752–765, 1085 and 1128), the Neumeister Chorales (BWV 1090–1120), the Four-part Chorales (BWV 250–438 so far), the Schemelli Songbook (BWV 439–453 and 455–507), the Songs, Arias and Quodlibet (BWV 508–517 and 519–524), the Canons (BWV 1072–1078, 1086 and 1087), the later additions and fragments (BWV 1081–1083, 1088, 1089 and 1122–1127), the Mass in B minor (BWV 232), the Magnificat (BWV 243 and 243a) and the Passions (BWV 244–247, with the St Luke Passion of doubtful authorship and reconstructions of the lost St Mark Passion) the Oratorios (the Christmas, Easter and Ascension Oratorios, BWV 248, 249 and 11), the Motets (BWV 225–231 and 118) the Missae breves and mass movements (BWV 233–242) the Secular Cantatas (BWV 201–216) and the Church Cantatas (BWV 1–10, 12–99, 101–117, 119–159, 161–200 and the doubtful 217–222 so far). That is 10,027 recordings, most of them imported from [MusicBrainz](https://musicbrainz.org) (CC0) and listed as drafts until a contributor checks them.

## How it works

```
data/
  works/          one file per BWV number (1007.yaml, 1046a.yaml, anh-3.yaml)
  recordings/     one file per recorded performance (mstislav-rostropovich-1991.yaml)
  sources/        source snapshots used for imports, with notes on how they were made
schema/           JSON Schemas for both file types
scripts/
  validate.py              checks every file; runs on each pull request
  build.py                 turns the data into the website (site/index.html)
  import_musicbrainz.py    creates or updates recording files from a MusicBrainz snapshot
site-template/    the page design
```

**Works** are the backbone: one entry per BWV number with title, key, scoring and movements. BWV numbers are stored as text so variants (`1046a`) and appendix numbers (`Anh. 3`) fit.

**Recordings** are performances. A remaster or reissue of the same performance is an extra link on the same recording, never a new file. Each recording lists which works it contains, and whether each is complete or an excerpt (with the movements named).

**Links** point to listening services (Spotify, Apple Music, YouTube, Idagio …). The site never calls a streaming API; links are stored as plain URLs.

## What comes next

The rest of the catalogue, BWV 1–1128, is split into 47 more collections and 36 scheduled runs: see [docs/catalogue-plan.md](docs/catalogue-plan.md) and the list in [data/plan/collections.yaml](data/plan/collections.yaml).

## Run it locally

```
pip install pyyaml jsonschema
python scripts/validate.py
python scripts/build.py
open site/index.html
```

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md). In short: copy a file, fill in what you know, list what you don't under `help_wanted`, open a pull request.

## Decisions still open

- **Data licence.** CC0 (as MusicBrainz uses) makes the data easiest to reuse.
- **Arrangements.** Currently in scope, tagged with `arrangement: true`.
- **Work data source.** Titles and movements are entered by hand for now; importing from Bach Digital (CC BY-NC) or Wikidata is the likely next step for the full catalogue.
