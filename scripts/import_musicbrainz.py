#!/usr/bin/env python3
"""Turn a MusicBrainz snapshot into recording files, merging with existing ones.

Usage:  python scripts/import_musicbrainz.py data/sources/<snapshot>.json

A snapshot lists *performances*: MusicBrainz recordings grouped by performer
and recording year (see data/sources/README.md for how they were made). It is
either a bare list of rows (the first snapshot, the Cello Suites) or
{"works": [BWV, ...], "native": [instrument, ...], "rows": [...]}, where
"works" gives the order of the movement masks and "native" the instruments
the music was written for (anything else counts as an arrangement).

Rules:
- A performance whose MusicBrainz recording ID already appears in a file
  (under `musicbrainz.recordings`) updates that file: empty fields are filled,
  nothing a contributor wrote is overwritten. Running the import twice is safe.
- A hand-made file with no MusicBrainz IDs is matched by performer name and
  recording year, or by release year within one year, or, when the file has
  no dates at all, when MusicBrainz knows exactly one performance by that
  performer. Ambiguous cases are left alone; link them by hand by adding
  `musicbrainz: {recordings: [<id>]}` to the file and re-running.
- Everything else becomes a new draft file.
"""
from __future__ import annotations

import json
import re
import sys
import unicodedata
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))
from validate import DATA, load  # noqa: E402

CELLO_SUITES = ["1007", "1008", "1009", "1010", "1011", "1012"]
ALIASES = {"pau casals": "pablo casals"}

# MusicBrainz "[unknown]" artist: no performer to file the recording under.
UNKNOWN_ARTIST = "125ec42a-7229-4250-afc5-e057484327fe"
NO_ARTIST = "eec63d3c-3b81-4ad4-b1e4-7c147d4d2b61"  # MusicBrainz "[no artist]"

# Recordings MusicBrainz links to a collection's works that are not performances of them, per snapshot
# (data/sources/musicbrainz-<id>.json), keyed by representative recording ID, with the reason. Scoped by
# snapshot because a recording mislinked to one collection is often a real performance of another.
# Fix upstream in MusicBrainz too, then remove the entry here.
EXCLUDE_BY_SNAPSHOT = {
  "chamber-trio-sonatas": {
    "0499eaea-4825-4705-b679-0dd94464b1bd": "C. P. E. Bach's three-movement Wq 145 on an album of his trio sonatas Wq 144-151, not BWV 1036",
    "d7fb0e33-acd3-4b47-87a2-ee9c34c8b2c7": "an Adagio from Lazarevitch and Taylor's C. P. E. Bach album (Sonatas for Flute and Fortepiano)",
  },
  "lute-works": {
    "e3e2f6b9-eac6-4050-9a80-f1d957cf8005": "Apkalna's Bach & Glass (Oehms) plays the organ Prelude and Fugue in E-flat BWV 552, not BWV 998 (only Prelude and Fugue linked)",
  },
  "cello-suites": {
    "04f657f2-dbb1-4b2a-8c4b-e96a1e4f4080": "release is the Orchestral Suites BWV 1066-1069",
    "91db1c6e-aa80-4cfc-8ef5-50639f20bc1e": "release is Rameau's harpsichord works",
    "a81b39e1-c432-4893-a829-295bfd14ae80": "release is orchestral suites by other composers",
    "9cb32a24-055a-4bb5-aa3d-d5e37830ef5a": "release is trio sonatas",
    "0e978aec-44f7-4839-9f8a-d50b3af73f50": "accompaniment-only track of the Burrowes recording",
    "b0554f83-50e2-4505-8a48-628c6dc792c8": "magazine lesson disc, not a performance",
  },
  "violin-solo": {
    "ce8bd6ab-9ac8-497b-9a92-000f6f5440fd": "Bach's own keyboard versions (BWV 964/968), which have their own BWV numbers",
    "631731fb-8ba3-439c-90de-8ba0d8b397c6": "release is a keyboard partita",
    "30537d65-f1fe-4f4b-93f1-f83c2e106151": "release is Schubert and Mozart",
    "60c1ace9-813b-40ff-a960-0b4029adc451": "release is the sonatas for violin and keyboard",
  },
  "orchestral-suites": {
    "8580bc9d-bfdc-4e33-a087-acd8e8497e2c": "release is the keyboard Partitas (a Partita movement linked to the suites)",
  },
  "violin-concertos": {
    "c67b2daf-9898-4c5c-9657-25cdf01bda0f": "organ concerto album: an organ-solo cantata sinfonia linked to the Sinfonia BWV 1045, which has no organ part",
    "218946ea-bf30-42ee-856a-01570345215e": "the Sinfonia of Cantata BWV 29, also linked to the Sinfonia BWV 1045",
    "9ccf2167-f754-41d7-9c3d-2891b22e19c7": "credited to the NBC SO and Toscanini, but the credits name the Kölner Kammerorchester and Müller-Brühl (their recording is already in)",
  },
  "english-suites": {
    "003f5b50-8a64-499c-8939-7238cd181c74": "anime soundtrack cue (Levius) linked to the whole of English Suite No. 1; not a performance of the suite",
    "d39c3301-a203-41aa-87c2-adfd3776a7ab": "Anna Magdalena Notebook album; the English Suites are not in the notebooks, so these are notebook pieces linked to the wrong works",
  },
  "french-suites": {
    "aa7ac922-b9a2-4665-8dab-a584ce9cecac": "Handel Water Music / Royal Fireworks album (Virtuosi of England, Davison); a Handel Bourrée linked to French Suite No. 6",
  },
  "partitas": {
    "863edf6a-8361-4af1-af05-9134987b5b88": "BWV 1019a (early version of violin sonata No. 6), whose harpsichord Corrente is shared with Partita No. 6; belongs with the violin and keyboard sonatas",
    "70f2471c-70e0-487b-8a65-5c32fa2588d4": "BWV 1019a Corrente on a violin and harpsichord sonatas album; belongs with the violin and keyboard sonatas",
    "655ad01a-da3a-46de-8a67-84bbaee43fb0": "BWV 1019a Corrente on a violin and harpsichord sonatas album; belongs with the violin and keyboard sonatas",
    "c40e125e-f63c-42c4-afa5-19701d010416": "BWV 1019a Corrente on a violin and harpsichord sonatas album; belongs with the violin and keyboard sonatas",
    "109724a2-2bfe-4317-938f-43da1b54d92f": "BWV 1019a Corrente on a violin and harpsichord sonatas album; belongs with the violin and keyboard sonatas",
    "829bbd01-412e-4e50-95a7-0a75a1352c80": "BWV 1019a Gavotta (violin and keyboard version of the Tempo di Gavotta of Partita No. 6) on a violin sonatas album",
    "5d1150fa-3592-48f4-93e4-cfee79a18733": "BWV 1019a Corrente on a violin and harpsichord sonatas album; belongs with the violin and keyboard sonatas",
    "7c9c0660-1fb7-4be8-b163-ecb062ed16c4": "BWV 1019a Corrente on a violin and keyboard sonatas album; belongs with the violin and keyboard sonatas",
    "828fe900-39f9-4f84-b1f8-ce6bad81dcec": "BWV 1019a Corrente (Moroney, from the violin sonatas in the Bach 2000 edition); belongs with the violin and keyboard sonatas",
    "bc8c930f-8b2f-43c0-965e-50895b0fc932": "BWV 1019a Corrente on an album of works for violin and continuo; belongs with the violin and keyboard sonatas",
    "63cdc074-c888-43c6-a1a3-a4d105021911": "Rachmaninoff compilation: the Sarabande is his 1925 recording again (already filed) and the Prelude is his transcription of the violin Partita BWV 1006 Prelude",
    "ce4f1573-a2dc-4a80-ab43-12a90900fc89": "solo violin Sonatas and Partitas album; a violin Partita movement linked to the keyboard Partita No. 1",
  },
  "inventions-sinfonias": {
    "91a8cca1-ff26-446d-bca6-132a9cba0f57": "anime soundtrack cue (A Silent Voice, Kensuke Ushio) linked to an Invention; not a performance of it",
  },
  "art-of-fugue": {
    "9c436181-2b3a-4396-bc07-bcc79d4f5cd0": "credited to Joachim-Ernst Berendt, the writer who compiled the album (Hinübergehen); the performers are not named",
  },
  "musical-offering": {
    "b8ac7bbb-b8d9-479f-9005-96a1d30188ea": "Most Beautiful Music, Vol. 1 (Radio Luxembourg, de Froment): the same MusicBrainz recording is filed as their Orchestral Suites track; one track cannot be both",
    "9fa72977-1f2c-44f4-b47f-4c69423ab9db": "Aimard's Ricercar a 3 on his DG album of WTC Book I, which holds only the WTC: a fugue linked to the wrong work",
  },
  "violin-keyboard-sonatas": {
    "a14b8433-630f-454c-b727-92bfe3ab18e7": "Hooked on Classics 2 (Royal Philharmonic, Louis Clark): a medley track, already filed for the English Suite No. 2 Bourrées; not a performance of Sonata No. 4",
    "6d9fe2ff-fa23-4c91-91eb-4f80bb1c5e61": "Poulet's album of the solo violin Sonatas and Partitas: two solo-violin movements linked to Sonata No. 1, which needs a keyboard",
  },
  "harpsichord-concertos": {
    "f8df5ad3-0db2-4dc7-be48-a55397f60b20": "credited to Antonio Vivaldi (composer of the model of BWV 1065) on a Vivaldi compilation; the performers are unknown",
  },
}
EXCLUDE_BY_SNAPSHOT["toccatas"] = {
    "849c745c-5ac2-4fe6-803a-2c11cdcda4ab": "Noehren's 'Toccata in D minor' on Delos's Surround Spectacular is the organ Toccata and Fugue BWV 565 (from his Rieger organ album), mislinked to BWV 913",
    "061530f3-1371-44c3-ade7-eb6c7e4aa931": "Walter Kraft's organ 'Toccata in D minor' on the Awesome Classics sampler: a single track on a pop-classics sampler, almost certainly BWV 565 mislinked to BWV 913",
}
EXCLUDE_BY_SNAPSHOT["keyboard-preludes-fugues"] = {
    "ab5981fc-e1b9-47ee-b1a0-dd88c2f151fb": "Bartelink's Beroemde orgelwerken (famous organ works): its only track here is the harpsichord Fantasia BWV 906, almost certainly the organ Fantasia and Fugue in C minor BWV 537 or 562 mislinked",
    "66b6db7e-972a-48fb-8977-869447db34fa": "Krumbach's The Bach Family: Organ Works: an organ 'Fantasia and Fugue in A minor', almost certainly BWV 561 (attributed to Kittel) mislinked to the harpsichord work BWV 904",
}
EXCLUDE_BY_SNAPSHOT["flute-works"] = {
    "a14b8433-630f-454c-b727-92bfe3ab18e7": "Hooked on Classics 2 (Royal Philharmonic, Louis Clark): the medley track already filed for the English Suite No. 2 Bourrées, linked to the flute sonatas too",
    "1e0f94e6-f9ce-4ce2-93e4-b2f338737db4": "Young Person's Guide to the Classic 1: a compilation of other artists' classical recordings issued under Yngwie Malmsteen's name; he does not play the Bourrée",
    "45ddb272-aa23-4f3b-99d1-62820ab0044e": "RCM exam book disc: the piano accompaniment alone (Longworth), the track for practising with; the flute and piano performance is filed",
}
EXCLUDE_BY_SNAPSHOT["little-preludes"] = {
    "54aff438-a805-4998-aa95-8483920b1b7c": "AAFTAC Symphonette's 1944 single 'Prelude in E major / Waltz': a band orchestration, almost certainly the Preludio of the violin Partita No. 3 BWV 1006 mislinked to BWV 937",
}
EXCLUDE_BY_SNAPSHOT["keyboard-transcriptions"] = {
    "3d6151db-d195-4bb4-ba63-0d35933ec29b": "Angelicum di Milano and Zedda, 'Concertos pour 4 violons & 4 clavecins': the orchestra plays, so this is Vivaldi's violin concerto Op. 3 No. 3 (RV 310), the model, not Bach's solo keyboard BWV 978",
    "bfbe88be-c198-4d90-a2a0-7cc8256e0629": "Angelicum di Milano and Zedda, 'Concertos pour violons et clavecins': the same Vivaldi Op. 3 No. 3 (RV 310) for violin and strings, linked to BWV 978",
}
EXCLUDE_BY_SNAPSHOT["organ-preludes-fugues"] = {
    "25e7f96e-406a-4c05-9443-42a5271e4e2e": "The Main Street Band and Orchestra's 'Toccata in D minor' (3:20) on a children's album (Mary Poppins and 19 other favourites): the famous BWV 565, mislinked to the Dorian Toccata BWV 538",
    "b608d52f-02d0-4e21-9fd1-c62151545855": "Foden's Band's 'Toccata in D minor' (3:33) on Patrons' Choice III: the opening of BWV 565 for brass band; the Dorian Toccata BWV 538 runs 5-6 minutes",
    "b35ea21a-fd89-42c9-b4d5-fb4a88312c43": "Steinbach's 'Toccata in D minor' on the sampler 100 Popular Classics: almost certainly BWV 565 mislinked to BWV 538",
    "0097fbbb-0611-4e61-8bab-795db77e81ce": "Iturbi's Victor & HMV solo recordings hold only one Bach piece, the harpsichord Fantasia in C minor BWV 906, mislinked to the organ Fantasia BWV 537",
    "ffa549c9-d5f5-4887-a247-8bc05c9f0d6e": "Ruzickova's Complete Keyboard Works hold the harpsichord Fantasia in C minor BWV 906, not the organ Fantasia BWV 537; she recorded no organ works",
    "4f67817b-253d-42cb-a3d3-99ed9543d3eb": "Isoir's 'Les quatres toccatas et fugues' (first released 1986, so not recorded in 1993): the Calliope recordings of 1975-79 filed as andre-isoir-1975",
    "65201d8c-e35a-4572-861a-774f0ad0abcc": "Isoir's The Organ Works: The Virtuoso, Vol. 3 (La Dolce Volta, 2024) reissues the Calliope cycle of 1975-79 filed as andre-isoir-1975",
    "5fcec3d8-458c-40cf-a107-cc5cd18f0991": "Bertoncini's unaccompanied 'Prelude in D minor' on the jazz guitar album Bridges (AllMusic): almost certainly the lute Prelude BWV 999, which guitarists play in D minor, not the organ Prelude BWV 539",
    "569859d7-45d9-4033-b191-aa4a15766ed0": "a 'Prelude in C major' credited to the conductor Heinz Rögner on piano, on the sampler Classic Piano: almost certainly the WTC Prelude BWV 846, not the organ Prelude BWV 547",
    "35ed84df-561e-4dc7-983b-fc1f5ab8210e": "Jaccottet's harpsichord 'Prelude in C minor' on the sampler Classical Highlights Vol. 2: a harpsichord prelude (she recorded no organ works on harpsichord), not the organ Prelude BWV 546",
    "3af13428-7be3-436c-9efa-cb471c23da42": "Souter's harpsichord 'Prelude in G major' on the Classic FM Presenters' Choice sampler: a harpsichord prelude, not the organ Prelude BWV 541",
    "235edb5e-bfce-4230-bec8-d4e855a1fe19": "Richter's Récital d'orgue (1964, Jaegersborg Kirke): the 1964 Jaegersborg recordings filed as karl-richter-1964 and karl-richter-1966-2 (BWV 548), reissued without a date",
}
EXCLUDE_BY_SNAPSHOT["organ-free-works"] = {
    "18da0209-5e97-459b-a08f-ea6ed7232698": "Fagius's Complete Organ Music box (BIS, 1989; no artist credited on the row) reissues the volumes filed as hans-fagius-1985-2, hans-fagius-1988 and hans-fagius-undated-4",
    "2ce37099-21f8-4c5e-80cd-bda91c785481": "the Hamburger Kammerorchester and Stehli are the compilation's credit on Geniusz Muzyki Organowej (they play its BWV 1041 and 1068); the organist of its BWV 565 is not named",
    "e229361a-1244-448e-9a11-16cadbea9ad9": "Yann Walcker's L'Alphabet des grands musiciens: a narrated children's book CD (Walcker is the author, Pierre Hatet the narrator); no identifiable performance of BWV 565",
    "fd2ccac3-0e46-434e-9448-cf5ff360d602": "Isoir's 'Les quatres toccatas et fugues' (first released 1986, so not recorded in 1993): the Calliope recordings filed as andre-isoir-1975-2",
    "07848141-b2ac-4b18-84bf-b669abe1ec81": "Wasilewski's track on Frederic 3 is the Air from BWV 1068, already filed as micha-wasilewski-undated; MusicBrainz also links it to the Toccata BWV 565",
}
EXCLUDE_BY_SNAPSHOT["organ-trio-sonatas"] = {
    "6cc65c96-d086-429f-bd50-7615b23fe28f": "the Philharmonisches Staatsorchester Hamburg and its conductor are the album's credit on 30 Jahre Weihnachtskonzert (St. Jacobi); the organist of its BWV 525 is not named (as the Hamburger Kammerorchester in run 17)",
    "3979d320-3898-4a78-b7c9-7aad3f2b42ad": "the 'Sonate C-Dur (Allegro)' on the audite Amorbach festival concert (1991) is the Sinfonia of Cantata BWV 31 for three trumpets, timpani and organ, not BWV 529 (audite track list)",
}
EXCLUDE_BY_SNAPSHOT["organ-concertos"] = {
    "be931ac6-fbb8-4230-82c7-c9973534b4f5": "Kapell's Bach on the Marston set Broadcast and Concert Performances 1944-1952 is the NBC broadcast of 20 May 1950 of the Concerto for four keyboards BWV 1065 (with Tureck, List and Battista), not BWV 593",
    "5f12890b-768d-428d-a564-d7ff3953c85d": "Fagius's Complete Organ Music box (BIS, 2005; no artist credited on the row) reissues the Bach Edition volume filed as hans-fagius-1986 (as in run 17)",
    "8571ad6f-b89b-4a67-a953-b8452c3de251": "Capella Istropolitana and Kopelman on The Best of Vivaldi: Vivaldi's own Concerto RV 522 (Op. 3 No. 8), the model of BWV 593, not Bach's organ transcription",
}
EXCLUDE: dict[str, str] = {}  # the current snapshot's entries, set in main()

# One performance that the snapshot splits into two rows (an undated track of a dated set, one set recorded
# over more than three years), per snapshot: representative recording ID of the row to fold in -> that of
# the row it belongs to, with the reason.
JOIN_BY_SNAPSHOT = {
  "organ-trio-sonatas": {
    "4305701e-8166-4d16-ba5f-a619c5de92cc": ("71fe1203-75f3-4994-ab47-b630d9e037ea", "Alain's third Erato cycle (L'Œuvre pour orgue box): its trio sonatas are the Näfels recordings of 1984 (Erato, 1986); the Akerk credit on the box row is the cycle's, not these tracks'"),
    "b4505bcd-8bf3-4d16-a950-f6fc1dc86812": ("e8859a72-98fd-4c1a-ac9c-b808cd5888e6", "Koopman's Bach: The Essentials (Warner, 2001) compiles his Teldec recordings; the trio sonatas are the 1995 Organ Works set"),
    "6b6d9be7-d8fc-4fcf-a515-4f0ac7f55bda": ("6dbd3d1c-404a-4c3d-bc5e-54205629ab7f", "Newman recorded the trio sonatas on organ for Columbia (1968-70); the 1969 LP's BWV 529 is part of the set reissued on Works for Pedal Harpsichord and Organ"),
    "c85a1e12-575b-4a88-ae55-97ebe9462b86": ("90193479-2170-4176-ac9e-1b265634d68e", "Werner Jacob's Erato box The Organ Works: the undated BWV 525-527, 529 and 530 and the 1983 BWV 528 are one set on the same release"),
    "28e2b842-0aa5-4146-9b0d-a25d79ad9014": ("0d74a445-b3c9-4423-bb06-d3a16608e723", "Faust and the Akademie für Alte Musik Berlin (Teldex, harmonia mundi 2019): BWV 527 and 529 arranged on one album, split only by line-up"),
  },
  "organ-concertos": {
    "1c3a29ee-5958-4a83-bdc8-0d5a20fa5975": ("023b9f09-586a-45f6-a3d6-5f7a0e49e434", "Werner Jacob's Erato complete organ works: the undated BWV 593 and 598 on the box are the cycle's 1982 Strasbourg recordings, as the trio sonatas on the same box"),
    "203e7253-165a-4bd3-9b8b-2f831e2bca9c": ("8a2c43c2-647c-4dc5-b10e-9679d3ba13f4", "Rübsam's Das Orgelwerk (Philips): the undated BWV 597 and 598 tracks belong to the 1977 cycle on the same release"),
  },
  "other-keyboard-suites": {
    "79d41758-2e1d-4fc7-8288-95e3db3d443a": ("c1592a3a-9f38-4d15-9a64-eb463cc91bd4", "Justin Taylor's Bach 333 harpsichord recordings (b-sharp, 2018): the undated row on the complete edition holds the same sessions"),
  },
  "organ-preludes-fugues": {
    "12b309d0-094a-4572-a99d-3d300463fc00": ("a557c02b-9279-4c29-93a9-7af4d2082c8e", "Christian Schmitt's BWV 542 at St. Cyriakus (2017) on the two Bach 333 boxes: one performance, the Fugue on one box only"),
    "965a147e-07b9-47ba-b7d0-887fb1c8c8a2": ("db57958c-9c45-4a7e-a8e3-a8bebafd63cb", "Münchinger's arrangement of the Fugue of BWV 542 with the Stuttgart Chamber Orchestra, reissued on Bach for Barbecue"),
  },
  "organ-free-works": {
    "ff076c9e-8982-4423-8dd4-166fdc306052": ("fcb2cde7-d364-4302-9df5-f4511b4910a4", "Isoir's The Organ Works: The Virtuoso, Vol. 3 (La Dolce Volta, 2024) reissues the same three toccatas and fugues (564, 565, 583) as Les 4 Toccatas et Fugues (Aurich, 1975-76)"),
    "430469ce-d337-4f94-bcc4-3143c99c36ec": ("9a6f444d-68a2-4c7f-9c09-7f9e2cd047e1", "Collum's Silbermann recordings at Reinhardtsgrimma: Orgelwerke auf Silbermann-Orgeln and Bach auf Silbermannorgeln Vol. II, both first released 1989, hold the same 1965 sessions"),
    "6afe300f-8990-49da-84e1-1bf8a964bad8": ("656b6311-3a28-4f1d-93e5-beacd62293f2", "Vernet's Intégrale at Notre-Dame-Saint-Vincent: the undated row holds the other half of the same BWV 565 and two pieces of the same sessions (1995-97)"),
    "11c80020-0c06-4910-940b-81715a4d48d9": ("535ccfda-0bb8-4876-8fa3-5fc5b8d2f4d4", "van den Broek's Passacaglia at the Grote Kerk Zwolle (Academiehuis), 1991: the album named after the church holds the same recording"),
    "c60135d2-2f4b-46ee-bc8d-c09231f8ced9": ("d0946ce3-c147-41fd-9c34-c908594627f4", "Hurford's The Organ Works, Vol 1 (1990) reissues his Decca cycle of 1974-86"),
    "9d796524-257c-4d87-9aca-738514d7a130": ("6dec01f1-5500-40ef-acbd-afa66ea5f7d3", "Rübsam's Das Orgelwerk (Philips, 1977): the undated row and the 1976-77 row are the same Philips cycle"),
    "99e6b4a0-c422-4c1c-97bb-c6de7e867807": ("6ba4fe52-890a-4c0c-9783-5d991330d62e", "Kraft's Signature Classics (1988) is a selection from his Vox Organ Music cycle (1961-67)"),
    "c58fc197-715e-471f-952b-1c82eaf8693b": ("ffad11dc-2b8b-4cc9-92e1-1704c07d39c1", "Chorzempa's BWV 565 at the Bovenkerk on the sampler Clásicos Divertidos: his Philips recording of 1982"),
    "f0066f9f-e2d2-45a5-ba24-0dbea8aff401": ("6f6185f5-82e7-4df7-822d-7a42173c4e0f", "Koopman's Canzona BWV 588 and Pastorale BWV 590 on Geistliche Lieder (Michaëlskerk, 2023): one organ session; Klaus Mertens sings only the songs"),
  },
  "keyboard-transcriptions": {
    "439bc15b-955f-4bff-aac7-c22197ac2b23": ("26670844-4789-44a8-9b4d-f07628a02eb8", "Hirsch's undated first movement of BWV 974 on Konzerte für Cembalo Solo, Vol. 1, with movements 2-3 from 1982"),
    "23a82c64-d57a-4deb-8d17-694580cb4278": ("588a92ec-429e-46fd-9661-8a89ad04e5bd", "Ivo Janssen's BWV 973 on the sampler Aangenaam klassiek 2005, from his complete set of the concertos"),
  },
  "lute-works": {
    "5aac3021-1492-4368-91ab-de19586dba7a": ("43a43ec3-99db-464b-b1fa-ad9b356a13e4", "Luca Pianca's BWV 999 and 1000 on Bach 2000, with his 1998 BWV 995"),
    "8bdfa221-eee4-44c4-8cd4-b2b327d0048d": ("1b5f6485-f696-497a-bec7-16b32079778c", "Barchi's lute-harpsichord tracks on the Bach 2000 sampler, from the same set"),
    "04b8fa3c-56ab-4ed0-8e42-10755382f7b5": ("bd293948-4cbc-4bbf-be0f-53e9f893c414", "Yepes's BWV 1000, the rest of his 1973 DG set of the lute works on The Complete Solo Recordings"),
  },
  "chamber-trio-sonatas": {
    "4b3321f8-719e-4def-a11d-d5ac7d0677a3": ("43c98fdc-4c73-4009-9e33-9c16a1664167", "Galway's BWV 1039 and 1038 on the same 1995 album, Bach Vol. 2: Trio Sonatas"),
    "d934b97c-cb7f-4141-89e0-cfeb053f0945": ("c6015943-5fe7-4bd1-8776-cf5d37cf2ec5", "Jed Wentz's BWV 1039 and 1038 on the same 2008 release"),
    "e16c7980-9cd0-4cf2-8297-96fa411edf34": ("b2d41a52-2487-452c-982e-f047dde10754", "Musica Antiqua Köln's 1980 Archiv trio sonatas: BWV 1037"),
    "a7a656aa-a4fc-48e8-9cf8-c908ba46b927": ("b2d41a52-2487-452c-982e-f047dde10754", "Musica Antiqua Köln's 1980 Archiv trio sonatas: BWV 1038"),
    "190b3b91-b5d0-47aa-90e9-94b32aba6d57": ("b2d41a52-2487-452c-982e-f047dde10754", "Musica Antiqua Köln's 1980 Archiv trio sonatas: BWV 1039 (Hazelzet, Suzanne)"),
    "34609164-9acf-48ea-ad24-6750b1462588": ("478dee7a-08ac-43ad-96d3-808009459b39", "Brüggen's BWV 1039 on Virtuose Kammermusik: the undated row has the last movement, the 1968 row the first three"),
    "332f3881-991d-4221-a598-8858b3cd3a09": ("25c9ebb0-5870-4ab8-b073-da1404efeb69", "Ortega Quero's BWV 1039 on New Oboe Sonatas: the first movement's row lacks the second oboe and cellist"),
  },
  "flute-works": {
    "11486481-cea1-49ec-a54a-f04a3408a632": ("17e4c4b4-8e27-441d-a816-cb8621463153",
        "Brüggen and Leonhardt's BWV 1030 and 1032, first issued with the Brandenburgs: the same 1975 Doopsgezinde kerk sessions as the Complete Sonatas & Partita"),
    "0a1e6c3a-d040-46f6-b62b-36dddf907046": ("7959c4be-5ec7-4eec-845b-488cd20eb535",
        "Grafenauer and Graf's BWV 1031 Siciliano, an undated track of their 1987 flute and harp album"),
    "6df70a08-c374-466a-837b-43ae1ee210a7": ("8fbebf38-6fda-45dd-9a2e-82b0b577f2e5",
        "Sharon Bezaly and Terence Charlston's BWV 1031 Siciliano (BIS, Barocking Together), reissued on a compilation credited to London Baroque"),
    "f808eb7d-58d8-4fe7-9e1f-df298f6a2ce6": ("86f186b6-4732-4954-ada1-a49c991d7e0b",
        "the Siciliana of Preston, Pinnock and Savall's 1975 set on a sampler; the roles still name Savall"),
    "07e798ef-0778-416f-a16d-ebf962286979": ("d1421080-db71-4fbd-bd39-c75ed7719098",
        "Galway, Lumsden and Ryan's BWV 1035 from Serenade for Flute, reissued with the London Virtuosi on the same disc"),
    "979b93b6-00f5-4202-a56e-c7730475c14b": ("da429123-0a77-453a-aacb-5e9b187db74f",
        "the one sonata (BWV 1033) missing from the Moravian Trio's set on the same undated release, credited to its flutist alone"),
    "23073e80-c855-42d9-9fa1-5131f2d791af": ("da429123-0a77-453a-aacb-5e9b187db74f",
        "the Moravian Trio's BWV 1031 (flute, bassoon, harpsichord) on a compilation, wrongly credited to Moravian Brass Ostrava"),
    "08e82807-cc8b-48be-9eb8-e02eaf059425": ("3da2cc83-629b-4b52-8618-ca633f954db0",
        "Rampal's 1975 BWV 1013 on the same Erato Flute Sonatas album (1979), recorded in the same church as the 1973 sonatas"),
    "b7ec3784-090e-4949-ac29-1d3a555e4530": ("3da2cc83-629b-4b52-8618-ca633f954db0",
        "Rampal, Veyron-Lacroix and Savall's BWV 1031 and 1033 reissued in Bach 2000: the same Erato set"),
    "6f4ad646-ca57-4522-af55-36e4db4c13e9": ("3da2cc83-629b-4b52-8618-ca633f954db0",
        "the same trio's BWV 1035 in Rampal's Complete Erato Recordings 1970-82: the missing sonata of that set"),
    "29a4a4e3-8a7f-45df-bf14-31be3c3cd265": ("84a9c9bc-1650-4a7e-a0a5-416a754a0e86",
        "Pahud and Pinnock's continuo sonatas with Jonathan Manson, from the same 2008 Complete Flute Sonatas (another release ID)"),
    "518242c0-20c6-4eb5-b54e-9c7fd34e2cf3": ("8926a1bc-85f4-41e7-a1a1-f4ea08a3e13a",
        "Michael Form's BWV 1013 from the same undated Flute Sonatas album with Bonizzoni (another release ID)"),
    "33cb046b-e036-4300-a1ef-21b72f5330fa": ("b119ce0f-7e95-495a-89c1-101280bf554d",
        "Robison and Cooper's sonatas reissued in the Big Bach Set: the same complete set as the Partita"),
    "1999e934-f9af-46b3-96f8-bc04cb01866e": ("b119ce0f-7e95-495a-89c1-101280bf554d",
        "Robison, Cooper and Eddy's sonatas reissued in the Bigger Bach Set: the same complete set"),
  },
  "gamba-sonatas": {
    "81c39663-2804-4301-9c26-a9dc22a524ba": ("941a7e74-08f1-4355-a5ae-f3e012383aab",
        "Wenzinger and Neumeyer: the undated tracks of the same 1952 release"),
    "b5a2c64f-1600-4921-acd1-1b61602da1f4": ("aa46c3f7-dc2d-4a0d-908f-fd6d119d9633",
        "du Pré and Kinloch Anderson's 1962 BWV 1028, reissued on A Jacqueline du Pré Recital without a date"),
    "01b55387-f2e3-400e-8899-1ea839f512ad": ("2e2c40ea-c4ec-4836-925c-4a1a31cb1297",
        "Starker and Sebök's 1963 Mercury BWV 1029, reissued without a date"),
    "b1513c9e-4f71-4cd7-870e-de4e6595a588": ("4c4f0f86-ac36-4387-b995-05eb90db01cb",
        "Casals and Baumgartner, Prades 1950: the same 3 Sonatas release, undated tracks"),
    "0ae85092-dd27-406e-8a38-47b5751d9dde": ("84afc15a-347c-4c60-8b4b-4fc53d117b8a",
        "Gaillard (piccolo cello) and Cochard's BWV 1028 I-III: Amarillis's recording from the Aria album, reissued without a date"),
    "f06b65bc-2b9e-4734-9153-f9f0c537c543": ("ebea3461-9c9c-4e1b-a0ed-2e4357be35a4",
        "Harmonie universelle is an Alia Vox sampler; its BWV 1028 is Savall and Koopman's 2000 Alia Vox recording"),
  },
  "violin-keyboard-sonatas": {
    "afcd5ff8-92ab-40c6-a9e0-a2af119ece14": ("638a6dac-6aea-4ed0-831f-381ff481b093",
        "Höbarth's BWV 1023 on A Violino e Cembalo, the one sonata missing from the Höbarth and Häkkinen set on that release (Häkkinen's credit lost)"),
    "0e214ff6-60ba-4298-9c45-c57aeb8d6cb6": ("1370fcbe-5e2c-4df5-9c1a-9e048eee9268",
        "Faust and Bezuidenhout's BWV 1024 Affettuoso: same release, year and place as the rest of their BWV 1024 (cello credit missing)"),
    "7c28b12a-5ecd-4109-8d48-6095b99483cb": ("b2487b66-640c-49fb-9634-13164d5980e8",
        "Szeryng's Adagio of BWV 1014 on the Bach 333 box, recorded at Notre-Dame du Liban: the Szeryng and Walcha set (Walcha's credit lost)"),
    "ab67b2d1-6e9a-492d-b193-67ba0af03986": ("4246ae83-2f09-4348-8c1f-18e69852e982",
        "Harnoncourt and Tachezi's Andante of BWV 1014 on a Classic FM compilation: the Alice Harnoncourt, Nikolaus Harnoncourt and Tachezi set (Alice's credit lost)"),
    "6f8d0fa8-8503-4bd4-91b1-cb3fc16c6e45": ("e394b50b-ebd1-4645-8e57-079b8ac11a75",
        "Hirasaki and Ghielmi's BWV 1022 on the same 2019 release as their continuo sonatas with Camporini: one set"),
    "2e008111-50c0-4945-bb26-263f2c670492": ("076c5943-f196-4439-b345-a8edf1319b28",
        "Manze and Egarr's Violin Sonatas (1999, St George's Bristol): one set, ter Linden added for some sonatas"),
    "1385e8b7-6435-477c-b454-51a0f34e169c": ("033a0c4e-5c54-4e8e-b642-593775e784af",
        "Schmid and Spiri's 2000 set (Kalksburg), Hess added on cello for BWV 1021 and 1023: one release"),
    "2ebb8fb5-0796-4a0f-83c9-cf947959ad7c": ("537f97b2-b8eb-4719-a37a-ffcef83d2bcf",
        "Blumenstock and Butt's Violin Sonatas (Skywalker Sound, 1991-92): BWV 1021 with Le Guin on the same release"),
    "b4f6245b-6391-4fb4-8e28-ed899ebd04d9": ("537f97b2-b8eb-4719-a37a-ffcef83d2bcf",
        "Blumenstock and Butt's Violin Sonatas (Skywalker Sound, 1991-92): BWV 1023 with Lehning on the same release"),
    "ad201ba9-3be1-4113-9b3a-83b64e6c0b4d": ("52ad3974-36c6-4780-8709-c700aa3830d5",
        "Wallfisch and Nicholson's 1996 set (St Michael's Church), Tunnicliffe added on cello for the continuo sonatas: one release"),
    "f92b2c6f-0c8b-4d63-891b-88fe23125302": ("cc69ac77-10d9-464d-b2e6-fb55bf2f07b9",
        "Podger and Pinnock's complete sonatas (2000, St Martin's Church), Manson added on gamba for BWV 1021 and 1023: one release"),
    "e5590383-c0c9-4595-a31a-bceb299e2097": ("404789fe-d9d5-4c5f-a272-cc4da74b72d6",
        "Monosoff and Weaver's sonatas, Davidoff added on gamba for the two continuo sonatas: one release"),
    "a272515b-4650-4cce-8112-02b1ed02766f": ("ab59ee71-5bd7-4251-905f-2a5455e987d8",
        "Grumiaux and Jaccottet's Sonatas BWV 1014-1023 (1978-80), Mermoud added on cello for BWV 1021 and 1023: one release"),
    "df29c099-3d7d-4b0e-9ae5-07db006b8c7b": ("91735c8e-a4d9-4ca6-a78d-3a50994408d0",
        "Gould and Laredo's Sonata No. 4: an undated track of their 1975-76 Columbia set, on the same release"),
    "e7830e07-a999-4e0b-a0cc-e73b18ecd1c1": ("a21f8e62-5163-4721-8654-15307672a14e",
        "Landowska's Sonata No. 3 on The Piano Masters compilation (credited as piano): her 1944 recording with Menuhin"),
  },
  "musical-offering": {
    "f8511c55-7e7c-4193-b463-b588e3181560": ("06ab6365-e351-4f6f-a0a6-ade42d5a2821",
        "the Swingle Singers and the Modern Jazz Quartet's 1966 Ricercar (Place Vendôme), reissued on Compact Jazz"),
    "e0299e6d-d94b-4e28-b2be-9bb4659d5b1c": ("f40c8887-be57-41e4-86a0-d5b76204a646",
        "the trio sonata Largo with Rampal, Stern, Parnas and Ritter, reissued on Stern's birthday box"),
    **{rep: ("4ae4a1ee-d525-429a-b15f-1392c78fabac",
             "Kohnen and the three Kuijkens on the DHM 50 Jahre box: their 1994 Deutsche Harmonia Mundi set")
       for rep in ("4ed98508-0fd8-48cb-8c79-aa1b6b8d9baa", "edda2daf-25a8-4573-97cb-e3299b3096da",
                   "eea6c015-731b-4658-b2a0-3ee96980e5fe", "f2ba8940-e53e-465d-a37d-77e8675b8518")},
    "68be37ad-e11a-4e4d-b305-dc5220cdae73": ("1b8e6a7a-7563-4b1f-b746-d300251795cd",
        "Nicolet and Kobayashi's trio sonata Allegro (Best of Denon) and the Largo with Blacher and Fujiwara (Denon sampler): one Denon set"),
    "28013b26-e02a-44fe-bbaf-16eca5ed548e": ("362967c4-b8c7-40c9-9930-5a660c94918e",
        "Holloway, ter Linden, Moroney and See on a later compilation: Moroney's 1987 set"),
  },
  "clavier-ubung-ii": {
    "df07d6de-65ef-41cc-893d-41b1acc6aba5": ("38f03114-6153-40fa-81c7-3de965c8432c",
        "Alessandrini's Italian Concerto, one performance (2000, Santissima Trinità dei Pellegrini) split across two releases"),
    "4f9b9334-7385-4086-9dec-d9c327346b01": ("50475404-ce1f-44a9-98b7-424e3c50270e",
        "Tomšič's Italian Concerto: the El Barroco compilation (1995) reissues her 1987 recording"),
  },
  "inventions-sinfonias": {
    "3bb5b4c3-2e46-4d84-9e77-66eae6f8f5fe": ("c9f09be8-36fc-4c19-add9-6ffffd9d1fef",
        "Schiff's only piano Inventions and Sinfonias (Decca, Kingsway Hall 1983), reissued undated on a compilation"),
    "7e209493-cdab-41d4-8595-1b03a653740a": ("ec241ec0-15b6-4840-a01d-e17b089a75dd",
        "Gould's Columbia Inventions and Sinfonias, one set recorded at the CBS 30th Street Studio 1963-64"),
  },
  "partitas": {
    "e61035ee-d065-40d2-8cb2-5add49b6c154": ("1074a276-1df5-47d6-a7f3-00584d8c6153",
        "Sempe's Menuet of Partita No. 4: same release and place, the one movement missing from the 1993 set"),
    "58f363b5-bb9c-4a75-a4cd-c78d1832481a": ("eb290672-d115-4baa-8257-cb5e408b9333",
        "Leonhardt's Partitas for Harmonia Mundi, one released set recorded at Schloss Kirchheim 1963-70"),
  },
}

# Snapshots of works whose movements are scored for different forces (the Musical Offering: keyboard
# ricercars, canons for two to four players, a trio sonata). The collector groups by performer line-up, so one
# recorded set comes out as one row per line-up. Here rows on the same earliest release with the same recording
# years (or all undated) are one performance; performers are the union, the row with most movements first.
JOIN_BY_RELEASE = {
  "musical-offering": "each movement has its own line-up, so the collector split recorded sets by line-up",
  # Vocal works (run 22): MusicBrainz credits the choruses to choir, orchestra and conductor and the arias to
  # the orchestra and the soloists, so the collector splits one recorded performance into a choir row and an
  # orchestra row. Every vocal snapshot belongs here.
  "magnificat": "choruses and arias have different line-ups, so the collector split each performance in two",
  "mass-in-b-minor": "choruses and arias have different line-ups, so the collector splits each performance",
  "passions": "choruses, chorales, recitatives and arias have different line-ups",
  "oratorios": "choruses, chorales, recitatives and arias have different line-ups",
  # Run 25: the collector also splits a disc of motets or missae breves into one row per work.
  "motets": "the collector splits a recorded set into one row per motet, and the continuo or instruments into other rows",
  "missae-breves": "choruses and arias have different line-ups, and a set of masses is split into one row per work",
  # Run 26: a disc of secular cantatas (Coffee and Peasant on one release) is split into one row per cantata.
  "secular-cantatas": "choruses, recitatives and arias have different line-ups, and a disc of cantatas is split into one row per work",
  # The Church Cantatas, in four parts (runs 27-30): like the secular cantatas.
  **{f"church-cantatas-{i}": "choruses, chorales, recitatives and arias have different line-ups, and a disc of cantatas is split into one row per work"
     for i in (1, 2, 3, 4)},
  # Run 34: the four-part chorales are mostly recorded as anthologies, split into one row per chorale.
  "four-part-chorales": "a disc of chorales is split into one row per chorale, and choir and instruments into other rows",
  # Run 35: a disc of sacred songs or of the Notebook songs is split into one row per song, and the singer and
  # the continuo players into other rows.
  "schemelli": "a disc of songs is split into one row per song, and singer and continuo into other rows",
  "songs-arias": "a disc of songs is split into one row per song, and singer and continuo into other rows",
  # Run 36: the canons are recorded as sets with a line-up per canon (as the Musical Offering), and the additions
  # are vocal works whose movements have different line-ups (Tilge, Höchster split into a duet row and a solo row).
  "canons": "each canon has its own line-up, so the collector split recorded sets by line-up",
  "additions": "duets, solos and chorales have different line-ups, so the collector split each performance",
}
# Chamber sets the collector splits by line-up (the solo partita, the sonatas with keyboard, the continuo sonatas
# with a cellist or gambist added): rows on the same release, with the same recording years and the same solo
# player, are one performance.
# Rows on one release that JOIN_BY_RELEASE must not fold in: a reissue that couples two performances with the
# same conductor (run 25: two Rilling missae on one undated disc).
# Works in a snapshot that are not imported, per snapshot, with the reason (see main()).
SKIP_WORKS_BY_SNAPSHOT: dict[str, dict[str, str]] = {
    # Run 29 left out BWV 120 of the 30 Nov 2026 church-cantatas-3 snapshot (BWV³ 120.2); the 1 Dec snapshot has 120.1 (run 30).
    # Run 26 left out BWV 210 and 216 of the 26 Nov 2026 snapshot (the collector kept their BWV³ versions 210.1
    # and 216.2); the plan now pins them (`mb_works`) and the 27 Nov snapshot has the right works.
}
NO_JOIN_BY_SNAPSHOT: dict[str, dict[str, str]] = {}
# Recording ids that a snapshot row shares with a file of another collection, per snapshot, with the reason.
SHARED_RECORDING_BY_SNAPSHOT: dict[str, dict[str, str]] = {
    "church-cantatas-3": {
        "8f571d8d-1623-439f-ac06-42f3154e27e7": "represents Koopman's BWV 140 choruses but is also the BWV 83/I "
            "recording in amsterdam-baroque-orchestra-1998-7 (Vol. 8); without this the choruses were merged there and dropped (run 29)",
    },
    "four-part-chorales": {
        "51fe7a19-1ab1-4756-9554-a3d849e0a37b": "Rilling's A Book of Chorale-Settings (Hänssler, 1998-99): one track holds Gnann's organ prelude and the choir's setting, already in a Gerhard Gnann organ file (run 34)",
        "116275d4-f934-49d9-80bc-589c5842d7ea": "Rilling's A Book of Chorale-Settings (Hänssler, 1998-99): one track holds Gnann's organ prelude and the choir's setting, already in a Gerhard Gnann organ file (run 34)",
        "196d2e9b-0d43-4a15-9b2a-02887a00635e": "Rilling's A Book of Chorale-Settings (Hänssler, 1998-99): one track holds Gnann's organ prelude and the choir's setting, already in a Gerhard Gnann organ file (run 34)",
        "196d2e9b-0d43-4a15-9b2a-02887a00635e": "Rilling's A Book of Chorale-Settings (Hänssler, 1998-99): one track holds Gnann's organ prelude and the choir's setting, already in a Gerhard Gnann organ file (run 34)",
        "d0e0381d-5354-4e2e-9f56-fd8b34b2915b": "Rilling's A Book of Chorale-Settings (Hänssler, 1998-99): one track holds Gnann's organ prelude and the choir's setting, already in a Gerhard Gnann organ file (run 34)",
        "3f2575a3-a5b6-4fd5-8900-adf4292dbcb9": "Rilling's A Book of Chorale-Settings (Hänssler, 1998-99): one track holds Gnann's organ prelude and the choir's setting, already in a Gerhard Gnann organ file (run 34)",
        "b31de7fe-bef4-4268-bc15-d815242654ca": "Rilling's A Book of Chorale-Settings (Hänssler, 1998-99): one track holds Gnann's organ prelude and the choir's setting, already in a Gerhard Gnann organ file (run 34)",
        "7d976c5b-1389-4dd5-89f1-68aabc7621bc": "Rilling's A Book of Chorale-Settings (Hänssler, 1998-99): one track holds Gnann's organ prelude and the choir's setting, already in a Gerhard Gnann organ file (run 34)",
        "68f15867-c8a2-4c29-8241-0b8656f0c011": "Rilling's A Book of Chorale-Settings (Hänssler, 1998-99): one track holds Gnann's organ prelude and the choir's setting, already in a Gerhard Gnann organ file (run 34)",
        "cd3ee2a7-bd68-4f8b-8aef-ba25c17f4131": "Rilling's A Book of Chorale-Settings (Hänssler, 1998-99): one track holds Gnann's organ prelude and the choir's setting, already in a Gerhard Gnann organ file (run 34)",
        "87473c7f-fe67-4c29-9919-feb9621aa16c": "Rilling's A Book of Chorale-Settings (Hänssler, 1998-99): one track holds Gnann's organ prelude and the choir's setting, already in a Gerhard Gnann organ file (run 34)",
        "73da66b9-eef7-45db-b4d0-5584917581f9": "Rilling's A Book of Chorale-Settings (Hänssler, 1998-99): one track holds Gnann's organ prelude and the choir's setting, already in a Gerhard Gnann organ file (run 34)",
        "e6bdcff9-85d2-4a4a-9aef-09ca1a9d70ad": "Rilling's A Book of Chorale-Settings (Hänssler, 1998-99): one track holds Gnann's organ prelude and the choir's setting, already in a Gerhard Gnann organ file (run 34)",
        "aa34565d-a42d-4dd5-a07f-31329922b710": "Rilling's A Book of Chorale-Settings (Hänssler, 1998-99): one track holds Gnann's organ prelude and the choir's setting, already in a Gerhard Gnann organ file (run 34)",
        "6adb4cf9-9e0b-4840-bb25-4c53e4138787": "Rilling's A Book of Chorale-Settings (Hänssler, 1998-99): one track holds Gnann's organ prelude and the choir's setting, already in a Gerhard Gnann organ file (run 34)",
        "48b12680-c221-44c8-801b-bb184e0e9e0f": "Rilling's A Book of Chorale-Settings (Hänssler, 1998-99): one track holds Gnann's organ prelude and the choir's setting, already in a Gerhard Gnann organ file (run 34)",
    },
}
SHARED_RECORDING_BY_SNAPSHOT["schemelli"] = {
    "0153b8a2-f3a5-4262-a4c0-397d4334ef92": "Georg Jelden and Heinz Schnauffer, Bach Edition Vol. 2 (georg-jelden-1974): the same disc holds Schemelli songs and four-part chorales, and MusicBrainz's representative recording of the disc is already in a Four-part Chorales file; the songs get a file of their own (run 35)",
    "1f17d060-dd0d-4b05-8a9c-dd0fde2b9e72": "Georg Jelden and Heinz Schnauffer, Bach Edition Vol. 2 (georg-jelden-1974): the same disc holds Schemelli songs and four-part chorales, and MusicBrainz's representative recording of the disc is already in a Four-part Chorales file; the songs get a file of their own (run 35)",
    "ef5eeffc-e585-46d2-99ff-2f6d3e6b6c88": "Elly Ameling (elly-ameling-1966): the same disc holds Schemelli songs and four-part chorales, and MusicBrainz's representative recording of the disc is already in a Four-part Chorales file; the songs get a file of their own (run 35)",
    "4f3e459d-56bd-48a1-afb6-a90492212650": "Philharmonic Art Ensemble (philharmonic-art-ensemble-undated): the same disc holds Schemelli songs and four-part chorales, and MusicBrainz's representative recording of the disc is already in a Four-part Chorales file; the songs get a file of their own (run 35)",
    "57dd94b6-896f-4c1d-8cba-4838bf9086b3": "Aki Matsui (aki-matsui-2022-2): the same disc holds Schemelli songs and four-part chorales, and MusicBrainz's representative recording of the disc is already in a Four-part Chorales file; the songs get a file of their own (run 35)",
    "87473c7f-fe67-4c29-9919-feb9621aa16c": "Rilling, A Book of Chorale-Settings (a Gnann organ track; gerhard-gnann-1999-4): the same disc holds Schemelli songs and four-part chorales, and MusicBrainz's representative recording of the disc is already in a Four-part Chorales file; the songs get a file of their own (run 35)",
    "44aa6bec-7855-4e7e-9ad1-3ee6901faa04": "Rilling, A Book of Chorale-Settings (gachinger-kantorei-stuttgart-1998-2): the same disc holds Schemelli songs and four-part chorales, and MusicBrainz's representative recording of the disc is already in a Four-part Chorales file; the songs get a file of their own (run 35)",
    "8ab52e68-7a13-49d7-b073-4775bd0fdbb7": "Rilling, A Book of Chorale-Settings (gachinger-kantorei-stuttgart-1998-2): the same disc holds Schemelli songs and four-part chorales, and MusicBrainz's representative recording of the disc is already in a Four-part Chorales file; the songs get a file of their own (run 35)",
    "b7775757-507c-4c6a-8ebe-6d7b07f8686a": "Rilling, A Book of Chorale-Settings (gachinger-kantorei-stuttgart-1998-2): the same disc holds Schemelli songs and four-part chorales, and MusicBrainz's representative recording of the disc is already in a Four-part Chorales file; the songs get a file of their own (run 35)",
    "77b335f0-53d0-45ad-8c8c-a312da96ebca": "Rilling, A Book of Chorale-Settings (gachinger-kantorei-stuttgart-1998-2): the same disc holds Schemelli songs and four-part chorales, and MusicBrainz's representative recording of the disc is already in a Four-part Chorales file; the songs get a file of their own (run 35)",
    "bf18e73c-690e-4b1d-b697-4af88480485d": "Rilling, A Book of Chorale-Settings (gachinger-kantorei-stuttgart-1998-2): the same disc holds Schemelli songs and four-part chorales, and MusicBrainz's representative recording of the disc is already in a Four-part Chorales file; the songs get a file of their own (run 35)",
    "a279b4e7-bbf1-47e9-851f-81d4d8219016": "Rilling, A Book of Chorale-Settings (gachinger-kantorei-stuttgart-1998-2): the same disc holds Schemelli songs and four-part chorales, and MusicBrainz's representative recording of the disc is already in a Four-part Chorales file; the songs get a file of their own (run 35)",
    "a0104a90-7e94-493c-956b-f5f658f8974c": "Rilling, A Book of Chorale-Settings (gachinger-kantorei-stuttgart-1998-2): the same disc holds Schemelli songs and four-part chorales, and MusicBrainz's representative recording of the disc is already in a Four-part Chorales file; the songs get a file of their own (run 35)",
    "7482818a-14e1-4938-9714-29eaefaacdcb": "Rilling, A Book of Chorale-Settings (gachinger-kantorei-stuttgart-1998-2): the same disc holds Schemelli songs and four-part chorales, and MusicBrainz's representative recording of the disc is already in a Four-part Chorales file; the songs get a file of their own (run 35)",
    "2c9c2bed-42c0-4bbe-be1c-e74947fe2cdf": "Rilling, A Book of Chorale-Settings (gachinger-kantorei-stuttgart-1998-2): the same disc holds Schemelli songs and four-part chorales, and MusicBrainz's representative recording of the disc is already in a Four-part Chorales file; the songs get a file of their own (run 35)",
    "b55b0eaa-2389-407e-9855-465267a59eb4": "Rilling, A Book of Chorale-Settings (gachinger-kantorei-stuttgart-1998-2): the same disc holds Schemelli songs and four-part chorales, and MusicBrainz's representative recording of the disc is already in a Four-part Chorales file; the songs get a file of their own (run 35)",
}
NO_JOIN: set[str] = set()
# Releases that hold parts of one recorded set (volumes of an edition, reissues and samplers of it), per snapshot:
# (release ids, representative recording ID of the row they join, reason). See main(); added in run 34.
JOIN_RELEASES_BY_SNAPSHOT: dict[str, list[tuple[set[str], str, str]]] = {}
JOIN_BY_PLAYER_RELEASE = {
  "flute-works": "a flutist's set is split into the solo Partita, the obbligato sonatas and the continuo sonatas",
  "gamba-sonatas": "a set is split by line-up when a player is credited on only some sonatas",
}

# Instruments the snapshot's `native` list leaves out, per snapshot, with the reason.
NATIVE_EXTRA_BY_SNAPSHOT = {
  "lute-works": (["piano", "clavichord", "fortepiano"], "BWV 996, 998 and 999 survive in keyboard sources or name the harpsichord; "
                 "as for the keyboard works, any Clavier is native (piano filed as modern)"),
  "gamba-sonatas": (["violoncello-piccolo"], "a cello-family instrument like the cello the plan files as native (Bylsma, Wispelwey)"),
  "musical-offering": (["flute", "traverso"], "the trio sonata and the canons name the flute (Frederick the Great's instrument)"),
}

# Facts the snapshot gets wrong or leaves out for one row, per snapshot: representative recording ID ->
# fields to set, with the reason. Fix upstream in MusicBrainz too, then remove the entry here.
OVERRIDE_BY_SNAPSHOT = {
  "organ-trio-sonatas": {
    "6dbd3d1c-404a-4c3d-bc5e-54205629ab7f": ({"performers": [{"name": "Anthony Newman", "role": "organ"}]},
        "Newman's Columbia trio sonatas (1968-70) are on the organ (bach-cantatas.com discography); the row credits him only as 'solo'"),
    "71fe1203-75f3-4994-ab47-b630d9e037ea": ({"place": "Pfarrkirche St. Hilarius Naefels"},
        "the box row joined in credits the Akerk, Groningen, a venue of the cycle's other volumes; the trio sonatas were recorded at Näfels"),
    "3104b3ec-8a4f-4245-904c-d2f5b48e48f4": ({"performers": [{"name": "Miklós Spányi", "role": "organ"}]},
        "'Otto Winter' on the budget box 1000 Meisterwerke is a label pseudonym; MusicBrainz's role credit names Miklós Spányi on the organ"),
    "0d74a445-b3c9-4423-bb06-d3a16608e723": ({"performers": [{"name": "Akademie für Alte Musik Berlin", "role": "ensemble"}, {"name": "Isabelle Faust", "role": "violin"}, {"name": "Xenia Löffler", "role": "oboe"}, {"name": "Bernhard Forck", "role": "violin"}, {"name": "Raphael Alpermann", "role": "harpsichord"}, {"name": "Jan Freiheit", "role": "cello"}], "performance_practice": "historical"},
        "Faust's album with the Akademie für Alte Musik Berlin, a period group: the roles in MusicBrainz name the players; the ensemble played no harpsichord"),
    "88a1b18d-13ec-4547-ad01-1504d50a45a4": ({"performers": [{"name": "Víkingur Ólafsson", "role": "piano"}, {"name": "Halla Oddný Magnúsdóttir", "role": "piano"}], "instrument": "piano", "performance_practice": "modern"},
        "Kurtág's piano duet transcription of BWV 525/i on Ólafsson's From Afar (DG), played on an upright piano"),
    "a24451df-a9ad-4b2a-8b9e-6d2097388ef1": ({"performers": [{"name": "Jan Van Hoecke", "role": "recorder"}, {"name": "Jovanka Marville", "role": "harpsichord"}], "instrument": "recorder", "performance_practice": "historical"},
        "the sonatas arranged for recorder and harpsichord; Marville is credited only as performer"),
    "8dcc39b9-2ebc-40e4-a653-466901412246": ({"performers": [{"name": "Ashley Solomon", "role": "traverso"}, {"name": "Julian Perkins", "role": "harpsichord"}], "instrument": "traverso", "performance_practice": "historical"},
        "The Spohr Collection is Solomon's album on historical flutes (as ashley-solomon-1998); Perkins accompanies"),
    "0ffeb428-50eb-4197-b9ff-417233f8a790": ({"performers": [{"name": "Heiko ter Schegget", "role": "recorder"}, {"name": "Zvi Meniker", "role": "harpsichord"}], "instrument": "recorder"},
        "Bach on Recorder: the recorder leads (as zvi-meniker-undated)"),
    "29461f44-013c-4c0d-9e22-887feb7ae847": ({"performers": [{"name": "Julien Martin", "role": "recorder"}, {"name": "Olivier Fortin", "role": "harpsichord"}], "instrument": "recorder"},
        "Bach Transcriptions: the recorder leads (as olivier-fortin-2021-2 and julien-martin-2021)"),
    "f97b8ca5-ffe1-47cc-b57e-090d75504270": ({"instrument": "violin"},
        "the Largo of BWV 529 arranged for violin and organ; the violin leads (as nadja-zwiener-2022)"),
    "5f1e9966-31da-4d54-9306-65956292ddc8": ({"performance_practice": "historical"},
        "Holland Baroque is a period-instrument group; organ mode does not run the PERIOD_ENSEMBLE check"),
    "628a91bb-d352-4b5f-9625-d22ecd408832": ({"performance_practice": "historical"},
        "La Cetra Barockorchester Basel is a period-instrument group; organ mode does not run the PERIOD_ENSEMBLE check"),
    "a00aef0e-d217-4f09-bb4f-4d1f8ce0fab6": ({"performance_practice": "historical"},
        "Le Petit Concert Baroque is a period-instrument group; organ mode does not run the PERIOD_ENSEMBLE check"),
    "d5bb76d6-bacf-4fb5-9b8b-d2c82c7c28bd": ({"performance_practice": "historical"},
        "Amarillis is a period-instrument group"),
    "19c00df0-5431-44b0-a7fb-a19a2d42bb5b": ({"movements": ["529:1"]},
        "the release's 'Prelude, Largo and Fugue in C' is BWV 545 with the Largo of BWV 529 between; only the Largo belongs here"),
    "abd4f964-cf51-478d-8ef8-2c5f1b60b3ee": ({"performers": [{"name": "Virgil Fox", "role": "organ"}], "instrument": "organ", "arrangement": False},
        "Virgil Fox's Heavy Organ concert (Winterland Ballroom) is played on his touring Rodgers organ; the harp credit is a MusicBrainz error"),
    "7ee5f007-6b15-46b6-b0d8-ac65a507e9e1": ({"performers": [{"name": "Marion Verbruggen", "role": "recorder"}, {"name": "Mitzi Meyerson", "role": "harpsichord"}],
                                             "instrument": "recorder", "performance_practice": "historical", "arrangement": True},
        "the organ trio sonatas arranged for recorder and harpsichord (the album adds the flute sonata BWV 1031); no roles in MusicBrainz"),
  },
  "organ-concertos": {
    "f8067360-7052-424f-ac36-c4a35c16977c": ({"arrangement": True},
        "Bardon with the Kammerorchester Pro Arte München under Redel, on Concertos pour orgue et orchestre: BWV 593 with orchestra, not Bach's solo organ transcription"),
  },
  "other-keyboard-suites": {
    "faac2257-8540-43cf-a0a1-97bc7d1b2cf8": ({"instrument": "piano"}, "Lili Kraus, pianist; no instrument credit"),
    "d348e6bd-aad5-409d-ac9f-4730582fd1f3": ({"instrument": "piano"}, "Rosalyn Tureck's historic recordings 1952-1962: on the piano; no instrument credit"),
    "21a0d730-e2a8-45a9-a55a-d79448a7452c": ({"arrangement": False, "movements": ["822:4", "822:5", "822:6"]},
        "Suzuki Piano School Vol. 4: the three Menuets of BWV 822 on piano, the original text; MusicBrainz links the whole suite"),
    "aca9129e-32ea-470d-9afa-f9449b93e11b": ({"arrangement": False}, "Suzuki Piano School recording: the original text on piano, not an arrangement"),
    "4f2f3fe1-e26e-49fa-9e66-0fdac3e9b847": ({"arrangement": False}, "Suzuki Piano School recording: the original text on piano, not an arrangement"),
    "0fd4fdb4-5370-4574-8812-5a7f04fa93ce": ({"performers": [{"name": "Takako Nishizaki", "role": "violin"}, {"name": "Terence Dennis", "role": "piano"}]},
        "the violin leads (Nishizaki, credited in Japanese); Dennis accompanies"),
  },
  "organ-preludes-fugues": {
    "9024ad53-fca2-4261-a47c-33d93bb994a2": ({"movements": ["536:0", "536:1", "538:0", "538:1"]},
        "Alard's Complete Works for Keyboard 5 plays BWV 536a and 538 on pedal harpsichord; BWV 539 and 542 are not on it (its fantasia and fugue is BWV 904)"),
    "3b2daca4-3748-46c8-8598-f9554da71c06": ({"years": [1966, 1967, 1968]},
        "Richter died in 1981: the 1996 recording date is a reissue's"),
  },
  "organ-free-works": {
    "a7739c9a-54f7-44ae-ae33-ebf991fbb82a": ({"instrument": "violin", "arrangement": True}, "Ayasa is a crossover violinist: her BWV 565 on Too Fast Sword is a violin arrangement"),
    "131a0625-b0c6-4c06-a594-77e6dabc0f2d": ({"arrangement": False}, "BWV 1121 is a manualiter Clavier fantasia from the Andreas Bach Book: on harpsichord it is not an arrangement"),
    "83e86580-dd0a-4a8f-b0f3-d9f2b89419eb": ({"arrangement": False}, "BWV 1121 is a manualiter Clavier fantasia from the Andreas Bach Book: on the lute-harpsichord it is not an arrangement"),
    "22e8576b-1f0d-46ed-8611-4d7e93c7b0d6": ({"instrument": "piano", "arrangement": True},
        "Awadagin Pratt plays his own piano arrangement of the Passacaglia BWV 582 on Transformations (his discography); no instrument credit"),
    "052698c5-7f02-4112-ab00-8c66c0deacdb": ({"performers": [{"name": "Mischa Maisky", "role": "cello"}, {"name": "Daria Hovora", "role": "piano"}], "instrument": "cello"},
        "the Adagio of BWV 564 arranged for cello and piano, led by Maisky"),
    "aaf7add1-96ae-45f5-aa6e-c3ea17e191a6": ({"years": []},
        "Newman's set on Classic Gold was first released in 1976: the 1994 recording date is a reissue's"),
    "6f6185f5-82e7-4df7-822d-7a42173c4e0f": ({"performers": [{"name": "Ton Koopman", "role": "organ"}]},
        "Koopman's organ solos on Geistliche Lieder; Klaus Mertens, joined in from the BWV 588 row, sings only the songs"),
    "077c568a-375a-4c01-adc6-6d1714326845": ({"instrument": "organ", "arrangement": False},
        "Alard's Complete Works for Keyboard 1 (The Young Heir) plays the organ works on the Silbermann organ of Sainte-Aurélie, "
        "Strasbourg (the place credited); the harpsichord credit is the album's"),
    "755cb791-fa3c-437b-ab74-41f4f86388c9": ({"performers": [{"name": "Ton Koopman", "role": "organ"}]},
        "the Pastorale BWV 590 on Early Music Log is Koopman's organ solo (Maria Saal, 2003); the orchestra, choir and singers belong to the cantatas on the album"),
    "a8c1dc95-8181-49cb-8a52-871198e43599": ({"performers": [{"name": "John Anson", "role": "organ"}]},
        "the Fantasia BWV 570 on the Fishponds evensong is the organ voluntary, played by John Anson"),
    "deef9f6b-b68a-46ff-9344-c767e271b564": ({"performers": [{"name": "Mstislav Rostropovich", "role": "cello"},
                                                             {"name": "Vladimir Yampolsky", "role": "piano"}], "instrument": "cello"},
        "the Adagio of BWV 564 arranged for cello and piano: Rostropovich plays the cello, Yampolsky (credited in Cyrillic) the piano"),
    "f2ef9ba8-7106-4e58-b4e4-93a8cfa47999": ({"performers": [{"name": "Heiki Mätlik", "role": "classical guitar"},
                                                             {"name": "Andres Uibo", "role": "organ"}], "instrument": "guitar"},
        "the Adagio of BWV 564 arranged for guitar and organ, led by the guitarist"),
  },
  "chamber-trio-sonatas": {
    "a53771bd-a72b-4e3c-91c7-7a86aae5a491": ({"arrangement": True, "performance_practice": "unknown"},
        "Kammertrio Linz-Wien, on an album of chamber music for guitar, recorder and baroque violin: guitar continuo"),
    "f39cb59e-a840-43f2-ba34-49eba8367b5d": ({"arrangement": True},
        "the group Trio Sonata, on 'More Music for Flute, Oboe and Guitar': BWV 1037 arranged for that trio"),
    "b2d41a52-2487-452c-982e-f047dde10754": ({"performers": [
        {"name": "Musica Antiqua Köln", "role": "ensemble"}, {"name": "Reinhard Goebel", "role": "violin"},
        {"name": "Hajo Bäß", "role": "violin"}, {"name": "Wilbert Hazelzet", "role": "traverso"},
        {"name": "Philippe Suzanne", "role": "traverso"}, {"name": "Jaap ter Linden", "role": "cello"},
        {"name": "Hendrik Bouman", "role": "harpsichord"}], "performance_practice": "historical"},
        "Musica Antiqua Köln's 1980 Archiv trio sonatas, credited player by player in MusicBrainz"),
    "b86bd4ac-a464-4589-8732-4366258e81de": ({"movements": ["1038:0", "1038:1", "1038:2", "1038:3"]},
        "one trio sonata on the Berliner Barock Solisten album (flute, violin, continuo): the Presto linked to BWV 1039 is BWV 1038's"),
    "4b6c1222-5544-44df-8405-b2022fccc076": ({"arrangement": True, "performance_practice": "unknown"},
        "Holliger, Nicolet and others: BWV 1036 played with oboe and flute instead of violin (as their BWV 1029 in run 11)"),
    "a380a7c9-d481-4ab4-86fa-b3a7127c1e64": ({"arrangement": True},
        "Da Gamba: BWV 1038 with a viola da gamba for the flute part"),
    "d53aae5f-ba17-4c97-9875-899c265a0d4d": ({"arrangement": True},
        "BWV 1039 for one recorder and obbligato harpsichord, as in the gamba version BWV 1027"),
    "29eec865-4d1a-40d0-8ace-d11c5faee033": ({"arrangement": True, "performance_practice": "modern"},
        "BWV 1038 for flute and piano, the piano taking the violin part"),
    "f806a310-5a0d-4428-a511-5bc7500c783b": ({"performers": [
        {"name": "Nathan Milstein", "role": "violin"}, {"name": "Erica Morini", "role": "violin"},
        {"name": "Betty Fischer", "role": "piano"}], "performance_practice": "modern"},
        "BWV 1037 needs two violins; the release is The Art of Nathan Milstein"),
    "cc391779-9431-4217-8b2e-30c21ec7c62c": ({"performers": [
        {"name": "Capricornus Consort Basel", "role": "ensemble"}, {"name": "Péter Barczi", "role": "violin"}]},
        "the consort's director plays the violin; the role pairing gave the group his 'conductor' credit"),
    "912fad78-d1ac-47b1-8f37-703cd84e0190": ({"performers": [
        {"name": "Jean‐Claude Gérard", "role": "flute"}, {"name": "Walter Forchert", "role": "violin"},
        {"name": "Sergio Azzolini", "role": "bassoon"}, {"name": "Boris Kleiner", "role": "piano"}]},
        "partners credited only in the roles"),
    "6ef685e3-7a53-4f59-b63a-2e8492ea5428": ({"performers": [
        {"name": "Marten Root", "role": "traverso"}, {"name": "Shunske Sato", "role": "violin"},
        {"name": "Mieneke van der Velden", "role": "viola da gamba"}, {"name": "Benjamin Alard", "role": "harpsichord"}],
        "performance_practice": "historical"}, "no roles in MusicBrainz; Netherlands Bach Society players on period instruments"),
    "d0981c4d-aee8-409d-9e0c-6aa84a2251ac": ({"performers": [
        {"name": "Anna Besson", "role": "traverso"}, {"name": "Benjamin Alard", "role": "organ"},
        {"name": "Ronan Kernoa", "role": "cello"}], "performance_practice": "historical"},
        "an instrumental movement on Van Mechelen's Erbarme dich: the tenor does not play (as in run 11)"),
    "5f13d07c-21f5-4aa8-8298-2bee8bcba46f": ({"performers": [
        {"name": "Bach Collegium Japan", "role": "ensemble"}, {"name": "Masaaki Suzuki", "role": "harpsichord"}]},
        "Suzuki's role credited in Japanese only"),
  },
  "lute-works": {
    "c27d887d-2ea3-42ad-9187-3f4cfc4c0a65": ({"instrument": "guitar", "performance_practice": "modern"},
        "Bream Plays Dowland and Bach (1956): Dowland on lute, Bach on guitar (BWV 998 played in D major); the lute credit is the album's"),
    "bd293948-4cbc-4bbf-be0f-53e9f893c414": ({"instrument": "guitar", "performance_practice": "modern"},
        "Yepes's 1973 DG set of the lute works, on his ten-string guitar (DG credits guitar)"),
    "e0f11ec9-7435-4a7b-9bb8-f098d4b5c90b": ({"performers": [{"name": "Yushan Jiang", "role": "harpsichord"}]},
        "江禹杉, credited in Chinese only; Yushan Jiang on the release's international editions"),
    "f341f7dd-c03b-46e9-bc17-c4abfe3ad386": ({"instrument": "guitar", "arrangement": True},
        "Acoustic Alchemy, a smooth-jazz guitar group"),
    "6c483068-88c0-4b4b-9e52-bba64a57e2b3": ({"instrument": "lute", "performance_practice": "historical"}, "Claire Antonini is a lutenist (Œuvres pour luth)"),
    "234f8e3b-a310-4cc2-961e-7d39517a7c8a": ({"instrument": "lute", "performance_practice": "historical"}, "Clive Titmuss is a lutenist (The Twilight of the Lute)"),
    "7c89bb4f-8e04-4753-97f9-f541b09474c5": ({"instrument": "guitar", "performance_practice": "modern"}, "Filomena Moretti is a guitarist"),
    "54080206-2cee-454d-a300-717165490aad": ({"instrument": "recorder", "arrangement": True, "performers": [
        {"name": "René Clemencic", "role": "recorder"}, {"name": "András Kecskés", "role": "lute"}]},
        "Clemencic (recorder) and Kecskés (lute), Flûte à bec, Luth, & Guitare: the Prelude with recorder"),
    "83450bc1-189b-40db-b8e3-7c6ab8241e30": ({"instrument": "other", "arrangement": True, "performers": [{"name": "Neymar Dias", "role": "viola caipira"}]},
        "Neymar Dias, Feels Bach: played on the viola caipira"),
    "6e60536a-bd8d-4413-a2e0-c6ca05310892": ({"instrument": "flute", "arrangement": True, "performers": [{"name": "Emi Ferguson", "role": "flute"}, {"name": "Ruckus", "role": "ensemble"}]},
        "Ruckus with Emi Ferguson (flute), Fly the Coop: BWV 999 arranged for flute and continuo band"),
  },
  "gamba-sonatas": {
    "64c01010-75cf-477e-a2f7-ce6fd55785fe": ({"performers": [{"name": "Daniil Shafran", "role": "cello"},
                                                             {"name": "Andrei Volkonsky", "role": "harpsichord"}]},
        "roles credited in Cyrillic only"),
    "6a51d113-0208-4327-a6a2-0bb7ccd95650": ({"instrument": "ensemble", "arrangement": True},
        "Holliger, Nicolet and others on a trio-sonata album: BWV 1029 arranged for oboe, flute and continuo"),
    "4690f92a-22ba-45c4-8b57-1bf67f3f9dd1": ({"instrument": "ensemble", "arrangement": True},
        "Sonates en Trio: BWV 1028 arranged as a trio sonata for two flutes and continuo"),
    "b3278980-26eb-4711-8ef6-2db9ac0b2d74": ({"instrument": "ensemble", "arrangement": True},
        "Lifescapes: Bach, a crossover relaxation series by an orchestra; not the sonata as written"),
    "fa7ba7e5-7d87-4f93-8c57-665e32838e1b": ({"instrument": "baroque-cello"}, "Bruno Cocset plays period cellos; credited as cello"),
    "cfb653fb-2df8-4b4b-8d6c-eb611894a7a2": ({"performers": [{"name": "Jordi Savall", "role": "viola da gamba"},
                                                             {"name": "Ton Koopman", "role": "harpsichord"}]},
        "Savall and Koopman's 1977 duo recording (Claydon House); the Amsterdam Baroque Orchestra and a conductor credit are wrong"),
    "c1876a95-7683-4fcc-95be-1a12a3d6f478": ({"instrument": "baroque-cello"}, "Les Basses Réunies is Bruno Cocset's group; he plays the solo part on period cellos"),
    "17e794e0-d991-4683-8c2f-c8d1187de79e": ({"instrument": "ensemble", "arrangement": True, "performance_practice": "historical"},
        "The Rare Fruits Council (period strings) on its Trio Sonatas album: BWV 1029 played as a trio sonata"),
    "724da060-7c8a-4886-a360-e87517172af3": ({"performers": [{"name": "Aleksandr Rudin", "role": "cello"}]},
        "name credited in Cyrillic (Александр Рудин); the pianist is not named"),
    "ebea3461-9c9c-4e1b-a0ed-2e4357be35a4": ({"released": 2000},
        "Alia Vox's release of the 2000 recording; MusicBrainz's 1998 date comes before the sessions"),
    "84afc15a-347c-4c60-8b4b-4fc53d117b8a": ({"instrument": "violoncello-piccolo"},
        "Amarillis's Aria album: BWV 1028 is played on a piccolo cello (MusicWeb review, March 2001)"),
    "b5bc02f1-bd4f-455a-abe8-a4d63fe9c070": ({"performance_practice": "historical"},
        "Bettina Hoffmann (Modo Antiquo) and Fedi, a period-instrument duo; the cello is filed as credited"),
  },
  "flute-works": {
    "d87e0cd2-fc17-45ae-ae1f-a7fe51ba5e88": ({"instrument": "oboe", "arrangement": True}, "Alex Klein is an oboist; no instrument credit"),
    "1ebc9e67-616b-4fe2-9d22-6a7b82aa4c59": ({"performers": [{"name": "Annegret Bauerle", "role": "flute"}]},
        "the roles credit Annegret Bauerle on flute; Marko Simsa narrates the children's album"),
    "1b1e16fb-8ec4-481f-be9e-b40eea26213a": ({"performers": [{"name": "Kimberly Bryden", "role": "oboe"},
                                                             {"name": "Martha Reikow", "role": "cello"}]},
        "the roles credit Bryden (oboe) and Reikow (cello); Tim Story is the album's compiler"),
    "ea794a52-9fbe-4975-8ba1-a0730f7f88d0": ({"instrument": "violin"}, "Sparf plays the violin with Härenstam on guitar, as in his violin-sonata file"),
    "abaa9a25-3b75-46f3-bb6a-561667c2b86c": ({"instrument": "other"}, "the melody is on Frati's mandolin, with guitar accompaniment"),
    "6098ba08-b4d4-4bcf-ae04-c9455fb54ca1": ({"instrument": "recorder"}, "Horacio Franco is a recorder player; no instrument credit (as in run 10)"),
    "094c67bc-9a53-47ea-bc69-3fb24581450f": ({"movements": ["1013:0", "1013:1", "1013:2", "1013:3"]},
        "Russell's discography lists the whole Partita on Air on a G String; MusicBrainz links only the Bourrée"),
    "8fbebf38-6fda-45dd-9a2e-82b0b577f2e5": ({"performers": [{"name": "Sharon Bezaly", "role": "flute"},
                                                             {"name": "Terence Charlston", "role": "harpsichord"}],
                                              "performance_practice": "unknown"},
        "Barocking Together credits only Bezaly (modern flute) and Charlston on BWV 1031; London Baroque came from the joined reissue"),
    "43206f52-eba2-423e-b760-cbf94f76d9c6": ({"instrument": "ensemble", "arrangement": True, "performance_practice": "historical"},
        "The Rare Fruits Council (period strings) on its Trio Sonatas album: BWV 1030 played as a trio sonata"),
    "b55b903a-8cca-4c6b-9582-9d93791a0a8f": ({"released": 2017},
        "the sonatas row's release year; the Partita row's 2006 comes before the 2016 sessions"),
    "84a9c9bc-1650-4a7e-a0a5-416a754a0e86": ({"performers": [{"name": "Emmanuel Pahud", "role": "flute"},
                                                             {"name": "Trevor Pinnock", "role": "harpsichord"},
                                                             {"name": "Jonathan Manson", "role": "cello"}]},
        "Manson plays the cello continuo; his role is not credited"),
    "8926a1bc-85f4-41e7-a1a1-f4ea08a3e13a": ({"performers": [{"name": "Michael Form", "role": "flute"},
                                                             {"name": "Fabio Bonizzoni", "role": "harpsichord"}]},
        "Bonizzoni's role is not credited"),
    "b119ce0f-7e95-495a-89c1-101280bf554d": ({"performers": [{"name": "Paula Robison", "role": "flute"},
                                                             {"name": "Kenneth Cooper", "role": "harpsichord"},
                                                             {"name": "Timothy Eddy", "role": "cello"}]},
        "the Bigger Bach Set credits the three without roles"),
    "e6efe75c-7045-4a34-a905-f062b221b63d": ({"performers": [{"name": "Svetlana Mitriaikina", "role": "flute"},
                                                             {"name": "Alexei Parshin", "role": "organ"}]},
        "roles credited in Cyrillic only"),
    "ec66cf1c-f8fe-48bb-abdf-2b4fa542b46b": ({"performers": [{"name": "Anna Besson", "role": "flute"},
                                                             {"name": "Benjamin Alard", "role": "harpsichord"},
                                                             {"name": "Ronan Kernoa", "role": "cello"}]},
        "instrumental tracks on Van Mechelen's Erbarme dich album; the tenor does not sing in them"),
    "20888a00-b9ab-4b2b-8989-bc3a1fe25515": ({"performers": [{"name": "James Galway", "role": "flute"},
                                                             {"name": "Ursula Dütschler", "role": "harpsichord"}]},
        "BWV 1032 on the album is a flute and harpsichord sonata; the orchestra, conductor and violinist play the concerto"),
    "da429123-0a77-453a-aacb-5e9b187db74f": ({"instrument": "flute"}, "the Moravian Trio's flute sonatas: the flutist's credit is on the joined BWV 1033 row"),
    "3cbed898-2eb3-4598-95ab-253bad84f578": ({"arrangement": True}, "Galway with orchestra (Gerhardt): an orchestral arrangement"),
    "01554053-49c1-4a23-a8e0-a144c63bf0ed": ({"instrument": "recorder", "performance_practice": "historical"},
        "Piers Adams is a recorder player, with Red Priest's period players; no instrument credits"),
    "97eb3b19-fe2a-486b-a148-8535252dcd48": ({"instrument": "recorder", "performance_practice": "historical"},
        "Marion Verbruggen (recorder) and Mitzi Meyerson (harpsichord), period instruments; no instrument credits"),
  },
  "violin-keyboard-sonatas": {
    "8c7367c9-4893-4e1a-bb61-0523a8767ca8": ({"movements": ["1021:2"]},
        "the Brandenburg Consort play the Largo of BWV 1021 as the slow movement of Brandenburg No. 3 (Hyperion's track list); MusicBrainz links the whole sonata"),
    "c8e37a86-2005-4c6a-ab59-5614bcd401f4": ({"performers": [{"name": "Leonid Kogan", "role": "violin"}, {"name": "Vladimir Yampolsky", "role": "piano"}]},
        "Kogan and Yampolsky: the roles are credited in Cyrillic, so no name matches its role"),
    "6b6201d5-8044-49b7-83f3-9999dceb1a85": ({"performers": [{"name": "Marina Kozolupova", "role": "violin"}, {"name": "Maria Yudina", "role": "piano"}]},
        "Kozolupova and Yudina: the roles are credited in Cyrillic, so no name matches its role"),
    "b2b69247-79af-4d66-a810-faa1315c257b": ({"performers": [{"name": "David Oistrakh", "role": "violin"}, {"name": "Lev Oborin", "role": "piano"}]},
        "Oistrakh and Oborin: the roles are credited in Cyrillic, so no name matches its role"),
    "81c7b869-40a8-4dc6-b406-2529c5231f09": ({"performers": [{"name": "Igor Oistrakh", "role": "violin"}, {"name": "Natalia Zertsalova", "role": "harpsichord"}]},
        "Igor Oistrakh and Zertsalova: the roles are credited in Cyrillic, so no name matches its role"),
    "a46cb46b-acb8-47c6-b9d4-c13319fc1d4f": ({"performers": [{"name": "Janine Jansen", "role": "violin"}, {"name": "Jan Jansen", "role": "harpsichord"}]},
        "Jan Jansen is credited on harpsichord for the sonatas but missing from the track credit"),
    "f419a501-b61b-4a95-8ccb-b6e44230ff29": ({"performers": [{"name": "Shunske Sato", "role": "violin"}, {"name": "Menno van Delft", "role": "harpsichord"}], "performance_practice": "historical"},
        "Sato and van Delft (Netherlands Bach Society): baroque violin and harpsichord; no credits in MusicBrainz"),
    "a6789016-4a33-4dc5-acc5-8a513e014cde": ({"instrument": "violin"},
        "David Oistrakh, violinist; no instrument credit"),
    "e2cca82a-2691-460d-a1d8-629f1784d4a0": ({"instrument": "violin"},
        "Emmanuelle Dauvin, violinist (Pièces pour violon et basse); no instrument credit"),
    "e59754ce-912b-4cc1-a784-44d57d93d85b": ({"instrument": "recorder", "arrangement": True},
        "Horacio Franco, recorder player, on a Bach and Beatles crossover album"),
    "82e44550-6e9e-4888-a7c4-5af471561aa5": ({"instrument": "other", "arrangement": True},
        "Per Arne Glorvigen, bandoneon"),
    "870896eb-18b4-4eae-998d-268a4ee2d20d": ({"performers": [{"name": "Capriccio Stravagante", "role": "ensemble"}], "instrument": "violin", "performance_practice": "historical"},
        "Capriccio Stravagante on Il Violino: BWV 1024 for violin and continuo; the group is credited, not its violinist"),
    "4e3822ea-5e83-4bdd-99a2-1d623cfa6549": ({"performers": [{"name": "Sonnerie", "role": "ensemble"}], "instrument": "violin", "performance_practice": "historical"},
        "Sonnerie (Monica Huggett's group) in BWV 1021 and 1023, the violin and continuo sonatas; the group is credited, not its violinist"),
    "a8d6d504-992c-4684-8b11-5ed6f710d6f3": ({"performers": [{"name": "Trio Settecento", "role": "ensemble"}], "instrument": "violin", "performance_practice": "historical"},
        "Trio Settecento: Rachel Barton Pine on baroque violin, with continuo"),
    "1d100057-109f-474d-8802-2d0a40f5af37": ({"performers": [{"name": "Ensemble Gaudior", "role": "ensemble"},
        {"name": "Alexandra MacCracken", "role": "violin"}, {"name": "Elena Tsai", "role": "harpsichord"}]},
        "Ensemble Gaudior: MacCracken (violin) and Tsai (harpsichord) are credited for the track but not in its artist credit"),
    "e9459ec6-9373-4b13-81df-c3c2f8391163": ({"arrangement": True},
        "Lara St. John with Langlamet on harp in place of the harpsichord"),
    "4246ae83-2f09-4348-8c1f-18e69852e982": ({"performance_practice": "historical"},
        "Alice and Nikolaus Harnoncourt and Tachezi: period instruments"),
    "076c5943-f196-4439-b345-a8edf1319b28": ({"performance_practice": "historical"},
        "Manze, Egarr and ter Linden: period instruments"),
    "0b8a43e6-2824-4402-9b46-6194789bd51e": ({"performance_practice": "historical"},
        "Huggett and Koopman: period instruments"),
    "b0bf54af-4786-4e72-89a4-b109cbcf2b69": ({"performance_practice": "historical"},
        "Huggett, Cunningham and Meyerson: period instruments"),
    "ebff4be7-867a-408f-a6d8-078ca050f4a8": ({"performance_practice": "historical"},
        "Holloway, Moroney and Sheppard: period instruments"),
    "cc69ac77-10d9-464d-b2e6-fb55bf2f07b9": ({"performance_practice": "historical"},
        "Podger, Pinnock and Manson: period instruments"),
    "60d64b4b-4b47-4ca8-835c-eaac5663b74a": ({"performance_practice": "historical"},
        "Beyer and Hantaï: period instruments"),
    "ff302624-4fe7-49f7-bacd-e239ee8c43bb": ({"performance_practice": "historical"},
        "Banchini and Bötticher: period instruments"),
    "4acd0909-3344-484a-a9ae-78447d809250": ({"performance_practice": "historical"},
        "Goebel and Hill: period instruments"),
    "c96f3a19-56fd-4de0-a9bf-3dc9ed197180": ({"performance_practice": "historical"},
        "Goebel, Bouman and ter Linden: period instruments"),
    "165a948b-0152-42b6-8209-55c57089d17a": ({"performance_practice": "historical"},
        "Terakado and Bonizzoni: period instruments"),
    "1681abc3-e1f7-46bf-bcdd-98e01902f936": ({"performance_practice": "historical"},
        "Terakado and Bonizzoni: period instruments"),
    "9552b96d-6531-49c5-8ff9-7004c9c84d5e": ({"performance_practice": "historical"},
        "Terakado and Henstra: period instruments"),
    "52ad3974-36c6-4780-8709-c700aa3830d5": ({"performance_practice": "historical"},
        "Wallfisch, Nicholson and Tunnicliffe: period instruments"),
    "19f703d8-bc01-4765-8c33-ad23141c969a": ({"performance_practice": "historical"},
        "van Dael and van Asperen: period instruments"),
    "c536fd11-4765-4ddb-9dc4-d6b6cf781fc8": ({"performance_practice": "historical"},
        "Comberti and Tilney: period instruments"),
    "5761b409-ba05-467f-85e0-2acbca311d3e": ({"performance_practice": "historical"},
        "Biondi and Alessandrini: period instruments"),
    "04e08ac8-ef35-4068-b29a-368f41b9cad0": ({"performance_practice": "historical"},
        "Carmignola and Marcon: period instruments"),
    "3a42af2f-df54-4616-ba8d-1a130a39b18a": ({"performance_practice": "historical"},
        "Schröder and Ingólfsdóttir: period instruments"),
    "7d66126e-f468-456b-a53c-ae2e1412839d": ({"performance_practice": "historical"},
        "Valetti and Frisch: period instruments"),
    "2ae987e2-5467-4f0f-98de-4225f39be90f": ({"performance_practice": "historical"},
        "Malgoire and Rannou: period instruments"),
    "01f6d52d-e41c-453d-a5e1-c389001ac1a0": ({"performance_practice": "historical"},
        "Schmitt, Jansen and Gervreau: period instruments"),
    "677c81dc-c7d0-4ee7-8da5-5c70b7c19907": ({"performance_practice": "historical"},
        "Otávio Santos and Belder: period instruments"),
    "609a7672-77ed-4728-8f12-449f050b2c3e": ({"performance_practice": "historical"},
        "Catherine Manson and Koopman: period instruments"),
    "4c48c518-c434-4861-9676-af93fa53e0ec": ({"performance_practice": "historical"},
        "Lucy Russell and Butt: period instruments"),
    "e724acc5-c1b5-49a1-8152-156fd14627bf": ({"performance_practice": "historical"},
        "Schayegh and Halubek: period instruments"),
    "f2c85d4c-149f-4003-975d-cf99382d8128": ({"performance_practice": "historical"},
        "Christine Busch and Johannsen: period instruments"),
    "edb03a39-b17d-4ca6-b335-32e8a0e29d38": ({"performance_practice": "historical"},
        "Siranossian, Máté and García Alarcón: period instruments"),
    "d037dcf5-f100-436e-af69-3ceaf1a771e2": ({"performance_practice": "historical"},
        "Glodeanu and Haas: period instruments"),
    "e394b50b-ebd1-4645-8e57-079b8ac11a75": ({"performance_practice": "historical"},
        "Hirasaki, Ghielmi and Camporini: period instruments"),
  },
  "musical-offering": {
    "6bd83dce-d70a-4916-a01e-9cee43b5a3e1": ({"arrangement": True}, "Chailly and the Concertgebouw play the Ricercar a 6 in Webern's orchestration"),
    "8056e03d-1333-4b61-bd28-1744c054bb73": ({"instrument": "ensemble"}, "the Munich Instrumental Ensemble is a group; MusicBrainz gives it no type"),
    "58061be1-81fb-4d5f-9958-b70d384f2783": ({"performers": [
        {"name": "Gunārs Larsens", "role": "violin"}, {"name": "Christiane Jaccottet", "role": "harpsichord"},
        {"name": "Aurèle Nicolet", "role": "flute"}, {"name": "Markus Nyikos", "role": "cello"},
        {"name": "Piotr Jan Milewski", "role": "violin"}, {"name": "Max Lesueur", "role": "viola"},
        {"name": "Alfred Steinauer", "role": "double bass"}]},
        "credited in Cyrillic on the 1977 release; Latin names and roles from the same rows' instrument credits"),
    "3a3b9cb5-1dc1-4168-8697-23ba75953711": ({"performance_practice": "historical"}, "Arita, Terakado, Wakamatsu and Nakano: period instruments (transverse flute, baroque strings)"),
    "4ae4a1ee-d525-429a-b15f-1392c78fabac": ({"performance_practice": "historical"}, "the Kuijkens and Kohnen, DHM 1994: period instruments"),
    "e6280388-eff5-425b-ab84-ea46cbd1dbd0": ({"performance_practice": "historical"}, "von der Goltz, Kaiser and Behringer (Freiburger Barockorchester players): period instruments"),
    "f8a62950-7961-497c-9619-a050dd0f6ecc": ({"performance_practice": "historical"}, "Hazelzet (traverso), ter Linden and Ogg: period instruments"),
    "e5a51a43-1816-40f2-b89c-d7698ccf378c": ({"performance_practice": "historical"}, "Moroney, Holloway, ter Linden and See: period instruments"),
  },
  "clavier-ubung-ii": {
    "d85ae950-852b-4653-9c50-fa55854acca8": ({"instrument": "fortepiano"}, "Toby Sermeus, Bach's Piano Silbermann 1749: a Silbermann fortepiano copy"),
    "99b8b346-9242-47ba-aa2e-9edf474555e3": ({"instrument": "organ"}, "Kei Koito, organist, on Organ Masterworks Vol. II; no instrument credit"),
    "38f03114-6153-40fa-81c7-3de965c8432c": ({"performers": [{"name": "Rinaldo Alessandrini", "role": "harpsichord"}], "instrument": "harpsichord"},
        "the Italian Concerto is solo: Concerto Italiano and the conductor credit belong to the concertos on the same albums"),
    "f6655e44-ba0d-4787-9789-d06ca6022ca1": ({"instrument": "harpsichord"},
        "Landowska recorded the Italian Concerto on harpsichord; the piano credit comes from the compilation's title, The Piano Masters"),
    "3962d116-3ebf-48bb-8d4f-180aa972282e": ({"arrangement": False},
        "the claviorganum (harpsichord and organ in one) is a historical keyboard, native to a Clavier work"),
    "a4334c5f-9399-4cbe-9e67-15fd3e160ba1": ({"performers": [{"name": "Barbara Matthias", "role": "performer"}]},
        "the Italian Concerto is solo: the orchestra and conductor are credited for the Brandenburg Concertos on the same album"),
    "3f614938-9a27-40da-80a5-918d2b837083": ({"instrument": "harpsichord"}, "Andrew Appel, harpsichordist; no instrument credit"),
  },
  "art-of-fugue": {
    "fb15748c-f29d-402e-9501-e9c741242024": ({"arrangement": True}, "oboe d'amore, bass oboe, cor anglais and bassoon (Paillard's 1977 Erato set): winds are an arrangement for the open-score work"),
    "7d6d9d6d-4317-4799-8c28-07160f62e765": ({"instrument": "harpsichord"}, "Lengellé and Morabito, the two-harpsichord pieces of the 1977 Erato set"),
    "7e58f597-0139-4696-b120-6e3ed94fd70e": ({"instrument": "fortepiano"}, "Toby Sermeus, Bach's Piano Silbermann 1749: a Silbermann fortepiano copy"),
    "bd5461d4-c2cb-4cb3-91fe-bc445e944866": ({"instrument": "piano"}, "Konstantin Lifschitz, pianist; no instrument credit"),
    "45f5123b-b84a-42d1-992b-7f3d2fe15376": ({"instrument": "piano"}, "Schaghajegh Nosrati, pianist; no instrument credit"),
    "69fd0e65-3041-47ca-9bfd-1482b1908e8e": ({"instrument": "piano"}, "Albert Cano Smit, pianist; no instrument credit"),
    "51112582-8d25-44f4-aa5a-3339574614b4": ({"instrument": "organ"}, "Wolfgang Rübsam, Das Orgelwerk; no instrument credit"),
    "7c02db84-fabf-429f-ab54-5aa4006d52b9": ({"instrument": "piano"}, "Joanna MacGregor, pianist, Counterpoint; no instrument credit"),
    "71b8ca58-26b5-4ec7-b669-f7a7276d519a": ({"arrangement": True}, "Austrian Art Gang, a jazz ensemble: a crossover arrangement"),
    "96160808-8c2a-40c4-998c-754c8f5a31be": ({"arrangement": True},
        "KPM library compilation Essential Classic Barocco: an orchestral arrangement, like its Italian Concerto track"),
  },
  "inventions-sinfonias": {
    "941ed019-30d3-43be-abe7-731c7665bdcd": ({"arrangement": True}, "Carl Palmer (ELP drummer), Works Volume 1: a rock arrangement"),
    "7891f183-69bc-4eae-951e-69795408202d": ({"arrangement": True}, "Don Dorsey's Bachbusters: synthesizer arrangements"),
    "149a2ed4-5d36-4981-892d-bcd31aefa4e1": ({"arrangement": True}, "Romain Leleu (trumpet) and Thomas Leleu (tuba)"),
    "25e4d294-e1c4-4786-a699-fabe8461e159": ({"arrangement": True}, "Rachel Podger (violin) and Alex Rolton (cello), Duologues"),
    "e55cab64-65f0-410b-b093-6099f0d8755c": ({"arrangement": True}, "Bach re-invented: Dinnerstein with Absolute Ensemble and Järvi, a crossover arrangement"),
    "3e282955-dcaf-4450-a291-cf4d31adf579": ({"instrument": "piano"}, "Walter Gieseking, pianist; no instrument credit"),
    "90974026-180b-4449-afb4-f0a3b5240c38": ({"instrument": "piano"}, "Lili Kraus, pianist; no instrument credit"),
    "d39aa73c-c110-47a5-94de-22716f25fd2e": ({"instrument": "piano"}, "João Carlos Martins, pianist; no instrument credit"),
    "e108e081-d02a-4eae-9d5d-f695dfcd33fa": ({"instrument": "piano"}, "Simone Dinnerstein, pianist; no instrument credit"),
    "987ac9a2-aeaa-4efc-a969-f029dcafb85d": ({"instrument": "piano"}, "Claudio Colombo, pianist; no instrument credit"),
    "64763adb-825f-4d41-ae5f-6d297b1fcce0": ({"instrument": "piano"}, "Dan Tepfer, pianist; the Inventions are played as written between his own Reinventions"),
    "2b4fdf38-9319-46c9-a7d6-bccde298c1d8": ({"instrument": "piano"}, "Alexander Borovsky, pianist; no instrument credit"),
    "5091c92c-e0a7-4b2e-8f59-945f7d1bfa92": ({"arrangement": False}, "Suzuki Piano School recording: the original text on piano, not an arrangement"),
    "9b1b43ba-ab99-4392-8650-7d65a64bc506": ({"instrument": "ensemble"}, "a big band; guitar came from one sideman's credit"),
    "d1d94280-247a-4953-bcd6-471444d92973": ({"performers": [{"name": "Stick&Bow", "role": "marimba and cello"},
                                                             {"name": "Luc Beauséjour", "role": "harpsichord"}],
                                              "instrument": "ensemble", "arrangement": True},
        "two Sinfonias on Stick&Bow and Beauséjour's trio-sonata album; the keyboard-soloist rule kept only Beauséjour"),
    "d450c82a-5373-46d3-ba5c-1df687b73807": ({"arrangement": True}, "Satoru Shiota, jazz pianist, on his solo album piano solo = solo salt"),
    "47d46da6-b109-4188-a280-0b774ece9cfc": ({"instrument": "ensemble", "arrangement": True},
        "eight players, live, in two-voice Inventions: an ensemble arrangement, not one keyboard"),
    "795d4a75-14cc-4d33-872e-8b6828463af9": ({"instrument": "ensemble"},
        "Da Gamba: organ, violin, harpsichord and two gambas credited across the album; which play the Invention is not known"),
  },
  "partitas": {
    "56df13cd-74c2-4bc9-ab40-aa572b5e7fe5": ({"instrument": "fortepiano"},
        "Bach's Piano Silbermann 1749: played on a copy of a Silbermann fortepiano, credited as piano"),
    "09cdac89-6f97-48a0-bdd7-12adbe65371d": ({"instrument": "viola"}, "Nobuko Imai is a violist; credited as violin"),
    "65486ec9-196a-44e6-b027-65f435161e14": ({"arrangement": False},
        "the complete Partita No. 1 on piano, released as the soundtrack of Akerman's A Couch in New York"),
    "e19a63f5-6db5-4619-af99-54df75369aa4": ({"instrument": "piano"}, "Jeremy Denk, pianist; no instrument credit"),
    "933c0e72-eee3-4ffd-a549-0a34645e5382": ({"instrument": "piano"}, "Francesco Tristano, pianist; no instrument credit"),
    "f0b13d7d-2258-4b9d-9177-570322800e9c": ({"instrument": "piano"}, "Anatoly Vedernikov, pianist; no instrument credit"),
    "d0b58c22-a1ae-48ab-a09a-7ab5f79d3f8d": ({"instrument": "piano"}, "Maria Grinberg, pianist; no instrument credit"),
    "d9a1de01-19b6-48ef-8548-d5bb647b9c30": ({"instrument": "piano"}, "David Theodor Schmidt, pianist; no instrument credit"),
  },
  "toccatas": {
    "fb7debbd-f152-4f2f-b264-7c4e3a781d4c": ({"performers": [{"name": "Christiane Jaccottet", "role": "harpsichord"}], "instrument": "harpsichord",
        "arrangement": False}, "Jaccottet's harpsichord set of the seven Toccatas on a compilation; the cellist Klaus-Peter Hahn is credited for other tracks"),
    "59757306-98c3-470f-83d4-95fab62c88f3": ({"performers": [{"name": "Emily Hoile", "role": "harp"}], "instrument": "other", "arrangement": True},
        "Emily Hoile, harpist, on her harp album Ballade: an arrangement"),
    "438131b6-d75d-4194-ac7c-bdd3c502102c": ({"instrument": "harpsichord"}, "Andrew Appel, harpsichordist; no instrument credit"),
    "3fd60911-7702-40a9-8ca3-2fff57c03228": ({"instrument": "harpsichord"}, "Blandine Verlet, harpsichordist; no instrument credit"),
    "3106aefa-4f4e-47a0-a747-e2df975184a2": ({"instrument": "piano"}, "Martha Argerich, pianist; credited only as soloist"),
    "6f4b8190-4393-464c-af81-c393da1e5a74": ({"instrument": "piano"}, "Maria Grinberg, pianist; no instrument credit"),
    "1be0e621-d62f-493e-bb67-3ce3494b57ef": ({"arrangement": False},
        "the claviorganum (harpsichord and organ in one) is a historical keyboard, native to a Clavier work"),
    "27ced1ac-9de7-4496-b54a-1cba7eeb1532": ({"arrangement": False},
        "the claviorganum (harpsichord and organ in one) is a historical keyboard, native to a Clavier work"),
    "5e03c337-8f1f-470f-9a0d-034a6e895dc7": ({"performers": [{"name": "Christiane Jaccottet", "role": "harpsichord"}], "instrument": "harpsichord"},
        "BWV 916 is a solo harpsichord filler on a Brandenburg disc: the orchestra and conductor are credited for the concertos"),
    "60669986-a2df-42b9-8654-bdbc12ebb357": ({"movements": ["912:0", "912:1", "912:2"]},
        "Halubek's Hamburg album has the whole Toccata (as BWV 912a) in three tracks; only the last is linked"),
    "8a8c9270-00c5-4734-acb8-a26e121f2342": ({"instrument": "harpsichord"}, "All of Bach (Netherlands Bach Society), Felix Meritis 2015: Ruckers-copy harpsichord"),
    "6bcd3172-ba34-4362-ab70-e27532d66faf": ({"performers": [{"name": "Yushan Jiang", "role": "harpsichord"}]},
        "江禹杉, credited in Chinese only; Yushan Jiang on the release's international editions"),
  },
  "keyboard-preludes-fugues": {
    "b3b172a7-4a9e-4801-b7cc-f200ad2c8fe1": ({"instrument": "harpsichord"},
        "Leonhardt's Telefunken recordings (SAWT 9512, 1967; SAWT 9571, 1970), reissued in Bach 2000, are on harpsichord, not organ"),
    "c7880b3b-b0b6-475e-a95c-3d0f335217a7": ({"instrument": "harpsichord"},
        "Philips 416 141 (rec. Haarlem, Dec 1984): BWV 904 on a harpsichord (Dowd after Mietke), credited as clavichord"),
    "a7e98492-2b98-4f70-a3ec-ef4746eb967e": ({"performers": [{"name": "Aapo Häkkinen", "role": "clavichord"}]},
        "C. P. E. Bach is credited as composer of the album's other works, not as a performer"),
    "50194a88-2b12-4db1-a1df-1bab8b12a5d4": ({"performers": [{"name": "Siebe Henstra", "role": "harpsichord"}], "instrument": "harpsichord", "arrangement": False},
        "Da Gamba (van Doeselaar and others): BWV 917 is played by the harpsichordist Siebe Henstra alone"),
    "3f9e044a-a6cb-407f-a54f-3016dcf4e804": ({"performers": [{"name": "Emil Gilels", "role": "piano"}]}, "Emil Gilels, credited in Cyrillic only"),
    "f7cbe360-1086-49eb-8c4e-4c6aa49f5e5a": ({"performers": [{"name": "Benjamin Alard", "role": "organ"}, {"name": "Gerlinde Sämann", "role": "soprano"}]},
        "Alard's Complete Works for Keyboard 1: the chorale BWV 957 is Alard's, on organ; the soprano sings the chorale melody"),
    "52390b5b-01a7-4d43-80c8-992cc38a3298": ({"movements": ["902:0", "902:1"]},
        "Collins 70032 has the whole Prelude and Fughetta BWV 902; only the Prelude is linked"),
    "c75e982f-066f-4526-88c2-569d1c2d671d": ({"instrument": "harpsichord"}, "All of Bach (Netherlands Bach Society), Voorburg 2015: Couchet-copy harpsichord"),
    "b5601538-2b05-4fb3-93c6-fee344b68eea": ({"instrument": "harpsichord"}, "All of Bach (Netherlands Bach Society), Concertgebouw 2015: Gräbner-copy harpsichord"),
    "bc3906aa-bbfa-4888-8c36-832a42d71281": ({"instrument": "harpsichord"}, "All of Bach (Netherlands Bach Society), Antwerp 2016: Dulcken-copy harpsichord"),
    "6beb2bcd-9183-4715-a859-e19b96a7c42c": ({"instrument": "harpsichord"}, "All of Bach (Netherlands Bach Society), Muiden 2017: Taskin-copy harpsichord"),
    "18d1d004-1167-404f-a98a-722797432939": ({"performers": [{"name": "Silvia Kind", "role": "harpsichord"}]}, "the Swiss harpsichordist's usual spelling"),
    "d11ab5cc-37fd-4a75-95e2-19948f4cc0cf": ({"performers": [{"name": "Yushan Jiang", "role": "harpsichord"}]},
        "江禹杉, credited in Chinese only; Yushan Jiang on the release's international editions"),
    "e2e6676f-55a1-4e56-96e2-be0929835bc3": ({"performers": [{"name": "Aapo Häkkinen", "role": "harpsichord"}], "instrument": "harpsichord",
        "arrangement": False}, "Häkkinen plays harpsichord (Bach 333); 'guest' is a credit role, not an instrument"),
    "13cc7525-e781-4aa5-adf1-ff12437ff5c5": ({"instrument": "piano"}, "Igor Levit, pianist; no instrument credit"),
    "07793f91-ccc1-4e2e-90a6-3c54d0507d19": ({"instrument": "harpsichord"}, "Andrew Appel, harpsichordist; no instrument credit"),
    "795b3b64-8d94-4f4d-acd8-0c6c7834dea1": ({"instrument": "harpsichord"}, "Francesco Corti, harpsichordist; no instrument credit"),
  },
  "keyboard-transcriptions": {
    "a707f18d-d130-41f0-8fe2-308e1214855f": ({"instrument": "harpsichord", "performance_practice": "historical"},
        "Naoki Kitaya's 8 concerti per clavicembalo: the harpsichord leads, with a continuo of cello and theorbo added (an arrangement)"),
    "20782c12-6e09-4e07-91e1-2d31c7b2d766": ({"instrument": "harpsichord", "performance_practice": "historical"},
        "Naoki Kitaya's 8 concerti per clavicembalo: the harpsichord leads, with a continuo of cello, theorbo and plucked strings added"),
    "2dc1ffad-4bf9-45f3-bce6-a3271e035c6b": ({"arrangement": True},
        "Bardon with Kammerorchester Pro Arte München and Redel, 'Concertos pour orgue et orchestre': Bach's solo keyboard concertos scored for organ and orchestra"),
    "9baa0084-51c3-45f8-b401-247adc48cde9": ({"arrangement": True, "performance_practice": "unknown"},
        "Gabriela Montero's Bach and Beyond, 'improvisations on themes by J. S. Bach': her improvisation on the Adagio of BWV 974"),
    "4ee7bfa9-a8be-4d00-82eb-04c400d7cef2": ({"performers": [{"name": "Sebastian Knebel", "role": "harpsichord"}]},
        "solo harpsichord transcriptions: Sebastian Knebel plays; Ensemble Fürsten-Musik is only the release's artist credit"),
    "52239131-6ec9-4a96-93cf-67df39b677b4": ({"instrument": "organ"}, "Olivier Vernet's Intégrale pour orgue; no instrument credit"),
    "76f247ad-c861-4370-afdb-d125c4209cc1": ({"performers": [{"name": "Justin Taylor", "role": "harpsichord"}],
        "instrument": "harpsichord", "performance_practice": "historical", "arrangement": False},
        "Le Consort's Specchio veneziano: the Larghetto of BWV 972, listed as from the harpsichord concerto, is a solo for the group's harpsichordist, Justin Taylor"),
  },
  "keyboard-sonatas-variations": {
    "7d084a9a-59ef-4c3c-9b81-f09b51e8b67d": ({"instrument": "harpsichord"}, "Andrew Appel, harpsichordist; no instrument credit"),
    "70193c85-d059-4fdd-a979-bb32845eca65": ({"instrument": "piano"}, "Lili Kraus, pianist; no instrument credit"),
    "d347bc43-9237-4d23-86d7-5b91b16ea7f5": ({"instrument": "piano"}, "Maria Grinberg, pianist; no instrument credit"),
    "3b1b20e0-84f2-430d-b57c-edf396f9b100": ({"instrument": "piano"},
        "Rosalyn Tureck's c. 1962 BWV 992 (Decca 'A Bach Recital', her first recording of it) is on the piano; no instrument credit"),
  },
}

# Run 19 (the Orgelbüchlein): many rows are hymn or carol albums whose choir is the track's credit.
EXCLUDE_BY_SNAPSHOT["orgelbuchlein"] = {
    "b63aa333-6f60-40af-9d1d-f5ed4d418eb1": "the King's College choir sings the hymns on Best Hymns 100 (1967); the chorale melodies, not Bach's organ preludes BWV 601, 603 and 610",
    "a24d59ef-0b24-464f-92f6-b05c830d7967": "the Washington National Cathedral girl choristers sing 'In thee is gladness' from the hymnal supplement Wonder, Love, and Praise; the hymn, not the organ prelude BWV 615",
    "37a4b3a8-b92b-449f-b0c6-b7a40221b8d0": "Capella Fidicinia and the Rostocker Motettenchor's Christmas Music: a sung setting of 'Vom Himmel hoch', not the organ prelude BWV 606",
    "28c4cd7c-8e30-4452-9790-7db23dab899e": "the Pueri Cantores children's choir sings 'Vom Himmel hoch' on a Christmas carol album (Stille Nacht); the hymn, not the organ prelude BWV 606",
    "e7ed29c8-9f7d-4836-bf9f-cd8d510aca24": "Rilling's Figuralchor on a magazine sampler (Classic CD 83) sings a chorale on 'Das alte Jahr vergangen ist'; no organist, so not the organ prelude BWV 614",
    "e904583b-fda4-4645-83d6-f42ff41a8c82": "the monks and choristers of Buckfast Abbey sing the carol 'Der Tag, der ist so freudenreich'; the hymn, not the organ prelude BWV 605",
    "31707f2c-fae8-4535-9bba-aa72f5d2de2b": "the Ukulele Orchestra of Great Britain's Christmas album Never Mind the Reindeer plays the carol 'Vom Himmel hoch', not the organ prelude BWV 606 (as the sung carol albums above)",
    "ab8a2f7b-0a55-4eab-b7ee-3c89a5cba107": "'Download Format Test Album' is a MusicBrainz test release with no date or label; no identifiable performance of BWV 607",
    "2a5cc624-043f-4280-b47b-89c4adfc1a2d": "the Dunedin Consort and Butt are the album's credit on the St John Passion liturgical reconstruction (Linn, 2013); the organist of its chorale preludes BWV 618, 620 and 621 is not named (as the Hamburger Kammerorchester in run 17)",
}
JOIN_BY_SNAPSHOT["orgelbuchlein"] = {
    "cd3ee2a7-bd68-4f8b-8aef-ba25c17f4131": ("b32c1ee4-3473-490a-a6ff-be9b45c3ac33", "Rilling's A Book of Chorale-Settings (Hänssler, 2000): the organ preludes on every volume are Gerhard Gnann's, recorded 1998-99; the Bach-Collegium, the Gächinger Kantorei and Rilling are the albums' credits for the sung chorales"),
    "3f2575a3-a5b6-4fd5-8900-adf4292dbcb9": ("b32c1ee4-3473-490a-a6ff-be9b45c3ac33", "Rilling's A Book of Chorale-Settings: Gnann's organ preludes (the role credit names him); the Bach-Collegium credit is the album's"),
    "68f15867-c8a2-4c29-8241-0b8656f0c011": ("b32c1ee4-3473-490a-a6ff-be9b45c3ac33", "Rilling's A Book of Chorale-Settings: Gnann's organ preludes; the Bach-Collegium credit is the album's"),
    "aa34565d-a42d-4dd5-a07f-31329922b710": ("b32c1ee4-3473-490a-a6ff-be9b45c3ac33", "Rilling's A Book of Chorale-Settings: Gnann's organ preludes; the Gächinger Kantorei credit is the album's"),
    "8f409a85-c364-4d00-b720-089394911020": ("f9730f61-bc46-48d4-ac24-bc547ec97ff4", "Jesus bleibet meine Freude (1997): Kalfus's organ preludes, the Bambini di Praga credit is the album's for its sung pieces"),
    "ec9c2ab5-13e3-4992-a16a-a009a91a272e": ("911c5513-6a3c-4f14-bebb-fb29738f49f5", "the Thomaner Christvesper (1995): Böhme plays the organ preludes; the choir and Biller are the album's credit"),
    "f770fe5d-f0c5-49c4-88d8-45dbb8fa59c1": ("16199060-f508-404e-b1e5-a84b45808f1b", "BBC Music's A Bach Christmas (2005, Eton College School Hall): the role credit names David Goode on the organ; the Rodolfus Choir sings the disc's chorales"),
    "fee5d41b-faf0-4ea4-89f0-848ff4b43188": ("c150e1d1-162e-4802-a0c5-773d5f072854", "The Piano Masters reissues Lipatti's only recording of Busoni's BWV 639 (Radio Geneva studio); the Domenico Scarlatti artist credit is the compilation's"),
    "6f75a07d-0ba4-41f5-a344-1497d5b6053b": ("cf619d80-ebf0-48be-a537-9b81d103f440", "Alard's Complete Works for Keyboard 7 (Harmonia Mundi, 2022): one Orgelbüchlein, with the chorales sung by two choirs; the collector split it by choir"),
    "926dde9a-78dd-4ee0-aa23-3bddaac1f5e5": ("cc90b3ba-d4fd-42cb-b03f-f11e6808ee2a", "Rogg's first Bach cycle at the Grossmünster (1961-64): volume 4 (1976 issue, BWV 622-644) and volume 16 (BWV 600-621) are the two halves of one Orgelbüchlein, sharing only BWV 626"),
    "3f4da245-89e8-44b9-b22b-afb63a5c91b0": ("b8f30f32-0ccc-4745-be11-234523c448e9", "the other half of Werner Jacob's Orgelbüchlein on the same EMI Organ Works release (da441518): the two rows share three preludes and together make all 45"),
    "fc1f1c61-def5-47dd-b909-17471793b18e": ("b8f30f32-0ccc-4745-be11-234523c448e9", "Werner Jacob's BWV 619 (Ponitz, 1979; a row with no artist credit) belongs to his Orgelbüchlein in the EMI Organ Works cycle"),
    "56b73e3f-d7a6-424b-8030-5498640c9337": ("b537d16b-68b9-4d78-b8bb-508dd06ba279", "Fagius's Complete Organ Music box (BIS, 1993) reissues his BIS Orgelbüchlein, recorded at Mariefred in 1986 (as his boxes in runs 17 and 18)"),
}
OVERRIDE_BY_SNAPSHOT["orgelbuchlein"] = {
    "b32c1ee4-3473-490a-a6ff-be9b45c3ac33": ({"performers": [{"name": "Gerhard Gnann", "role": "organ"}], "place": "Église Saint-Jean-Baptiste de Saessolsheim"},
        "the A Book of Chorale-Settings rows joined in add their albums' choir, orchestra and conductor credits and venues (Jesuitenkirche, Stadthalle Sindelfingen); the preludes are Gnann's alone, at Saessolsheim"),
    "f9730f61-bc46-48d4-ac24-bc547ec97ff4": ({"performers": [{"name": "Jan Kalfus", "role": "organ"}]}, "organ solo; the Bambini di Praga row joined in adds the album's choir"),
    "911c5513-6a3c-4f14-bebb-fb29738f49f5": ({"performers": [{"name": "Ullrich Böhme", "role": "organ"}]}, "organ solo; the Thomanerchor row joined in adds the album's choir and conductor"),
    "16199060-f508-404e-b1e5-a84b45808f1b": ({"performers": [{"name": "David Goode", "role": "organ"}]}, "organ solo; the Rodolfus Choir row joined in adds the disc's choir"),
    "c150e1d1-162e-4802-a0c5-773d5f072854": ({"performers": [{"name": "Dinu Lipatti", "role": "piano"}]}, "Lipatti alone; Domenico Scarlatti is a composer credit on the compilation row joined in"),
    "cf619d80-ebf0-48be-a537-9b81d103f440": ({"performers": [{"name": "Benjamin Alard", "role": "organ"},
                                                             {"name": "Chœur d'enfants de la Maîtrise de Notre-Dame de Paris", "role": "choir"}, {"name": "Émilie Fleury", "role": "conductor"},
                                                             {"name": "Ensemble Vocal Bergamasque", "role": "choir"}, {"name": "Marine Fribourg", "role": "conductor"}]},
        "Alard plays the preludes; the choirs sing the chorales between them"),
    "3ac95dfd-db51-4ae2-8488-d8dd576d11fb": ({"performers": [{"name": "Kevin Bowyer", "role": "organ"}, {"name": "Det Fynske Kammerkor", "role": "choir"}, {"name": "Alice Joensen", "role": "conductor"}]},
        "Das Orgelbüchlein (1995): Bowyer plays the preludes, the choir sings the chorales"),
    "f164dd85-7d80-4c9e-9cd6-ac2fb6d9b5e2": ({"performers": [{"name": "George Herbert", "role": "organ"}]},
        "Advent Live, Volume 3: the organ voluntaries are played by George Herbert (the role credit); the choir is the album's credit"),
    "3f2b91ab-c6af-466e-963e-d8a5c03bb339": ({"performers": [{"name": "Henry Fairs", "role": "organ"}]},
        "Carols from St Chad's: the organ voluntary is played by Henry Fairs; the choir and its conductor are the album's credit"),
    "fef3af39-eb1d-4a78-99bf-b08ebab0cbc9": ({"instrument": "ensemble", "arrangement": True},
        "Eastman Brass with James Johnson (organ) on A Thousand Pearls: BWV 625 arranged for brass and organ"),
    "0ca120b0-5a1c-4c31-a61e-a0546ddcc7f2": ({"instrument": "other", "arrangement": True},
        "Isao Tomita's Kosmos (1977) is a synthesizer album: BWV 639 arranged for synthesizers"),
    "1893c3bd-d9f1-41b6-82f6-378426e7764a": ({"instrument": "unknown", "arrangement": True},
        "Heaven Pierce Her's ULTRAKILL soundtrack (2026) is electronic video-game music using BWV 639"),
    "4e27f504-1495-4d40-ba6e-38b9e71a2025": ({"arrangement": True},
        "Le Chemin de la Croix: BWV 641 with Odile Samoël's voice over Père Vincent-Marie's organ (as odile-samoel-2015 in run 17)"),
    "e5b72e6d-7ef5-4a10-b8d1-599738569e52": ({"instrument": "voices-and-instruments", "arrangement": True},
        "Van Mechelen's Erbarme dich (A Nocte Temporis): BWV 601 for tenor, flute, cello and organ"),
    "60d5aee7-0eda-47f7-8e6d-dc9adb0682fe": ({"instrument": "ensemble", "arrangement": True},
        "Soli Deo Gloria (2020): BWV 617 with the Ricercar Consort and Foccroulle's organ; Foccroulle's organ solo on the album is filed separately"),
}

# Run 20 (the Schübler Chorales and the Great Eighteen).
EXCLUDE_BY_SNAPSHOT["schubler"] = {
    "d5975ca9-2563-4a0a-8b31-a8d091d7f000": "the 25th Philips Christmas concert at St. Michaelis, Hamburg (1986): only the conductor Schünicke is credited, no organist; 'Wachet auf' there is almost certainly sung, not the organ chorale BWV 645 (as Rilling's Figuralchor in run 19)",
}
JOIN_BY_SNAPSHOT["schubler"] = {
    "4f3fe94d-736d-4afc-a435-f2dc2c7de9ae": ("da25e624-c100-4647-8f38-dde6990b933b", "Preston's DG The Organ Works box (2000) reissues his DG Schübler disc of 1991-92; he recorded the set once for DG, so the box row's 1999 date and Trinity College venue belong to other works on the same disc"),
    "902ae6db-65ab-49aa-9739-3e4c9ab2ac97": ("e091986a-2205-4777-900e-e45ba0b92b9e", "Alain's Chorals pour Orgue (Erato, first released 1984, Saint-Donat) takes BWV 645 and 650 from her second Erato cycle at Saint-Donat (1978-80), released the same year"),
    "637b3510-e01c-4eb0-92b3-74632665f704": ("70b19da4-fb7d-4207-a17a-9752f8588724", "Preston's Organ Favourites (Westminster Abbey, first issued 1990, undated) reissues BWV 645 and 650 from his Westminster Abbey Schübler set of 1964 (The World of the Organ)"),
    "121be56a-5dc1-4e6b-9baa-082b2ed90557": ("148ac4a4-d17c-4f08-9434-0c32ab44afcf", "Szathmáry's Organ Works (fde9d07b, 1991): the undated BWV 648-650 are the other half of the Schübler set recorded at the Academiehuis in 1978 on the same release"),
    "2afe2785-dfd4-4928-b82e-6466433c1e0e": ("4b324b5f-9e38-404f-befa-88d018d3c300", "Fagius's Complete Organ Music box (BIS, 2005; no artist credited on the row) reissues his Volume 1 Schübler Chorales, Kristine kyrka 1983 (as his boxes in runs 17-19)"),
}
EXCLUDE_BY_SNAPSHOT["great-eighteen"] = {
    "429a9529-4505-4f96-95b8-3e9feeb8737d": "Weinberger's Organ Works Vol. 3: Orgelbüchlein Part 1 (cpo) opens with BWV 599 'Nun komm, der Heiden Heiland', linked to BWV 659 by mistake; his BWV 659 is in his 1998-99 Leipzig set",
    "75c7243b-28c8-4f88-90ed-64b3d6e746b2": "Calmus Ensemble's Luther Collage is an a cappella album of Luther hymn settings: 'Nun komm, der Heiden Heiland' sung, not the organ prelude BWV 659",
    "d643e9f7-bb3c-4e84-b26b-55e5b4c06864": "Hinübergehen (1993) is Joachim-Ernst Berendt's anthology of late works; Berendt, the jazz writer who compiled it, is credited as the artist of BWV 668, and the organist is not named",
    "94926faf-ad4f-4f6d-9f68-8a183cffea14": "Gardiner's Pilgrimage volume 9 (Thomaskirche, 2000): the choir and orchestra sing the chorale 'Vor deinen Thron' (BWV 327), not the organ prelude BWV 668; no organist is credited",
    "6e50b8ef-e7b4-45c1-ba62-30cff8c12ca3": "a church choir's Christmas Eve service sings the hymn 'Nun komm, der Heiden Heiland' ('Savior of the nations, come'); the hymn, not the organ prelude BWV 659 (as the carol albums in run 19)",
}
JOIN_BY_SNAPSHOT["great-eighteen"] = {
    "fed43360-cf2f-42c9-ac4f-16956e8b48d4": ("aedfa1bd-e85e-4ad9-8f3e-068f47eeb672", "Rübsam's Das Orgelwerk (Philips, 15f1eef5): the undated Leipzig chorales and the 1977 BWV 654 and 659 are one set from his 1977 cycle on the same release (as in run 18)"),
    "39feef2d-11e6-4c21-ac8d-e0a5eaeefd76": ("ccb0b082-c707-451c-aa9e-9b896cd89afa", "Hans Otto's Orgelwerke auf Silbermann-Orgeln (undated, Freiberg Cathedral): BWV 667 from his Freiberg Silbermann cycle of 1970, whose Vol. III holds the other Leipzig chorales"),
    "9140a809-bb55-4100-b5b3-81a5b0fd17fd": ("8f439374-eda5-42af-af6c-8da1d833788e", "Fagius's Complete Organ Music box (BIS, 2005; no artist credited on the row) reissues his Volume 1 Leipzig chorales, Kristine kyrka 1983 (as his boxes in runs 17-19)"),
}
OVERRIDE_BY_SNAPSHOT["schubler"] = {
    "da25e624-c100-4647-8f38-dde6990b933b": ({"years": [1991], "place": None},
        "the DG box row joined in adds a 1999 date and Trinity College Chapel that belong to other works on the box"),
    "1387da2f-4c1b-49f4-bf35-0ba995ff31ba": ({"performers": [{"name": "George Herbert", "role": "organ"}]},
        "Advent Live, Volume 3: the organ voluntary is played by George Herbert (the role credit); the choir and Nethsingha are the album's credit (as in run 19)"),
    "b4a34bdb-6a47-4eea-9cd4-e517f95b51f1": ({"instrument": "voices-and-instruments", "arrangement": True},
        "Tragicomedia's Notenbüchlein für Anna Magdalena Bach: 'Wachet auf' with John Potter (tenor), harp and lute, not the organ chorale"),
}
OVERRIDE_BY_SNAPSHOT["great-eighteen"] = {
    "2a589232-1268-47a6-be05-635b197e2ebd": ({"movements": ["654:0"]},
        "Schoenberg's two chorale-prelude orchestrations (1922) are BWV 654 and the Orgelbüchlein 'Komm, Gott Schöpfer' BWV 631, not BWV 667"),
    "10fec515-d38e-4ea3-a91d-b87c38260106": ({"movements": ["654:0"]},
        "Schoenberg's orchestrations of 1922: BWV 654 and BWV 631, not BWV 667 (as 2a589232)"),
    "f16e3081-4988-401a-bb5c-b10605f8cde4": ({"performers": [{"name": "George Herbert", "role": "organ"}]},
        "Advent Live, Volume 3: the organ voluntary is played by George Herbert (the role credit); the choir and Nethsingha are the album's credit"),
    "73407e43-0b9d-4716-8884-93e68026dd5d": ({"performers": [{"name": "Eberhard Kraus", "role": "organ"}], "instrument": "organ", "arrangement": False},
        "Eberhard Kraus, the Regensburg organist: his organ recording of BWV 659 reissued on a Christmas compilation, with no instrument credit"),
    "5937d1df-33ad-4d32-9d95-11abbe07c561": ({"instrument": "ensemble", "arrangement": True},
        "Music for Brass & Organ: BWV 654 arranged for the Thompson Brass Ensemble with Barbara Bruns at the organ"),
    "213efd35-6785-477d-a64b-fd7542550508": ({"performers": [{"name": "Capricornus Consort Basel", "role": "ensemble"}, {"name": "Péter Barczi", "role": "violin"}], "performance_practice": "historical"},
        "Ich bin vergnügt (cantatas 51, 82, 84): BWV 655 played as an instrumental trio by the period group, whose director Barczi plays the violin (as cc391779 in an earlier run)"),
    "a4860a08-d895-4f93-aafa-4b8e19cc3435": ({"performers": [{"name": "Masaaki Suzuki", "role": "organ"}], "instrument": "organ", "arrangement": False},
        "Masaaki Suzuki Plays Bach Organ Works, Vol. 6 (Martinikerk, Groningen, 2023): the row has no instrument credit, but the series is organ solo (Vol. 7 is credited on organ)"),
    "6adb4cf9-9e0b-4840-bb25-4c53e4138787": ({"performers": [{"name": "Gerhard Gnann", "role": "organ"}], "place": "Église Saint-Jean-Baptiste de Saessolsheim"},
        "Rilling's A Book of Chorale-Settings: the organ preludes are Gnann's, at Saessolsheim; the Gächinger Kantorei, Rilling and Sindelfingen belong to the sung chorales (as in run 19)"),
}
EXCLUDE_BY_SNAPSHOT["clavier-ubung-iii"] = {
    "5d4913b4-2f71-4690-9d67-e61ea8676a07": "Princess Evangile original soundtrack (visual-novel game, 2011): a background cue by the game's composer Takao Matsuura linked to the whole of BWV 552; not a performance of it (as the anime cues excluded earlier)",
}
JOIN_BY_SNAPSHOT["clavier-ubung-iii"] = {
    "dea63595-f264-418d-af89-d1331234c3d4": ("5a78d70d-00e1-4240-a4ff-5c030fd784f4", "Gould's Complete Bach Collection (Sony, 2012) reissues his only St Anne, the Fugue alone on the organ of All Saints Kingsway, Toronto, 1962 (classite.com); the piano credit and the Prelude link are the box's"),
    "06a57e86-82b9-4f69-b000-a47cd4cac341": ("a235aeb5-045d-490c-9fe2-3f6d64fe0d94", "Rübsam's Das Orgelwerk (Philips, 15f1eef5): the undated chorales and Duets are the rest of his 1977 Clavier-Übung III on the same release (as in runs 18 and 20)"),
    "7a0920bf-4155-481d-9e53-a4142f436d8d": ("feb8d267-d09a-408d-a397-fab74ad503d7", "Walcha's DG compilation Toccata und Fuge d-moll (1975) gives the Grote Sint Laurenskerk, Alkmaar, where his only St Anne is the 1962 recording (his other stereo 552 is Strasbourg, 1970)"),
    "23b24dbc-8ad9-4ca7-ab4c-1d531af591a7": ("ec52f56b-d487-4631-b191-4efaa5a55abd", "Koopman's Organ Spectacular (Teldec, 2001) is a Teldec compilation; his Teldec BWV 552 and 682 are the Freiberg Clavier-Übung III of 1996 (Organ Works, Volume 5)"),
    "17de6f48-052a-4647-b139-cc67c1cb5b43": ("f23554d7-853f-4ee0-88d2-c4578e309c15", "Hurford's Organ Works (Decca, 2003) reissues his Argo/Decca cycle of 1974-86, which holds his only Clavier-Übung III (as his Organ Works Vol. 1 in run 17)"),
    "e9bb9524-4f96-4ab1-a5f3-52e6057671f1": ("84262710-3d4f-4156-8ca4-7d8e59d601b4", "Veselá's Clavier Übung III. Teil (Supraphon, Rudolfinum): the undated BWV 684 is the one large chorale missing from the 1986 row on the same release"),
    "b8c3f204-2667-4fc9-9ca0-b08e21221d29": ("46e6b697-1664-42bb-8d05-f39610a340d5", "Fagius's Complete Organ Music box (BIS, 2005; no artist credited on the row) reissues his Bach Edition Clavier-Übung III, Fredrikskyrkan 1989 (as his boxes in runs 17-20)"),
    "116275d4-f934-49d9-80bc-589c5842d7ea": ("7d976c5b-1389-4dd5-89f1-68aabc7621bc", "Rilling's A Book of Chorale-Settings (Hänssler): the organ preludes on every volume are Gerhard Gnann's, recorded 1998-99 (as in run 19)"),
}
JOIN_BY_SNAPSHOT["magnificat"] = {
    "c55098a2-ef95-4006-95a3-a4cb2e38c96b": ("7caf38bf-dc13-4c02-9731-81433ad2c79c",
        "Gloria: Classical Music for Reflection and Meditation reissues one chorus of Summerly's Naxos Magnificat (Schola Cantorum of Oxford, Northern Chamber Orchestra, 1993); the release title is not an arrangement"),
    "885fa26f-3cb1-4f59-84e6-b50698e35040": ("7caf38bf-dc13-4c02-9731-81433ad2c79c", "Naxos Life and Works reissues Ward and Summerly's Naxos Magnificat (1993)"),
    # Checker, run 22: performances split over a compilation and the original album, or by a dated and an undated row.
    "32affc21-e2d5-4d29-93bb-71131513646d": ("deaf19c0-16d4-4b3f-812a-e0c8733110f9", "Cleobury, the AAM and King's College Choir (King's College Chapel, 1999-2000): the opening chorus on 100 Best Sacred Works, the rest on the album"),
    "1402a1cb-254c-42fc-8cba-a0feb2bc75f8": ("169428d2-718d-4bb8-9f61-9e630acfc991", "Marriner's Magnificat (Abbey Road, 1990): the opening chorus and the rest on two releases"),
    "5366806e-d94e-464b-a70b-c0f81d1509da": ("50e4253d-e59c-44f5-b604-8f1950f55b6d", "Corboz at the Temple de Lutry (1979): the choruses on Splendeurs du baroque, the arias on Cantates célèbres; the movements complement exactly"),
    "05aa83fb-de9b-4c37-8901-3db2ec97e6b6": ("2c9614ad-efca-484b-bda1-ab9c176e731a", "Christophers (1991): an undated track of the same release, the one movement the dated rows lack"),
    "80bf0369-cf4e-4937-9d45-e6fa13b3da62": ("de287db0-fa85-466d-8a09-a51ca6e1bdae", "Radu and Ama Deus on The 99 Most Essential Bach Masterpieces: an undated and a dated row of one release, complementary movements"),
    "61728dd5-630a-4ba2-b685-74404723942f": ("913ead1d-b5a0-4874-ba10-b14337d939bf", "Bernstein's only audio Magnificat is the Columbia recording of 18 Dec 1959 (bach-cantatas.com); 1962 is a reissue with the same singers and Schola Cantorum"),
    "52eb45ba-425f-4a0f-821a-2a67291b0738": ("14b731ac-d661-41a5-bcfa-ca26209ea6c3", "Schmidt-Gaden's Collegium Aureum recording (Lenggries, 1972): the same five soloists"),
    "00205889-dd91-40d6-a619-d938bced3a51": ("c50195eb-c706-41f9-a4b4-066341adea38", "Best of the Great Composers reissues Barenboim's 1968 EMI recording (Popp, Pashley, Tear, Hemsley)"),
    "a726b11a-8f08-420c-8ef8-92b82c64d2c7": ("1fff5cda-8af3-4363-a96b-1475aa2e5868", "High-Tech Chöre reissues Gardiner's 1983 Philips recording (Argenta, Kwella)"),
    "5928f50d-d8c0-4830-97b8-438f40bf3e79": ("8d916c1f-1497-46f5-aa56-2b4136a96773", "a Classic FM compilation reissues the opening chorus of Harnoncourt's 1984 Teldec recording"),
    "789ce137-faa2-4929-8849-d1cb28e7cc59": ("6d0c88d5-42f3-43c2-b164-b80867ec13e5", "a compilation reissues the opening chorus of Richter's 1961 Archiv recording, his only audio Magnificat"),
    "eb15af71-0230-4247-94bf-fb1f7953f08e": ("6d0c88d5-42f3-43c2-b164-b80867ec13e5", "a compilation reissues the opening chorus of Richter's 1961 Archiv recording, his only audio Magnificat"),
    "979b521a-5e86-4c4e-8c02-3608adad3498": ("df414f55-7789-46a5-8dac-d8882fd6730f", "Ledger, the ASMF and King's College Choir in King's College Chapel: the same recording on Magnificats & Messa di Santa Cecilia"),
    "ebf094ed-1dcb-4805-a630-5149580a432b": ("913ead1d-b5a0-4874-ba10-b14337d939bf", "the Schola Cantorum's choruses of Bernstein's 1959 Columbia Magnificat"),
    "e72e96ef-4f7d-4b8d-8e97-cedb5fa85cb8": ("913ead1d-b5a0-4874-ba10-b14337d939bf", "the Schola Cantorum's choruses of Bernstein's 1959 Columbia Magnificat, on the 1962-dated reissue"),
    # BWV 243a, collected on 23 Nov 2026
    # Checker, 23 Nov 2026 (re-collection with 243a)
    "aed652cc-3824-455b-9739-9e970aaf0fcd": ("df414f55-7789-46a5-8dac-d8882fd6730f", "A King's College Christmas reissues Ledger's 1976 Argo Magnificat (King's College Chapel, March 1976; Palmer, Watts, Tear, Roberts): D major with the four Christmas interpolations, which MusicBrainz links to BWV 243a"),
    "8b7ba89f-43e1-499e-b6fa-12686e28a1ae": ("df414f55-7789-46a5-8dac-d8882fd6730f", "the 'Vom Himmel hoch' interpolation of Ledger's 1976 Magnificat on A King's College Christmas"),
    "f9bfe74e-50c1-421a-831e-129a139e5cae": ("df414f55-7789-46a5-8dac-d8882fd6730f", "the arias of Ledger's 1976 Magnificat on Magnificats & Messa di Santa Cecilia"),
    "194d38d5-30ec-425d-9e17-a2f37caf4ef6": ("42fb77ed-3464-42d5-9395-8398e7f90988", "an Israeli compilation (2000) reissues the opening chorus of Koopman's Erato Magnificat (Waalse Kerk, 1996); the link to BWV 243a is MusicBrainz's"),
    "dc095cbc-6c50-48bb-b6c8-5a932b12055b": ("15cd2a35-0450-4253-aaeb-ce02f945d302", "Couraud's only Magnificat is the Stuttgart recording of July 1956 (bach-cantatas.com); the 1958 LP credits the orchestra as Staatsorchester Stuttgart"),
    "d5817345-3ff2-4ec2-8a29-aefeafa7aafa": ("de287db0-fa85-466d-8a09-a51ca6e1bdae", "100 Heavenly Classics reissues movements of Radu's Ama Deus Magnificat (1996)"),
    "d21d5932-e244-4633-9a7d-6e24c8cbb645": ("2c9614ad-efca-484b-bda1-ab9c176e731a", "The Sixteen's Silent Night (Coro) reissues the Gloria Patri of Christophers' 1991 Magnificat"),
    "a6c5bfbe-cc61-4d20-a320-464be8f80d13": ("dde7d4cb-7054-4d6c-b0eb-2ca6541f357a", "Higginbottom's E-flat Magnificat with New College Choir and the King's Consort on the BBC Music disc: one aria dated 1996, the rest undated"),
    "f13d7a89-ba89-4cc9-8d87-156f3f278bc1": ("1801a53c-d068-443e-bb7c-72f814ad661f", "Hengelbrock's E-flat Magnificat (2002): an undated aria of the same release"),
    "18cc97ed-bdf6-42df-8f68-64c49d9b478e": ("2bc69746-81d6-42ae-bc16-f343557e0ff6", "Preston's E-flat Magnificat with Christ Church Cathedral Choir and the AAM (1978): the choruses on Ode to Joy, the rest on the Vivaldi/Bach album; 7 and 9 movements make the 16"),
    "68360034-83e8-4a36-bb50-7369fc305d3a": ("c0c1bc22-8c50-4ad9-9e68-d4465c95ee13", "Rilling's 1979 recording on 1 heure 1 vie avec Bach ('Albert Krause' is Adalbert Kraus); it has the Christmas interpolations, as the 1979 set does"),
}
EXCLUDE_BY_SNAPSHOT["magnificat"] = {
    "8308e61d-bf6b-4381-867d-46bf5a599517": "The Ultimate Bach Album credits the opening chorus to the Ama Deus Chorus and to Rilling at once; the two cannot both be right, and both have their own recordings in this snapshot",
    "b90999c6-93ba-49e2-898f-44a657597135": "Quadromania reissues Rilling's 1979 recording (Augér, Murray, Watts, Schöne; bach-cantatas.com) under a wrong 1967 date and with Wenk from other tracks; joining it would carry the wrong year into the 1979 set",
    "2c8fbdee-47ce-4cc0-81f0-63b42f0463c9": "Philip Smith's Orchestral Excerpts for Trumpet: a study recording of the trumpet part with spoken commentary, not a performance",
}

OVERRIDE_BY_SNAPSHOT["magnificat"] = {
    "df414f55-7789-46a5-8dac-d8882fd6730f": ({"movements": [f"243:{i}" for i in range(15)], "performers": [
        {"name": "Choir of King's College, Cambridge", "role": "choir"}, {"name": "Academy of St Martin in the Fields", "role": "orchestra"},
        {"name": "Philip Ledger", "role": "conductor"}, {"name": "Felicity Palmer", "role": "soprano"},
        {"name": "Helen Watts", "role": "contralto"}, {"name": "Robert Tear", "role": "tenor"},
        {"name": "Stephen Roberts", "role": "bass"}]},
        "Ledger's Argo Magnificat (ZRG 854, King's College Chapel, March 1976) is BWV 243 in D major 'with four Christmas interpolations' (NYPL and ECU catalogues, Qobuz); MusicBrainz links the reissues to 243a. 'Virga Jesse' has no entry in 243.yaml"),
    "7ce6affb-93ba-4924-a82d-1ba876e56851": ({"movements": [f"243a:{i}" for i in range(16) if i != 12]},
        "Rilling's Vox Christmas Magnificats (Figuralchor der Gedächtniskirche, mid-1960s; Gundermann, Rütgers, Equiluz, Wenk) is the E-flat BWV 243a (bach-cantatas.com, Rilling V-14); MusicBrainz links most tracks to 243. No track is linked to Virga Jesse"),
    "ad267b63-939b-4171-b94e-8675059482d0": ({"movements": ["243a:2", "243a:6", "243a:9"]},
        "Eschenburg and the Rostocker Motettenchor sing the three chorale interpolations of the E-flat Magnificat (bach-cantatas.com, BWV 243a)"),
    "49eeaef1-5888-4a73-b72f-dcbf02f1150d": ({"movements": ["243a:2", "243a:6", "243a:12"]},
        "Biller's Christvesper der Thomaner: Christmas interpolations sung on their own, which belong to the E-flat BWV 243a"),
    "317f44ee-b391-47b1-a67a-ffbf98b5d432": ({"movements": [f"243a:{i}" for i in range(16)]},
        "Gardiner's SDG Magnificat in E-flat / Missa in F: only the solo row is in MusicBrainz; the album holds the whole work"),
    "e673ab03-dad9-428a-b81c-4e0a87a56696": ({"performers": [{"name": "Gaechinger Cantorey", "role": "ensemble"}, {"name": "Hans-Christoph Rademann", "role": "conductor"}]},
        "Rademann directs the Gaechinger Cantorey; MusicBrainz credits him only as performer"),
    "4eae90ab-1268-4cab-bb4a-db14af884117": ({"performers": [{"name": "Columbia Broadcasting Concert Orchestra", "role": "orchestra"}, {"name": "Daniel Saidenberg", "role": "conductor"}, {"name": "Carol Brice", "role": "contralto"}]},
        "Carol Brice, contralto, with Saidenberg conducting; both are credited only as performer"),
    "6f15ce34-e80c-4671-b9f8-30609e052600": ({"performance_practice": "historical"},
        "Rykkvin sings with the Orchestra of the Age of Enlightenment, a period-instrument group credited only in the roles"),
    "7b2db7d7-d998-4385-8594-82d7b6de4be9": ({"instrument": "viola", "arrangement": True},
        "Cantus (2015): Adrien La Marca plays the aria 'Et misericordia' on the viola, with his brother's cello and Les Ambassadeurs; no singer is credited"),
    "36e0a22e-e1c2-4b65-903e-4d04a3a9f651": ({"performers": [
        {"name": "Bach Collegium Japan", "role": "ensemble"}, {"name": "Masaaki Suzuki", "role": "conductor"},
        {"name": "Miah Persson", "role": "soprano"}, {"name": "Akira Tachikawa", "role": "countertenor"},
        {"name": "Gerd Türk", "role": "tenor"}, {"name": "Chiyuki Urano", "role": "bass"}]},
        "Suzuki is credited as Masaaki Suzuki and as 鈴木雅明 (the conductor credit); the soloists' voices are not in MusicBrainz"),
    "169428d2-718d-4bb8-9f61-9e630acfc991": ({"performers": [
        {"name": "Academy of St Martin in the Fields", "role": "orchestra"}, {"name": "Academy of St Martin in the Fields Chorus", "role": "choir"},
        {"name": "Sir Neville Marriner", "role": "conductor"}, {"name": "Barbara Hendricks", "role": "soprano"},
        {"name": "Ann Murray", "role": "mezzo-soprano"}, {"name": "Jean Rigby", "role": "alto"},
        {"name": "Uwe Heilmann", "role": "tenor"}, {"name": "Jorma Hynninen", "role": "baritone"}]},
        "Marriner's Philips Magnificat (Abbey Road, Dec 1990; MusicWeb): Ledger, Felicity Palmer, Stephen Roberts and Helen Watts belong to another recording on the reissue"),
    "84d4373c-f49d-41b2-ba86-da05f96bdb60": ({"performers": [
        {"name": "Pro Arte Kammerorchester München", "role": "orchestra"}, {"name": "Kurt Redel", "role": "conductor"},
        {"name": "Margarethe Bence", "role": "alto"}, {"name": "Helmut Krebs", "role": "tenor"},
        {"name": "Jean-Pierre Rampal", "role": "flute"}]},
        "Rampal's Complete Erato Recordings vol. 1: the two arias are sung (Bence, Krebs, Redel's Pro Arte orchestra; MusicWeb), with Rampal in the flute obbligato"),
}

JOIN_BY_SNAPSHOT["mass-in-b-minor"] = {
    # Checker, run 22: performances split over releases or rows, and compilation reissues of sets on file.
    "84af7804-46e9-4672-8a89-3f9ce093c3d6": ("60bfce50-5183-45be-b7db-1e2fd814e532", "Jeffrey Thomas and the American Bach Soloists (St Stephen's, 1992): the undated Credo-to-Agnus rows of the same release complete the dated Missa"),
    "8608ab3f-c16f-4e83-a90c-7229eb6f7118": ("c17cb7fd-95f3-4666-90f2-ec368d370705", "Solti's Decca Mass (Orchestra Hall, Jan 1990, live; bach-cantatas.com): the Et incarnatus on Grammy Champion is the one movement the set lacks"),
    "8a5071c0-3656-4260-b3e9-dd487fd154ef": ("c17cb7fd-95f3-4666-90f2-ec368d370705", "Grandi Voci (Decca) reissues von Otter's arias from Solti's 1990 Mass"),
    "8ed02d30-119d-455b-b5a6-4e28a6d642ba": ("ca3d407f-409d-4198-ad1b-f069f65747cb", "Shaw's Telarc Mass (Atlanta, Mar 1990): Telarc's Choral Masterpieces has the Credo choruses, Osanna and Dona; with the album's rows they make the 27 movements"),
    "266461ce-0e7d-4517-b1f6-f4ac53153f6e": ("ca3d407f-409d-4198-ad1b-f069f65747cb", "Shaw's Telarc Mass (1990): the Dona nobis pacem on Choral Masterpieces"),
    "05601cfa-ebc9-43d2-91d9-21be8694dde1": ("84ff74a0-79e3-4d44-b349-f07b5d538fae", "an Israeli compilation (2000) reissues Koopman's only audio Mass in B minor (Erato, 1994)"),
    "3fe10e5b-ac84-451f-b598-a6a786ba3cdb": ("5bb5f973-bf9b-44c4-ab47-2cceb5f0f8d4", "Naxos Life and Works reissues Brembeck's Naxos Mass (Bratislava, 1992)"),
    "1d3c1727-1d05-4416-a892-57459d656d80": ("5bb5f973-bf9b-44c4-ab47-2cceb5f0f8d4", "the Benedictus compilation reissues Brembeck's Naxos Mass (1992)"),
    "4c6b5e88-363b-426f-afbf-ae2596c0b384": ("0222b4ea-e156-47b4-8311-f60325e2818a", "EMI's 100 Best Sacred Works reissues Jochum's EMI Mass (Herkulessaal, 1980); his 1957 set is Philips"),
    "175f8224-41e0-4472-b6f6-e8bb0316d54d": ("8fd682a0-3b30-4038-a091-6a4c3d90fe2e", "Leonhardt recorded the Mass once (DHM, Haarlem, 1985), with the same choir and La Petite Bande; a compilation reissues it"),
    "5334b520-ae2b-4554-b454-b360b9151e7b": ("65d9d47b-67a0-4fab-876a-6df9143953f6", "Harmonia Mundi's A New Approach to J. S. Bach reissues Scholl's Agnus Dei from Herreweghe's 1996 Mass"),
    "ce65842c-d4e8-4349-9456-4a61b8545721": ("a5cf9731-a3bb-42c0-bff3-443180ea35b7", "Howard Crook's Benedictus is from Herreweghe's 1988 Virgin Mass, reissued on a 1989 sampler"),
    "1b938067-e6ab-45c6-b9ce-5cafa2ee532e": ("aee6a594-5d2f-4f04-ac56-1fc2d70fc83d", "Bartoli's Qui sedes with Chung and the Santa Cecilia orchestra: one 1998 recording on two compilations"),
    "276ca246-f8ef-403b-931a-fc7087db32b6": ("fc28f9f9-e2f7-49a3-9ceb-9a462ce8cd58", "Deller's Vanguard Agnus Dei with Leonhardt's ensemble, reissued under a Deller Consort credit"),
    "481758f9-a509-4b9a-a6f5-1969510d0f20": ("fc28f9f9-e2f7-49a3-9ceb-9a462ce8cd58", "Les Voix de cristal reissues Deller's Vanguard Agnus Dei"),
    "0ca56a24-02a8-414d-8fdd-8d657851173b": ("1f133597-21d0-4477-ad59-4f91465fea6a", "Dominic Miller's Shapes (2003): his Qui tollis with the Budapest Film Orchestra, the same track on two releases"),
    "e07b3cb0-f2c8-4cc3-8f6e-793a03473e5a": ("81ca2cd6-8115-45b6-8386-6d88ad2e7981", "Naxos's Great Sacred Masterpieces reissues Müller-Brühl's Naxos Mass (Cologne, 2003)"),
    "e379c9d9-e57c-4afb-ae63-e2c09c4504bb": ("1a3909ac-a117-45f9-9fa9-3d58246027a9", "Classic Breakfast reissues two choruses of Gardiner's 1985 Archiv Mass"),
    "9cd2af4b-b40a-4c94-b1b5-b924daa80399": ("9b2acb89-b3b9-4416-89e1-cd0f57b509ba", "Bach's Adagios reissues the Qui tollis of Corboz's Erato Mass (Temple de Lutry, 1979)"),
    "22d033e9-f848-44d7-9693-85fc0d782c16": ("48ebea2d-949b-4991-aac3-88932ef12768", "Ferrier's Qui sedes with Karajan and the Wiener Symphoniker (1950): the same EMI session tapes"),
    "bf993bde-433d-44be-b0e6-752f5c342e16": ("b72aae1d-91ec-459d-83c6-b473333a1e0f", "Karajan's EMI Mass on one release: choruses in Vienna, Nov 1952, arias in London, 1953 (bach-cantatas.com)"),
    "38374415-608c-499c-bc23-c421e7b9e312": ("34f515e9-aa4b-44b7-8456-d7945002fb46", "Hermann Max recorded the Mass once (Capriccio, Neuss, June 1992); compilation reissue"),
    "d675a2be-a4a5-4cb0-86bf-4ae61f140008": ("34f515e9-aa4b-44b7-8456-d7945002fb46", "Classical Masters (1999) reissues three choruses of Max's 1992 Mass"),
    "3fa82fea-2ebe-4175-8531-f300129446b0": ("2932186e-6c6a-4902-8e91-267ce7588fe7", "a Philips sampler has the Crucifixus of Brüggen's Mass (Vredenburg, 1989)"),
    "e690cb7f-38db-4eb0-9176-293c437435dc": ("ef2ac976-6c21-4d65-a7d0-27598d5aaa38", "Warner's Remastered Edition reissues Klemperer's only studio Mass (EMI, 1967)"),
    "00947273-ed27-4eed-b8d3-d8bc71e22f2f": ("a1eea4bb-157b-4a97-868a-48b2d7c26d44", "Die Grössten Chorwerke (2007) reissues Jacobs's 1992 Mass"),
    "2ea25569-b4cb-4158-8a79-98ca827ee476": ("958c34fa-04bb-45e9-8b63-9f0812a9dd15", "van Veldhoven's Channel Classics Mass (2006): an undated Domine Deus track of the same release"),
    "e2ca916a-43fb-4246-bdbd-ddc2b9afb52a": ("1a1ac7f3-2e6c-498c-a9e8-b929e73e6858", "The Sixteen's '40' (Coro) reissues Christophers's only Mass (1994)"),
}
EXCLUDE_BY_SNAPSHOT["mass-in-b-minor"] = {
    "ed3d4ff1-b8e4-42c5-b06e-0532cecd1157": "David Krehbiel's Orchestral Excerpts for Horn: a study recording of the horn part, not a performance",
    "e39e3ed6-d441-4b5c-8cc5-bbe7d40d6abf": "Hallelujah compilation: the Gloria is Schreier's Philips Mass (Jan 1991; bach-cantatas.com) under a 1992 date; joining it would put the wrong year on the set",
}
OVERRIDE_BY_SNAPSHOT["mass-in-b-minor"] = {
    "1256bb3d-ada2-4939-98bb-a6e4f7c9343b": ({"performers": [
        {"name": "Academy of St Martin in the Fields", "role": "orchestra"}, {"name": "Academy of St Martin in the Fields Chorus", "role": "choir"},
        {"name": "Sir Neville Marriner", "role": "conductor"}, {"name": "Margaret Marshall", "role": "soprano"},
        {"name": "Janet Baker", "role": "mezzo-soprano"}, {"name": "Robert Tear", "role": "tenor"}, {"name": "Samuel Ramey", "role": "bass"}]},
        "Marriner's Philips Mass (London, Nov 1977; bach-cantatas.com): Marshall, Baker, Tear and Ramey"),
    "09bc169f-09b8-4e29-a626-f812421b98f2": ({"performers": [
        {"name": "Bach Collegium Japan", "role": "orchestra"}, {"name": "Bach Collegium Japan Chorus", "role": "choir"},
        {"name": "Masaaki Suzuki", "role": "conductor"}, {"name": "Carolyn Sampson", "role": "soprano"}, {"name": "Rachel Nicholls", "role": "soprano"},
        {"name": "Robin Blaze", "role": "countertenor"}, {"name": "Gerd Türk", "role": "tenor"}, {"name": "Peter Kooy", "role": "bass"}]},
        "Suzuki is credited as Masaaki Suzuki and as 鈴木雅明; the soloists' voices are from BIS 1701/02"),
    "c17cb7fd-95f3-4666-90f2-ec368d370705": ({"performers": [
        {"name": "Chicago Symphony Orchestra", "role": "orchestra"}, {"name": "Chicago Symphony Chorus", "role": "choir"},
        {"name": "Sir Georg Solti", "role": "conductor"}, {"name": "Felicity Lott", "role": "soprano"},
        {"name": "Anne Sofie von Otter", "role": "mezzo-soprano"}, {"name": "Hans Peter Blochwitz", "role": "tenor"},
        {"name": "William Shimell", "role": "baritone"}, {"name": "Gwynne Howell", "role": "bass"}]},
        "Solti's Decca Mass (Orchestra Hall, Jan 1990; bach-cantatas.com)"),
    "b72aae1d-91ec-459d-83c6-b473333a1e0f": ({"performers": [
        {"name": "Philharmonia Orchestra", "role": "orchestra"}, {"name": "Wiener Symphoniker", "role": "orchestra"},
        {"name": "Wiener Singverein", "role": "choir"}, {"name": "Herbert von Karajan", "role": "conductor"},
        {"name": "Elisabeth Schwarzkopf", "role": "soprano"}, {"name": "Marga Höffgen", "role": "contralto"},
        {"name": "Nicolai Gedda", "role": "tenor"}, {"name": "Heinz Rehfuss", "role": "bass"}]},
        "Karajan's EMI Mass: choruses in Vienna, Nov 1952, arias with the Philharmonia in 1953; Karajan is credited as an orchestra"),
    "ef2ac976-6c21-4d65-a7d0-27598d5aaa38": ({"performers": [
        {"name": "New Philharmonia Orchestra", "role": "orchestra"}, {"name": "BBC Chorus", "role": "choir"},
        {"name": "Otto Klemperer", "role": "conductor"}, {"name": "Agnes Giebel", "role": "soprano"}, {"name": "Janet Baker", "role": "alto"},
        {"name": "Nicolai Gedda", "role": "tenor"}, {"name": "Hermann Prey", "role": "baritone"}, {"name": "Franz Crass", "role": "bass"}]},
        "Klemperer's 1967 EMI Mass; the Philharmonia credits come from reissue boxes"),
    "34f515e9-aa4b-44b7-8456-d7945002fb46": ({"performers": [
        {"name": "Rheinische Kantorei", "role": "choir"}, {"name": "Das Kleine Konzert", "role": "orchestra"}, {"name": "Hermann Max", "role": "conductor"},
        {"name": "Veronika Winter", "role": "soprano"}, {"name": "Johanna Koslowsky", "role": "soprano"}, {"name": "Kai Wessel", "role": "countertenor"},
        {"name": "Markus Brutscher", "role": "tenor"}, {"name": "Hans-Georg Wimmer", "role": "bass"}, {"name": "Stephan Schreckenberger", "role": "bass"}],
        "years": [1992], "place": "Zeughaus, Neuss", "performance_practice": "historical"},
        "Hermann Max's Capriccio Mass (Zeughaus Neuss, June 1992; bach-cantatas.com); 'The Voice' credits only the soloists"),
    "0f0b4ac2-50d1-4d56-ab58-78c0aca399ae": ({"years": [1992]}, "Hickox's Chandos Mass was recorded in June 1992 at St Jude's (bach-cantatas.com)"),
    "0440a3cd-737c-4be3-9844-918612c920d5": ({"years": [1999]}, "Rilling's Hänssler Edition Bachakademie Mass was recorded in March 1999 in Sindelfingen (bach-cantatas.com), not in 1993"),
    "3e111b28-6584-4c4b-9c3a-eaaaa0f76ed5": ({"years": [1991]}, "Schreier's Philips Mass: Lukaskirche, Dresden, January 1991 (bach-cantatas.com)"),
    "d9495a4a-fbbe-475d-a39e-41edf9723301": ({"years": [1981, 1982], "place": "Paul-Gerhardt-Kirche, Leipzig"}, "Schreier's first Mass (Eterna): Nov 1981 and Feb 1982 (bach-cantatas.com)"),
    "8f217b43-0521-4eb2-9e58-6719b19bbe1a": ({"years": [1972]}, "Corboz's first Erato Mass: Casino de Vevey, January 1972 (bach-cantatas.com)"),
    "f31e6e75-f933-4b87-b9c3-aeb599248398": ({"performers": [{"name": "The Bach Ensemble", "role": "ensemble"}, {"name": "Joshua Rifkin", "role": "conductor"}],
        "performance_practice": "historical", "years": [1981, 1982], "place": "Rutgers Presbyterian Church, New York"},
        "The Bach Ensemble is Rifkin's: his Nonesuch Mass, one voice per part (1981-82); Keith Holzman is the producer"),
    "4f974c51-6f67-444c-a7d5-75bd3ea7db94": ({"performance_practice": "historical"}, "Bernius's Carus Mass (2004) is with the Barockorchester Stuttgart, a period group"),
    "88012913-567f-427d-8881-2005af9f599b": ({"performers": [{"name": "Columbia Broadcasting Concert Orchestra", "role": "orchestra"},
        {"name": "Carol Brice", "role": "contralto"}, {"name": "Daniel Saidenberg", "role": "conductor"}]}, "Carol Brice, contralto, with Saidenberg conducting"),
    "ead95a19-c1be-4e34-af84-3d3698da650e": ({"performers": [{"name": "De Nederlandse Bachvereniging", "role": "ensemble"}, {"name": "Jos van Veldhoven", "role": "conductor"}]}, "van Veldhoven directs the Netherlands Bach Society"),
    "fc5a5439-72f5-4126-917f-de7a2f8461cc": ({"performers": [{"name": "Thomanerchor Leipzig", "role": "choir"}, {"name": "Georg Christoph Biller", "role": "conductor"}]}, "Biller, Thomaskantor, conducts the Thomanerchor"),
    "9daae65d-2dd9-4640-8396-29ce448b79a3": ({"performers": [
        {"name": "Saito Kinen Orchestra", "role": "orchestra"}, {"name": "Tokyo Opera Singers", "role": "choir"}, {"name": "Seiji Ozawa", "role": "conductor"},
        {"name": "Barbara Bonney", "role": "soprano"}, {"name": "Angelika Kirchschlager", "role": "mezzo-soprano"},
        {"name": "John Mark Ainsley", "role": "tenor"}, {"name": "Alastair Miles", "role": "bass"}]},
        "Ozawa is credited as Seiji Ozawa and as 小澤征爾 (Philips, Matsumoto, 2000)"),
}

OVERRIDE_BY_SNAPSHOT["clavier-ubung-iii"] = {
    "5a78d70d-00e1-4240-a4ff-5c030fd784f4": ({"movements": ["552:1"], "instrument": "organ", "arrangement": False},
        "Gould recorded only the Fugue of BWV 552, on the organ (Toronto, 1962); the box row joined in adds a Prelude link and a piano credit"),
    "f9c0b849-4142-4cde-8fd0-b2e5049b8d4b": ({"instrument": "piano"},
        "Maria Grinberg was a concert pianist (Solo: European Music XVII-XVIII); the row has no instrument credit"),
    "732bbf90-0729-4c6e-9ade-bb3017bf132b": ({"instrument": "piano", "arrangement": True},
        "Nikolai Petrov, pianist, on Legendary Soviet Recordings (Yedang): BWV 552 in a piano transcription (almost certainly Busoni's); the row has no instrument credit"),
    "1f317f40-5ce1-4511-9bd2-fe483dfe1d9b": ({"performers": [{"name": "Olivier Fortin", "role": "harpsichord"}, {"name": "Emmanuel Frankenberg", "role": "harpsichord"}],
                                               "instrument": "harpsichord", "arrangement": True},
        "Concertos for Two Harpsichords (Alpha 572): BWV 552 arranged for two harpsichords by Fortin and Frankenberg, played by the two alone (MusicWeb review); Ensemble Masques plays the concertos"),
    "11925d5e-2ea9-492a-8744-615ac55f7f2c": ({"performers": [{"name": "Benjamin Alard", "role": "organ"}, {"name": "Ronan Kernoa", "role": "cello"}],
                                               "arrangement": True, "performance_practice": "historical"},
        "Erbarme dich (Alpha 252, A Nocte Temporis): BWV 680 is an instrumental track credited to Alard (organ) and Kernoa (cello); the tenor and the flutist belong to the arias"),
    "fa4ac856-6c78-40b9-9ed3-b292ba5bcec6": ({"instrument": "fortepiano"},
        "Bach's Piano: Silbermann 1749 (Etcetera KTC 1723) is played on a Silbermann-type fortepiano (Presto)"),
    "edcd6846-804c-48f5-b7b8-c7499d58652b": ({"performers": [{"name": "“The President’s Own” United States Marine Band", "role": "ensemble"}, {"name": "Timothy W. Foley", "role": "conductor"}]},
        "the band plays; the conductor role belongs to Timothy W. Foley (the row's role credit)"),
    "7917c7e6-7d11-4ec3-847c-523e66271c1b": ({"arrangement": False},
        "Růžičková plays the manualiter chorales and the Duets of Clavier-Übung III on harpsichord, Bach's text unchanged; manualiter pieces on a Clavier are not arrangements (as BWV 1121 in run 17)"),
    "df63821e-fa98-45d4-9d7c-b7e4b551333f": ({"arrangement": False},
        "Koroliov plays the manualiter chorales on piano, Bach's text unchanged; the album itself separates these 'original works' from its transcriptions (as BWV 1121 in run 17)"),
    "bdfdef2e-4f12-46d6-ac84-72c61a08290f": ({"performance_practice": "historical"},
        "the Quartetto Italiano di Viole da Gamba plays viols"),
    "8af83f0b-e890-4d96-bd62-2bfa14921c4e": ({"performance_practice": "historical"},
        "Corriveau plays the pardessus de viole, with Milnes on harpsichord"),
    "7d976c5b-1389-4dd5-89f1-68aabc7621bc": ({"performers": [{"name": "Gerhard Gnann", "role": "organ"}], "place": "Église Saint-Jean-Baptiste de Saessolsheim"},
        "Rilling's A Book of Chorale-Settings: the organ preludes are Gnann's, at Saessolsheim; the Bach-Collegium, Rilling and Sindelfingen belong to the sung chorales (as in runs 19 and 20)"),
    "f2d33296-49d2-47ba-b2e7-b92e25710a70": ({"performers": [{"name": "Ton Koopman", "role": "organ"}]},
        "Koopman's organ solos on Geistliche Lieder (Michaëlskerk, 2023); Klaus Mertens sings only the songs (as in run 17)"),
    "8d865d3a-5e02-4281-b922-446e2a5b004d": ({"performers": [{"name": "Daniel Leininger", "role": "organ"}]},
        "Musica Michaelis: Cantate festives: the chorale prelude is the organist Leininger's (the role credit); Dominik Wörner sings the cantatas"),
    "53176049-cf98-46a0-af88-57dcf573ebc2": ({"performers": [{"name": "Michel Bourcier", "role": "organ"}]},
        "Angelus & Pastores, a Christmas recital: the chorale prelude is the organist Bourcier's (the role credit); the choir and Gilles Gérard belong to the carols"),
    "76f897ed-84a6-4ad9-8228-5dec35d31ec2": ({"instrument": "piano", "arrangement": True},
        "Jacques Loussier's Play Bach No. 4: a jazz piano trio arrangement (as his other files), not the organ"),
}

# Run 23: the Passions.
EXCLUDE_BY_SNAPSHOT["passions"] = {
    "3639860c-6d11-44fb-8330-9b9d540aa45e": "Douglas E. Bush's Orgelbüchlein (Cathedral of the Madeleine): the organ preludes on 'Christus, der uns selig macht' (BWV 620) and 'Vater unser' (BWV 636) linked to the St John Passion chorales on the same hymns",
    "210425d3-bb1e-46f6-9c3a-73a53c4861d1": "Thierry Mechler alone on the organ (The Art of the Disc): the organ prelude 'O Mensch, bewein dein Sünde groß' BWV 622 linked to the St Matthew Passion chorale on the same hymn",
    "c10fa454-1c7f-451f-92a9-2e21ee94b263": "Virgil Fox alone on the organ (The Bach Gamut, Volume I) linked to the whole St Matthew Passion: an organ piece, not a performance of BWV 244",
    "47c67214-4247-4ddd-970b-db33b9256d2a": "the Richter half of Bach 2000: St Matthew Passion: Six Excerpts Illustrating Performance Practice, a study disc (see the Koopman row)",
    "ae3603c8-784d-4580-abc9-f5292f1fb8dd": "The Moscow Symphony Orchestra alone, without choir or singers, linked to the whole St Matthew Passion on The Essential Bach: a doubtful link, not an identifiable performance (checker, run 23)",
    "33f4e31d-0a79-4fe4-a452-3f01ec55fcea": "The Story of Bach in Words and Music: a narrated documentary linked to the whole St John Passion, not a performance of it (checker, run 23)",
    "359c92d3-c82a-46b0-9b75-2262023468d6": "Bach 2000: St Matthew Passion: Six Excerpts Illustrating Performance Practice sets excerpts of Koopman's and Richter's recordings side by side for study; not a performance of its own",
}
JOIN_BY_SNAPSHOT["passions"] = {
    "134b6c27-ff09-40ad-95b5-1298edc876be": ("3a382dae-e5ab-4968-92e5-1f7dc260a475", "Fasolis 1998, opening chorus: the same performers, years and place; complementary or reissued movements (checker, run 23)"),
    "9bdcb6fe-e1c5-4fb2-a28e-4ee10154b627": ("304e0f30-dd05-443d-982c-8463f5ff1295", "Parrott 1990: the same performers, years and place; complementary or reissued movements (checker, run 23)"),
    "c4ad6917-55f6-41c1-8002-2d40ea3a6d96": ("878d969c-7d61-4126-82df-f05be681e88c", "Jochum St Matthew 1965: the same performers, years and place; complementary or reissued movements (checker, run 23)"),
    "b1c7231c-4817-4429-bf3d-1b4536f94acd": ("74381e14-352d-4ff5-8d48-0f4759aa8f15", "Jochum St John 1967: the same performers, years and place; complementary or reissued movements (checker, run 23)"),
    "74040d0d-2422-4348-a6d7-6bfdbada5077": ("4562a1e2-5acd-474d-a44a-03c7029072b8", "Sándor 1976: the same performers, years and place; complementary or reissued movements (checker, run 23)"),
    "1f527e05-bb5d-46c0-a8bd-737c22591256": ("0066fd2a-c4a3-436d-ac1e-5cce3ca2774a", "Lehel 1971: the same performers, years and place; complementary or reissued movements (checker, run 23)"),
    "42770ae2-ef86-47ed-a28e-46e37a3cee75": ("0066fd2a-c4a3-436d-ac1e-5cce3ca2774a", "Lehel 1971: the same performers, years and place; complementary or reissued movements (checker, run 23)"),
    "a17c684e-25b1-4ac7-bbb5-dd0d856c4d64": ("4e5a9d35-d930-4e06-8894-ebe11a2927ae", "Christophers 1989: the same performers, years and place; complementary or reissued movements (checker, run 23)"),
    "85a47189-89ee-44cf-b277-fb9502841124": ("782198bf-8381-4c2a-9c39-0007c60fb2e5", "Oberfrank 1993 (the film L'armée du crime reuses it): the same performers, years and place; complementary or reissued movements (checker, run 23)"),
    "f71d54ad-8698-430c-9a2f-5e4cb4f2ccba": ("782198bf-8381-4c2a-9c39-0007c60fb2e5", "Oberfrank 1993 (the film L'armée du crime reuses it): the same performers, years and place; complementary or reissued movements (checker, run 23)"),
    "b841d937-37e6-49d7-becb-40a56a84c6ec": ("782198bf-8381-4c2a-9c39-0007c60fb2e5", "Oberfrank 1993 (the film L'armée du crime reuses it): the same performers, years and place; complementary or reissued movements (checker, run 23)"),
    "c83daed4-3920-46cb-8bbc-92f9203b0fe7": ("782198bf-8381-4c2a-9c39-0007c60fb2e5", "Oberfrank 1993 (the film L'armée du crime reuses it): the same performers, years and place; complementary or reissued movements (checker, run 23)"),
    "34d57b83-2787-4a6b-8c2a-1c5c54bb681c": ("fac6a29c-5245-4eb0-907b-efa581019fb1", "Leonhardt 1989: the same performers, years and place; complementary or reissued movements (checker, run 23)"),
    "a65937c7-d8c4-47f1-8992-2df2e8cbd38f": ("fac6a29c-5245-4eb0-907b-efa581019fb1", "Leonhardt 1989: the same performers, years and place; complementary or reissued movements (checker, run 23)"),
    "83150f2e-c807-4acd-a504-2d36d771f5d2": ("97f68d26-688f-4e0a-aa27-1458bcad2142", "Müller-Brühl: the same performers, years and place; complementary or reissued movements (checker, run 23)"),
    "93152c56-9680-4e2e-9eb0-a2fb1bc0be1e": ("97f68d26-688f-4e0a-aa27-1458bcad2142", "Müller-Brühl: the same performers, years and place; complementary or reissued movements (checker, run 23)"),
    "9457bba2-e190-4141-9e44-d3187de8fa63": ("c2902b5b-031a-497c-a544-d80fae7b1157", "Rilling St Matthew 1994: the same performers, years and place; complementary or reissued movements (checker, run 23)"),
    "16ffd0eb-6317-4f2a-b33d-c2ff122d6d85": ("7d914828-e6b1-49a6-8111-4f88f357dd5c", "Rilling St John 1996: the same performers, years and place; complementary or reissued movements (checker, run 23)"),
    "5ba48289-adf5-4a65-b39e-4d10b3e24710": ("7d914828-e6b1-49a6-8111-4f88f357dd5c", "Rilling St John 1996: the same performers, years and place; complementary or reissued movements (checker, run 23)"),
    "547b6b58-c0a2-4cba-83d8-f23a539632f1": ("cc970d73-1e24-4d5e-b068-f177972e5ac3", "Karajan 1971-72: the same performers, years and place; complementary or reissued movements (checker, run 23)"),
    "f6d71317-b6f2-4b4c-868b-408867540a16": ("cc970d73-1e24-4d5e-b068-f177972e5ac3", "Karajan 1971-72: the same performers, years and place; complementary or reissued movements (checker, run 23)"),
    "058c04f9-5db0-4140-bc11-20abb5ac9668": ("cc970d73-1e24-4d5e-b068-f177972e5ac3", "Karajan 1971-72: the same performers, years and place; complementary or reissued movements (checker, run 23)"),
    "a2dbbde2-179f-45d5-8253-10416938fdbe": ("cc970d73-1e24-4d5e-b068-f177972e5ac3", "Karajan 1971-72: the same performers, years and place; complementary or reissued movements (checker, run 23)"),
    "148ea28c-f322-4bf5-b910-de7442dfc202": ("cc970d73-1e24-4d5e-b068-f177972e5ac3", "Karajan 1971-72: the same performers, years and place; complementary or reissued movements (checker, run 23)"),
    "497ba6d6-9ff4-43b2-af39-5b9f9e0104a2": ("732f95f4-8298-4c78-b34e-37e9f0fb69bb", "Sorrell 2016: the same performers, years and place; complementary or reissued movements (checker, run 23)"),
    "13d96c1f-c988-4f62-abb4-b97cf89278f1": ("25e56f9c-48a1-4eea-a274-2349adc35f9e", "Marinov: the same performers, years and place; complementary or reissued movements (checker, run 23)"),
    "57e4ac35-b6b4-46a4-b87f-2b8749b70251": ("4e7ed04f-33a2-4e95-8704-b5d029d52511", "Scherchen 1953: the same performers, years and place; complementary or reissued movements (checker, run 23)"),
    "458b1a70-7c46-442d-a076-6abaac743c00": ("b471580c-7a54-454a-b65d-4f986a4321bc", "Gardiner 1986, the choruses: the same performers, years and place; complementary or reissued movements (checker, run 23)"),
    "80b97de9-02e1-4b55-9241-b04f513d8619": ("2f3ef048-0978-483e-b92d-97a5424ad95f", "Vermunt: the same performers, years and place; complementary or reissued movements (checker, run 23)"),
    "4b720598-fc1d-4d7c-a244-ce3d78562978": ("cbf53807-74b5-44d6-bde2-f8b24e305bed", "Daus: the same performers, years and place; complementary or reissued movements (checker, run 23)"),
    "1880d33c-5edf-4902-9b41-061e3a568bd4": ("f1b7309d-eaa1-40d0-94af-88ca6f4ccfc6", "Forster 1961: the same performers, years and place; complementary or reissued movements (checker, run 23)"),
    "752ab3c0-100f-4157-ada9-11b21c43815d": ("f1b7309d-eaa1-40d0-94af-88ca6f4ccfc6", "Forster 1961: the same performers, years and place; complementary or reissued movements (checker, run 23)"),
    "480533e7-4e4a-4c03-95b0-72abb3ec3fa8": ("1b1bae98-b561-49e2-9fba-57cd48a705b7", "Richter 1958: the same performers, years and place; complementary or reissued movements (checker, run 23)"),
    "727312b4-96b0-4481-bcba-39514e4c1982": ("1b1bae98-b561-49e2-9fba-57cd48a705b7", "Richter 1958: the same performers, years and place; complementary or reissued movements (checker, run 23)"),
    "8be3addc-67af-4668-84fe-b29c23b559c5": ("1b1bae98-b561-49e2-9fba-57cd48a705b7", "Richter 1958: the same performers, years and place; complementary or reissued movements (checker, run 23)"),
    "e8ffc24f-46e8-460b-9ed9-0f037580e250": ("1b1bae98-b561-49e2-9fba-57cd48a705b7", "Richter 1958: the same performers, years and place; complementary or reissued movements (checker, run 23)"),
    "b0184803-c100-4b08-aaa6-dcbee21fc3cb": ("7c51574a-5ed4-4425-85cd-a3013cd29cc9", "Richter 1979: the same performers, years and place; complementary or reissued movements (checker, run 23)"),
    "cd47f64b-2a5e-42c3-bbcd-e354d10c6b3d": ("7c51574a-5ed4-4425-85cd-a3013cd29cc9", "Richter 1979: the same performers, years and place; complementary or reissued movements (checker, run 23)"),
    "55cd3815-4fe8-4282-96ed-9dcf5bb98e82": ("43b35906-4e33-4840-b14d-84fcc68f7e83", "Harnoncourt 2000: the same performers, years and place; complementary or reissued movements (checker, run 23)"),
    "257e7dd2-0c75-4cf1-9779-af9de998603d": ("43b35906-4e33-4840-b14d-84fcc68f7e83", "Harnoncourt 2000: the same performers, years and place; complementary or reissued movements (checker, run 23)"),
    "75818960-ca5a-44a2-92ae-ace3e7983329": ("f16d4cc3-19aa-4ea0-8fa1-ef31327da1a6", "Harnoncourt 1970: the same performers, years and place; complementary or reissued movements (checker, run 23)"),
    "245681bb-2364-4e35-8464-efaaa5b7e8be": ("801e3c92-04ab-4232-bfd3-00c5b8f06ee4", "Herreweghe St Matthew 1998: the same performers, years and place; complementary or reissued movements (checker, run 23)"),
    "8bbebc84-7538-43e5-a7f0-a44624ad27eb": ("43ede75b-d1be-44c8-a0a3-672bd38a90ef", "Herreweghe St John 1987: the same performers, years and place; complementary or reissued movements (checker, run 23)"),
    "c76d0b89-f6ac-4582-842e-c89301664ec0": ("0c417f49-f268-4e50-be04-6348effcd06b", "Pierlot 2010: the same performers, years and place; complementary or reissued movements (checker, run 23)"),
    "229245bc-290c-46d4-b2ed-a8309bd224a3": ("d7bed2f5-7143-474a-b86a-e8eeecf72dd8", "Leusink 1992: the same performers, years and place; complementary or reissued movements (checker, run 23)"),
    "50fd2bee-6f86-4548-92d7-b950c10f0c5e": ("d7bed2f5-7143-474a-b86a-e8eeecf72dd8", "Leusink 1992: the same performers, years and place; complementary or reissued movements (checker, run 23)"),
    "6249aa7b-1c31-47cd-a25a-eea9df096238": ("d7bed2f5-7143-474a-b86a-e8eeecf72dd8", "Leusink 1992: the same performers, years and place; complementary or reissued movements (checker, run 23)"),
    "796a5719-6bde-4f8e-9e11-a7adc606686c": ("d7bed2f5-7143-474a-b86a-e8eeecf72dd8", "Leusink 1992: the same performers, years and place; complementary or reissued movements (checker, run 23)"),
    "e2732504-990a-4252-8708-d42dca93a1b6": ("d7bed2f5-7143-474a-b86a-e8eeecf72dd8", "Leusink 1992: the same performers, years and place; complementary or reissued movements (checker, run 23)"),
    "631ce84b-a75c-4329-9a59-461b779116bc": ("5d12b8aa-0b0d-4677-aca1-a6a96fec3700", "Leusink 2013: the same performers, years and place; complementary or reissued movements (checker, run 23)"),
    "55b7a27a-d5bd-47f0-a41c-e31e185467fc": ("8cbed360-8549-4014-aecc-5ed7478bbfb2", "Pichon: the same performers, years and place; complementary or reissued movements (checker, run 23)"),
    "10f9c87a-e54f-4756-bcc6-479cf24a203b": ("5fd64e4e-0856-40d5-9de5-f60f57a51ed1", "Jacobs: the same performers, years and place; complementary or reissued movements (checker, run 23)"),
    "3419e179-bfdc-4a0b-a02b-56b29e0b1167": ("77af9a0b-8861-4d34-a1f2-6493826e18e2", "Shaw and Anderson: the same performers, years and place; complementary or reissued movements (checker, run 23)"),
    "c3f17c93-a132-48a8-a361-9be495b33a70": ("42c3378d-9a0e-4dc8-ae9a-51a48af9d41e", "Solti: the same performers, years and place; complementary or reissued movements (checker, run 23)"),
    "b0346169-d4f6-416f-8a8e-1496bd76a160": ("42c3378d-9a0e-4dc8-ae9a-51a48af9d41e", "Solti: the same performers, years and place; complementary or reissued movements (checker, run 23)"),
    "4c7e9ceb-3dbf-4a65-9f36-457b3dba7225": ("86b7c524-fd2f-4289-a6ef-d102cca71ef0", "Cleobury St Matthew 2019 (King's College Chapel): the same performers, years and place; complementary or reissued movements (checker, run 23)"),
    "97657167-8254-46d0-8925-abe61b21f024": ("8bd2d5d5-6a5a-44e2-a895-bf69549e5de4", "Koopman St John 1993: the same performers, years and place; complementary or reissued movements (checker, run 23)"),
    "10ec6946-79b3-419f-bacf-690aa6dc6b6f": ("8d7dd3a1-f83e-49ad-b48a-996dc4794d8b", "Koopman St Matthew 1992: the same performers, years and place; complementary or reissued movements (checker, run 23)"),
    "9111ddcc-8af8-4a34-a8bf-b4568dcb79e1": ("2e470cd4-46e7-48c5-a933-587b42ebc8cc", "Furtwängler 1954: the same performers, years and place; complementary or reissued movements (checker, run 23)"),
    "7ae6d400-efb8-43b3-800a-fc2109c28311": ("2e470cd4-46e7-48c5-a933-587b42ebc8cc", "Furtwängler 1954: the same performers, years and place; complementary or reissued movements (checker, run 23)"),
    "1dffc3bf-25b7-4646-a45d-6e0b0b0c0e3a": ("62e34f0c-147a-44dd-a348-149e30e43d25", "Mengelberg: the same performers, years and place; complementary or reissued movements (checker, run 23)"),
    "26b49203-f385-46d4-9c7b-65132f114a4d": ("76a50b7f-d984-4050-bc4b-fafee1d7eae2", "Helbich St Luke 1996: the same performers, years and place; complementary or reissued movements (checker, run 23)"),
    "7af69be7-368e-4ba1-ab90-48c67319632d": ("76a50b7f-d984-4050-bc4b-fafee1d7eae2", "Helbich St Luke 1996: the same performers, years and place; complementary or reissued movements (checker, run 23)"),
    "a6a97998-fe49-48cb-9503-a4e4c716e4c3": ("76a50b7f-d984-4050-bc4b-fafee1d7eae2", "Helbich St Luke 1996: the same performers, years and place; complementary or reissued movements (checker, run 23)"),
    "d2a3e28a-ecff-4ca8-9265-68a3f8973723": ("9f5ae0ec-0b0e-4548-a5ee-772a162f7761", "Münchinger: the same performers, years and place; complementary or reissued movements (checker, run 23)"),
    "85a1c3e8-150f-4feb-8b3e-2146afa6507d": ("9f5ae0ec-0b0e-4548-a5ee-772a162f7761", "Münchinger: the same performers, years and place; complementary or reissued movements (checker, run 23)"),
    "29fea8a5-d9b6-40bf-a244-b6723f938939": ("79825da7-6082-4b54-a468-98639d1e7e6d", "Corboz: the same performers, years and place; complementary or reissued movements (checker, run 23)"),
    "6dde2146-bd58-4a1f-b54b-2ac146287e5c": ("79825da7-6082-4b54-a468-98639d1e7e6d", "Corboz: the same performers, years and place; complementary or reissued movements (checker, run 23)"),
    "f6f2c6f1-e83a-466d-9d2c-e7bf955e5a8a": ("79825da7-6082-4b54-a468-98639d1e7e6d", "Corboz: the same performers, years and place; complementary or reissued movements (checker, run 23)"),
    "f92501a4-0aef-4749-98af-9a0aff2c909e": ("5323ff3b-d8af-4d77-8eaf-e61dc5857636", "Wöldike: the same performers, years and place; complementary or reissued movements (checker, run 23)"),
    "234eecd2-3c6d-421d-812a-86225242718a": ("74660267-1bc2-40fe-b4f3-75d3b02b35fc", "Schreier 1982: the same performers, years and place; complementary or reissued movements (checker, run 23)"),
    "262d7ff3-ea73-4bca-919b-0ba8aa90af0d": ("74660267-1bc2-40fe-b4f3-75d3b02b35fc", "Schreier 1982: the same performers, years and place; complementary or reissued movements (checker, run 23)"),
    "43baf9e4-9153-41ab-85aa-35aa323bf9ae": ("74660267-1bc2-40fe-b4f3-75d3b02b35fc", "Schreier 1982: the same performers, years and place; complementary or reissued movements (checker, run 23)"),
    "599f2853-a042-421c-b880-d27f1c271735": ("74660267-1bc2-40fe-b4f3-75d3b02b35fc", "Schreier 1982: the same performers, years and place; complementary or reissued movements (checker, run 23)"),
    "aa299f9f-801f-4cc0-8aa2-011af851b3d6": ("74660267-1bc2-40fe-b4f3-75d3b02b35fc", "Schreier 1982: the same performers, years and place; complementary or reissued movements (checker, run 23)"),
    "f56d67c0-f801-4cef-a13c-4f1a12c4e13f": ("74660267-1bc2-40fe-b4f3-75d3b02b35fc", "Schreier 1982: the same performers, years and place; complementary or reissued movements (checker, run 23)"),
    "f6234042-e50d-4e02-a554-2848dd74da49": ("74660267-1bc2-40fe-b4f3-75d3b02b35fc", "Schreier 1982: the same performers, years and place; complementary or reissued movements (checker, run 23)"),
    "9bc98f66-a673-462c-b68e-340d36b0e48e": ("ec46fe4a-3468-4b2b-a758-9f32d5b524b5", "Dowley: the same performers, years and place; complementary or reissued movements (checker, run 23)"),
    "6da13a28-6882-4568-97f1-56be1a38f150": ("9a1d9868-e890-4a9a-ad43-f9ec0c5f37c9", "Ozawa: the same performers, years and place; complementary or reissued movements (checker, run 23)"),
    "8fb39d6c-9878-4f69-a006-5565011095bd": ("9a1d9868-e890-4a9a-ad43-f9ec0c5f37c9", "Ozawa: the same performers, years and place; complementary or reissued movements (checker, run 23)"),
    "af299b4d-893c-45a0-b10d-9c03d047f66f": ("9a1d9868-e890-4a9a-ad43-f9ec0c5f37c9", "Ozawa: the same performers, years and place; complementary or reissued movements (checker, run 23)"),
    "c55f1d1a-80d7-497e-aaaa-7bfca0ac13b1": ("9a1d9868-e890-4a9a-ad43-f9ec0c5f37c9", "Ozawa: the same performers, years and place; complementary or reissued movements (checker, run 23)"),
    "34fa118a-6c0d-44fc-8fb8-f629fa259ee3": ("762f08be-b044-41e3-9356-671bad16d814", "Mauersberger 1970 (the chorus master is credited as a second conductor): the same performers, years and place; complementary or reissued movements (checker, run 23)"),
    "12877f52-989b-4e40-8cab-e212642486ac": ("bc7e4b2f-751b-420a-ad0f-87581a15c083", "Spering: the same performers, years and place; complementary or reissued movements (checker, run 23)"),
    "50e0e3d1-dd63-4308-85ed-ac3e1a914ef0": ("cf05d939-62e7-4cda-8883-4f94838f2496", "Cleobury St Matthew 1994: the Complete Edition reissue (it held both of his Passions in one file): the same performers, years and place; complementary or reissued movements (checker, run 23)"),
    "90e2128b-06d5-42bb-9c56-cbba751161a3": ("8ce28c7d-172f-443f-92aa-164bf30537c6", "Cleobury St John 1996: the Complete Edition reissue: the same performers, years and place; complementary or reissued movements (checker, run 23)"),
    "07be2ff8-b0aa-4975-a0f8-42cb52e4f7d6": ("9f2601d4-f01d-4c7d-83cd-21a47df2cacb", "Gönnenwein 1968: compilation reissues (they held both of his Passions in one file): the same performers, years and place; complementary or reissued movements (checker, run 23)"),
    "0be73f93-eb3e-46c0-bdee-4af37fdaccdb": ("9f2601d4-f01d-4c7d-83cd-21a47df2cacb", "Gönnenwein 1968: compilation reissues (they held both of his Passions in one file): the same performers, years and place; complementary or reissued movements (checker, run 23)"),
    "5051bcc0-2ba0-434a-ba46-660a4446d142": ("4a05504b-602b-4cde-b0d4-a1610f8f828d", "Gönnenwein 1969: a compilation reissue: the same performers, years and place; complementary or reissued movements (checker, run 23)"),
}
OVERRIDE_BY_SNAPSHOT["passions"] = {
    "9a1d9868-e890-4a9a-ad43-f9ec0c5f37c9": ({"performers": [
        {"name": "Saito Kinen Orchestra", "role": "orchestra"}, {"name": "Tokyo Opera Singers", "role": "choir"},
        {"name": "SKF Matsumoto Children’s Choir", "role": "choir"}, {"name": "Seiji Ozawa", "role": "conductor"},
        {"name": "Nathalie Stutzmann", "role": "alto"}, {"name": "Christiane Oelze", "role": "soprano"},
        {"name": "John Mark Ainsley", "role": "tenor"}, {"name": "Michael Volle", "role": "bass"},
        {"name": "Thomas Quasthoff", "role": "bass"}, {"name": "Stanford Olsen", "role": "tenor"},
        {"name": "Katsunori Kono", "role": "performer"}, {"name": "Kazuhide Omori", "role": "performer"},
        {"name": "Makoto Narita", "role": "performer"}]},
        "Ozawa's St Matthew Passion (Saito Kinen, 1997): Ozawa and the orchestra are credited twice, in Latin and Japanese script, and Ozawa only as performer"),
    "4fdf639e-ff62-4e6e-8919-22378cbaab0c": ({"performers": [
        {"name": "Wiener Kammerorchester", "role": "orchestra"}, {"name": "Ferdinand Grossmann", "role": "conductor"},
        {"name": "Wiener Kammerchor", "role": "choir"}, {"name": "Mogens Wöldike", "role": "performer"}]},
        "Grossmann's 1954 recording: MusicBrainz credits Mogens Wöldike with the choir; his part is not clear, so he is kept as performer"),
    "be4f2119-5d82-4d93-9c18-243915c6114d": ({"arrangement": True, "performance_practice": "unknown"},
        "Baroque Journey (Academy of Ancient Music, 2018): Lucie Horsch plays the Erbarme dich on the recorder"),
    "86b7c524-fd2f-4289-a6ef-d102cca71ef0": ({"years": [2019]},
        "Cleobury's St Matthew Passion (King's College Chapel, 2019): the 2001 date on one row is a MusicBrainz error"),
    "e600212f-cbc3-4fdd-bc4a-debb21ff4c8f": ({"arrangement": True, "performance_practice": "unknown"},
        "Simply Baroque (Sony, 1999): Yo-Yo Ma plays the Erbarme dich on the cello with Koopman's Amsterdam Baroque Orchestra"),
    "304ed904-812a-4234-99a0-0e6a8434d567": ({"years": [2003], "place": "Stavelot"},
        "Van Waas's St John Passion with Les Agrémens and the Choeur de Chambre de Namur, recorded live in Stavelot on 11 April 2003 (MusicWeb review of the Ricercar box RIC 344)"),
    "4bfdcaae-e68b-4d2c-9fcf-dc661eb0617c": ({"arrangement": True},
        "Winter Gardens (Orchestre de chambre de Paris, Goetzel): the aria played on the trumpet by Lucienne Renaudin Vary (checker, run 23)"),
    "0859ce32-b649-4cf4-a504-63e5bde8df5a": ({"arrangement": True},
        "Megumi Kanda's Gloria: a St Matthew Passion aria played on the trombone with cello and organ, not sung"),
    "012dc86a-aa2b-404b-9c19-4dbfb0ba4af7": ({"movements": [f"244:{i}" for i in range(103) if i not in (15, 67, 75, 83, 91)]},
        "Neuhold's St Matthew Passion (Corpus Christi): one chorus is linked to the St Luke Passion's 'Er hat andern geholfen' (BWV 246 no. 82); it is the St Matthew chorus, and the set has no BWV 246"),
}

# Run 24: the Oratorios (BWV 248, 249, 11).
EXCLUDE_BY_SNAPSHOT["oratorios"] = {
    "fd68772c-67e9-442f-a4ba-fe7c42022de3": "Douglas E. Bush's Orgelbüchlein (Cathedral of the Madeleine): an organ chorale prelude linked to the Christmas Oratorio chorale 'Ach mein herzliebes Jesulein' on the same hymn",
    "7526823a-efec-43a0-b2fb-a5b185db5d21": "Budapest Strings alone, without choir or singers, linked to the whole Easter Oratorio on Famous Baroque Concerti: a doubtful link, not an identifiable performance (as the Moscow Symphony Orchestra's St Matthew, run 23; settled at Gonçalo's request)",
    "e2914e92-20ed-4af1-9671-bb618c30a085": "Sacred Arias (Wiener Symphoniker): one row mixes Heynis with Gillesberger (1961) and Hermann with Grossmann (1952), two performances that a join cannot separate (settled at Gonçalo's request)",
}
JOIN_BY_SNAPSHOT["oratorios"] = {
}
OVERRIDE_BY_SNAPSHOT["oratorios"] = {
    "6d701c01-de2f-4dce-b6e1-e47039134a3b": ({"arrangement": True, "performance_practice": "unknown"},
        "Royal Fireworks (Balsom Ensemble): Alison Balsom plays Christmas Oratorio chorales and arias on the natural trumpet"),
    "c7cf37e4-e076-49be-a6e1-395363ccd56c": ({"arrangement": True},
        "The Organ Plays Music for a Merry Christmas: William Davies plays the chorale 'Brich an, o schönes Morgenlicht' on the organ"),
    "0332cc63-2b9b-426a-a757-7a0593f6a020": ({"arrangement": True},
        "Profile (1983): the jazz saxophonist Andrew White plays the Sinfonia"),
    "04d2d01c-5ea8-47ca-a67d-7bc6d2091e49": ({"arrangement": True},
        "Christmas: Berdien Stenberg's pop flute album plays the chorale 'Ich steh an deiner Krippen hier'"),
    "09d04517-e6ce-44fa-becc-01caca889e94": ({"arrangement": True},
        "The Christmas Album: James Last and his orchestra play the chorale 'Ich steh an deiner Krippen hier'"),
    "866c2d8b-6aba-45b5-932d-542fd33a5093": ({"arrangement": True},
        "Stern über Bethlehem: Hans-Jürgen Hufeisen plays Christmas Oratorio arias on the recorder"),
}

_R24 = "the same performers, years and place; complementary or reissued movements (checker, run 24)"
_JOIN24 = {
    "850dfa98-765d-46da-b208-2b703476bdf0": ("61917e7a-29b1-43d3-8682-51390d515bdd", "Otto 1991, the opening chorus on Das große Wunschkonzert der Klassik (the choir is credited as 'VokalEnsemble Köln'; bach-cantatas.com gives Vokalensemble Frankfurt): " + _R24.replace("checker,", "settled at Gonçalo's request,")),
    "7bdf7795-d55d-4dd9-bc22-948cf3b9dc8c": ("61917e7a-29b1-43d3-8682-51390d515bdd", "Otto 1991, the opening chorus by Vokalensemble Frankfurt on Gouden Kerstkoren: " + _R24.replace("checker,", "settled at Gonçalo's request,")),
    "b7753b83-3d56-42ba-ab20-8a46a7a397b0": ("6b67b54c-6a5e-42ca-8fac-4d0f965b1e5d", "Harnoncourt 1972, the choruses: " + _R24),
    "2848f983-eb5f-46ba-a9b3-dc87c1f8bfba": ("6b67b54c-6a5e-42ca-8fac-4d0f965b1e5d", "Harnoncourt 1972, the echo aria sung by a Vienna choirboy: " + _R24),
    "cb688f8e-e389-49f7-9b0d-cd931cafe436": ("26c305d7-6adf-44f9-9643-c5eb3a8bbdf3", "Schmidt-Gaden 1973 (Collegium Aureum, Tölzer Knabenchor), the choruses on the highlights disc: " + _R24),
    "836c9901-584e-477e-b748-151d3c158286": ("8ba65d5c-5617-4a26-bf40-b159bc9fd02f", "Richter 1965 (Herkulessaal), the Choruses and Arias reissue: " + _R24),
    "ba2b5295-49f2-4e82-a5cc-de6723b1e33c": ("8ba65d5c-5617-4a26-bf40-b159bc9fd02f", "Richter 1965 (Herkulessaal), the Choruses and Arias reissue: " + _R24),
    "418b5541-d85a-4e9f-82a3-ac46ee9ef6c7": ("8ba65d5c-5617-4a26-bf40-b159bc9fd02f", "Richter 1965 on An Old World Christmas (1990; his 1955 set was first issued in 2022): " + _R24),
    "30c42bdf-d9cb-4c99-bb0e-2a59252530f1": ("8ba65d5c-5617-4a26-bf40-b159bc9fd02f", "Richter 1965 on Tune Your Brain With Bach (1999; his 1955 set was first issued in 2022), the original recording, not an arrangement: " + _R24),
    "7933280c-0d53-45cc-a050-db1ccbf7c2a0": ("d4bc3b30-7ab8-4dcb-9e33-75025f642d79", "Shaw and Anderson 1946, 'Bereite dich, Zion' (as their St Matthew aria, run 23): " + _R24),
    "a666eaae-3af2-4081-8783-8786ae576039": ("3570056d-9a96-480f-958b-a4e53aa2042d", "Lehmann 1955-56, the choruses: " + _R24),
    "45ac1d91-3a6e-4bb4-a454-30bd5d715a54": ("3570056d-9a96-480f-958b-a4e53aa2042d", "Lehmann 1955-56, a chorale: " + _R24),
    "f2de8cff-1f7f-4b49-afbb-06fbf27c8de3": ("3570056d-9a96-480f-958b-a4e53aa2042d", "Lehmann 1955-56, Krebs's aria (the chorus master Arndt is credited as conductor): " + _R24),
    "a9d7bd9f-3564-4057-a98a-2f489717d52b": ("04202b16-e4ff-45b7-a1d9-38d799efb46d", "Rademann 2016, Parts III-IV credited to 'Gächinger Kantorei Stuttgart' with Rademann's soloists (Rilling is credited from a compilation's opening chorus): " + _R24),
    "fa76cbaf-361b-48d5-a3b5-e50e3e3c0392": ("357d31ce-9469-4f7c-9b48-043a5e805d35", "Rilling 1984 (Hamari and Schöne were his alto and bass), two arias on a school anthology: " + _R24),
    "e65ef940-3db3-417f-a095-8e1d8d68551c": ("4355ece7-c98b-423f-b97a-faaa466a6cbb", "Kurt Thomas 1958 (Fischer-Dieskau's 'Großer Herr'; Chailly is a compilation credit): " + _R24),
    "316b4e07-623a-4606-8a9a-315b569b6f3d": ("e550d57b-5a80-4bb3-b62b-9d34b6ec3a2c", "Biller 1998 (Nikolaikirche), the choruses: " + _R24),
    "19db5758-96af-4acf-a160-2b54dd1fa058": ("445cfe98-7a2e-4404-9bb0-919c7ebd82dc", "Flämig 1974 (Lukaskirche), the two choruses missing from the Bach Edition row: " + _R24),
    "fcdcd2d1-04c9-43e5-8f39-b373d97d5a2c": ("445cfe98-7a2e-4404-9bb0-919c7ebd82dc", "Flämig 1974 with Burmeister, on In dulci jubilo: " + _R24),
    "4c7e0516-a11b-4c6b-a651-ff2c1e247169": ("445cfe98-7a2e-4404-9bb0-919c7ebd82dc", "Flämig 1974, a chorale on Vom Himmel hoch da komm ich her: " + _R24),
    "25cab5ad-b0ba-4b50-8add-4d4875f6a0d0": ("4ad20845-6f4a-443e-af2c-775983aab0c3", "Güttler (Virtuosi Saxoniae, Concentus Vocalis), three choruses on In dulci jubilo: " + _R24),
    "a5f38115-6af6-4b94-85c1-049ef99d91a4": ("073e2793-3b34-4daa-a093-b4fe007223d9", "Schreier 1986-87 (Lukaskirche), reissued on Best of Bach: " + _R24),
    "76845d9e-028c-4683-aee3-19a75291ee18": ("073e2793-3b34-4daa-a093-b4fe007223d9", "Schreier 1986-87, the opening chorus on High-Tech Chöre (not an arrangement): " + _R24),
    "8b214893-a6dd-49f1-9d7d-1c5a1e8eb0a2": ("237d1a37-32c5-4372-8131-4beb4923ac0d", "Corboz 1984 (Casino de Vevey), the choruses: " + _R24),
    "dd74c54a-46d1-4d5c-bd5e-1c88157ef8fe": ("a58e755d-24b0-43b3-b3d9-342a9477600a", "Münchinger 1966 (Lübecker Kantorei), on a Christmas compilation: " + _R24),
    "4305ee57-dcd7-48fa-a932-70d6a0d2fe22": ("e0a3c345-4eb2-443d-ae8e-9a270db9b047", "Werner's Christmas Oratorio (Heinrich-Schütz-Chor, Pforzheim), the choruses: " + _R24),
    "a582b605-b06c-4050-9797-19a04904425c": ("aaeb4b6f-9a50-46af-97b6-6d6435f82e04", "Werner 1964 Easter Oratorio, the Sinfonia with Maurice André on his Edition: " + _R24),
    "61d29693-2c22-400f-a053-bb891f184162": ("5d66de94-55b3-47cb-ba36-27507c05bddf", "Guttenberg 1991 (Peace on Earth), the closing chorale: " + _R24),
    "114336b4-7316-48c4-a2e9-4015149ddc31": ("3e17b5be-33ef-43dc-a8d1-15e8a92cc4c1", "Ericson 1993, the opening chorus on a compilation: " + _R24),
    "ee31932f-c1bf-47d0-bbd8-052dff462909": ("a30319d6-71ee-43f6-9cee-b0e6cc6c1ace", "Koopman 1996, an aria on a Christmas compilation: " + _R24),
    "7eee964f-fa26-4b87-bfa5-c655c1aff23e": ("2c6ab395-13f4-4bde-b7cb-cde2257fa9be", "Koopman's Ascension Oratorio (Cantatas, Volume 20), the choruses dated 2003 and the rest 2002: " + _R24),
    "b4d8e162-5e99-4672-a4b6-6a9fb2f1a8f7": ("7954f28e-30fe-40a4-807f-08b18fd03de3", "Fasolis 2002-03, the undated reissue: " + _R24),
    "58c1d1af-68cc-46ff-93b5-436c8fb58034": ("7954f28e-30fe-40a4-807f-08b18fd03de3", "Fasolis 2002-03, the undated reissue: " + _R24),
    "2b054c78-d74e-4498-bc64-ee8d28083b29": ("c8dbae52-6610-4471-89e8-499555a67a71", "Oberfrank 1992 (Festetich Castle), the choruses: " + _R24),
    "92fd567d-6861-48a8-87e3-7c0eeb3c0a3f": ("392efbe7-9024-4b89-926c-ba995c52283f", "Shaw (Christmas with Robert Shaw), the Sinfonia: " + _R24),
    "93a3886b-ddeb-4a62-9b27-92b866e619e7": ("408cb448-ec59-4541-b0fe-a3c18fdf235d", "King 1998 (The Bright Seraphim), reissued on Essential Bach: " + _R24),
    "ccb891c8-6d60-4cf5-b5b9-97c3f99f5128": ("a7559a5c-72ed-4e7b-89a4-30c91a36f76b", "Somary 1974 (Conway Hall), the recitative and aria missing from the other row: " + _R24),
    "95adc5fa-b9f1-4b2b-a4a2-5d5d43f34577": ("2000204d-c096-4569-b4c5-143d5fcd5220", "Titov 1994, the same five movements reissued: " + _R24),
    "9eaa9656-c84b-44c1-85e4-14d8cde26e9f": ("2bdb5e3e-631f-4cc5-ad29-e32571d46ce6", "Christophers 1993, the opening chorus on Silent Night: " + _R24),
    "bd240162-3e7f-49f9-ad63-048af06f5951": ("59be5961-3fe8-4467-8d3b-f0caa01d7601", "Jochum 1973, the opening chorus on Leichte Klassik: " + _R24),
    "6744fef6-4420-4f9b-a18a-c52632a19b2f": ("bcc3a30d-2289-410c-b140-11efc77d4670", "Herreweghe 1993 (Patriasz was his alto), on A New Approach to Johann Sebastian Bach: " + _R24),
    "3cb00031-d48d-401f-b566-4b63eca76a85": ("b5d2404c-9117-4889-8c4b-6ca6d5c56989", "Dolci (Musica Fiorita): the bass aria missing from the 2017 set, on the same album and in the same place, dated 2012: " + _R24),
}
_OVERRIDE24 = {
    "61917e7a-29b1-43d3-8682-51390d515bdd": ({"performers": [
        {"name": "Concerto Köln", "role": "orchestra"}, {"name": "Vokalensemble Frankfurt", "role": "choir"},
        {"name": "Ralf Otto", "role": "conductor"}, {"name": "Ruth Ziesak", "role": "soprano"},
        {"name": "Monica Groop", "role": "alto"}, {"name": "Christoph Prégardien", "role": "tenor"},
        {"name": "Klaus Mertens", "role": "bass"}]},
        "Otto's Christmas Oratorio (1991): the choir is Vokalensemble Frankfurt (bach-cantatas.com); 'VokalEnsemble Köln' on a compilation row is a miscredit (settled at Gonçalo's request)"),
    "62b03fc8-c688-476f-9f26-603ed608ead5": ({"arrangement": True},
        "The Sublime Treble Voice of James Rainbird: an aria sung by a treble with piano, as the Vienna Boys Choir's (settled at Gonçalo's request)"),
    "2a7db416-ea37-4dc0-b080-c04b800a7acc": ({"arrangement": True},
        "New York Philharmonia Virtuosi (Kapp) on a Brandenburg Concertos album: the opening chorus and closing chorale played by the orchestra without choir (settled at Gonçalo's request)"),
    "4792824c-33fe-4f02-8efa-2acecb7f1bc8": ({"performers": [
        {"name": "Thomanerchor Leipzig", "role": "choir"}, {"name": "Gewandhausorchester Leipzig", "role": "orchestra"},
        {"name": "Gotthold Schwarz", "role": "conductor"}, {"name": "Dorothee Mields", "role": "soprano"},
        {"name": "Elvira Bill", "role": "alto"}, {"name": "Patrick Grahl", "role": "tenor"},
        {"name": "Markus Schäfer", "role": "tenor"}, {"name": "Klaus Häger", "role": "baritone"}]},
        "Schwarz's Christmas Oratorio with the Thomanerchor (2018): 'The Saint Thomas Choir of Men and Boys' is the New York choir, credited by mistake, and the orchestra was credited twice (settled at Gonçalo's request)"),
    "77879b0a-0e3f-494a-8b7e-56dce4c6be67": ({"arrangement": True, "performance_practice": "unknown", "performers": [
        {"name": "The King’s Singers", "role": "choir"}, {"name": "WDR Big Band", "role": "orchestra"},
        {"name": "Bill Dobbins", "role": "conductor"}]},
        "The King's Singers with the WDR Big Band (Kölner Philharmonie, 2009): Bill Dobbins's jazz big-band arrangement; the band was credited as conductor (checker, run 24)"),
    "448d2a04-7242-4389-9822-ce47c5de1d81": ({"arrangement": True},
        "Jubilate Deo (Vienna Boys Choir, 2012): the alto aria 'Bereite dich, Zion' sung by the choir with piano (checker, run 24)"),
    "ea16d634-df33-439f-bc0d-89f283e23400": ({"performance_practice": "historical"},
        "Handel and Haydn Society (Llewellyn, Jordan Hall 2007) is a period-instrument orchestra (checker, run 24)"),
    "b5d2404c-9117-4889-8c4b-6ca6d5c56989": ({"performance_practice": "historical"},
        "Musica Fiorita (Daniela Dolci, Basel) plays on period instruments (checker, run 24)"),
    "05e89119-00fa-45b0-836e-657d0b038a73": ({"years": [2013], "movements": [f"249:{i}" for i in range(11)]},
        "Gardiner's Easter Oratorio (SDG 719): recorded 24-26 June 2013 at Cadogan Hall, each movement on its own track; the alto aria 'Saget, saget mir geschwinde' is not linked in MusicBrainz (MusicWeb review) (checker, run 24)"),
    "ed5e9da7-f77b-42d5-b98e-0e74466238fa": ({"released": 2024},
        "Gardiner's second Christmas Oratorio: recorded at St Martin-in-the-Fields in December 2022, released by DG on 25 October 2024; the 1990 first release is another set's (checker, run 24)"),
    "eca66f0a-7c00-4685-b085-0395b3819e2d": ({"performers": [
        {"name": "Akademie für Alte Musik Berlin", "role": "orchestra"}, {"name": "Chor des Bayerischen Rundfunks", "role": "choir"},
        {"name": "Peter Dijkstra", "role": "conductor"}, {"name": "Rachel Harnisch", "role": "soprano"},
        {"name": "Anke Vondung", "role": "mezzo-soprano"}, {"name": "Maximilian Schmitt", "role": "tenor"},
        {"name": "Christian Immler", "role": "bass"}]},
        "Dijkstra's Christmas Oratorio (Herkulessaal, 11-12 December 2010, BR Klassik): René Jacobs and Andreas Scholl are credits from Jacobs's 1997 set with the same orchestra (MusicWeb review) (checker, run 24)"),
    "9893c11e-b8f5-476b-b0c2-5af9961e6e45": ({"performers": [
        {"name": "Academy of St Martin in the Fields", "role": "orchestra"}, {"name": "Choir of King’s College, Cambridge", "role": "choir"},
        {"name": "Philip Ledger", "role": "conductor"}, {"name": "Elly Ameling", "role": "soprano"},
        {"name": "Dame Janet Baker", "role": "mezzo-soprano"}, {"name": "Robert Tear", "role": "tenor"},
        {"name": "Dietrich Fischer‐Dieskau", "role": "bass"}]},
        "Ledger's Christmas Oratorio (King's College Chapel, 1976): Marriner did not take part; he is a credit carried over from the Academy's compilations (checker, run 24)"),
    "557a51fa-3445-462c-9a30-b3fcde2e1a0f": ({"performers": [
        {"name": "Academy of St. Martin in the Fields", "role": "orchestra"}, {"name": "Sir Neville Marriner", "role": "conductor"},
        {"name": "Dame Janet Baker", "role": "mezzo-soprano"}, {"name": "Iona Brown", "role": "violin"}]},
        "Marriner with Janet Baker: Baker was given Iona Brown's violin credit (checker, run 24)"),
    "f45c0468-56a8-4347-ae14-5e69e2809226": ({"performers": [
        {"name": "Neues Bachisches Collegium Musicum", "role": "orchestra"}, {"name": "Max Pommer", "role": "conductor"},
        {"name": "Ludwig Güttler", "role": "trumpet"}, {"name": "Siegfried Lorenz", "role": "bass"}]},
        "Die Bach-Trompete (1984): Güttler is the trumpeter and Siegfried Lorenz the bass in 'Großer Herr, o starker König'; Güttler was given the bass credit (checker, run 24)"),
    "04202b16-e4ff-45b7-a1d9-38d799efb46d": ({"performers": [
        {"name": "Gaechinger Cantorey", "role": "ensemble"}, {"name": "Hans-Christoph Rademann", "role": "conductor"},
        {"name": "Regula Mühlemann", "role": "soprano"}, {"name": "Anna Lucia Richter", "role": "soprano"},
        {"name": "Wiebke Lehmkuhl", "role": "alto"}, {"name": "Sebastian Kohlhepp", "role": "tenor"},
        {"name": "Michael Nagy", "role": "bass"}]},
        "Rademann's Christmas Oratorio (Liederhalle, 2016): the Gaechinger Cantorey is choir and orchestra; Rilling and 'Gächinger Kantorei Stuttgart' as orchestra are credits from the joined row (checker, run 24)"),
    "3570056d-9a96-480f-958b-a4e53aa2042d": ({"performers": [
        {"name": "Berliner Philharmoniker", "role": "orchestra"}, {"name": "Berliner Motettenchor", "role": "choir"},
        {"name": "RIAS Kammerchor", "role": "choir"}, {"name": "Fritz Lehmann", "role": "conductor"},
        {"name": "Günther Arndt", "role": "chorus master"}, {"name": "Gunthild Weber", "role": "soprano"},
        {"name": "Sieglinde Wagner", "role": "alto"}, {"name": "Helmut Krebs", "role": "tenor"},
        {"name": "Heinz Rehfuss", "role": "bass"}]},
        "Lehmann's Christmas Oratorio (1955-56): Günther Arndt, the chorus master, is credited as conductor on one row (checker, run 24)"),
    "ff49b1c4-d1b7-432a-85a6-cc5e9ca2d1b5": ({"performers": [
        {"name": "Bach Collegium Japan", "role": "orchestra"}, {"name": "Bach Collegium Japan Chorus", "role": "choir"},
        {"name": "Masaaki Suzuki", "role": "conductor"}]},
        "Suzuki is credited twice, in Latin and Japanese script, and once only as performer (as Ozawa, run 23) (checker, run 24)"),
    "94b859a8-75d9-466f-a646-3c8dc367e64e": ({"performers": [
        {"name": "Bach Collegium Japan", "role": "orchestra"}, {"name": "Masaaki Suzuki", "role": "conductor"},
        {"name": "Monika Frimmer", "role": "soprano"}, {"name": "Midori Suzuki", "role": "soprano"},
        {"name": "Yoshikazu Mera", "role": "alto"}, {"name": "Gerd Türk", "role": "tenor"}, {"name": "Peter Kooij", "role": "bass"}]},
        "Suzuki is credited twice, in Latin and Japanese script, and once only as performer (as Ozawa, run 23) (checker, run 24)"),
}

JOIN_BY_SNAPSHOT["oratorios"].update(_JOIN24)
OVERRIDE_BY_SNAPSHOT["oratorios"].update(_OVERRIDE24)

# Run 25: the Motets (BWV 225-231, 118) and the Missae breves and mass movements (BWV 233-242).
EXCLUDE_BY_SNAPSHOT["motets"] = {
    "b699fa69-ee6c-4942-91a0-bccc9bc18328": "Douglas E. Bush's Orgelbüchlein: the organ chorale prelude 'Jesu, meine Freude' (BWV 610) linked to the motet's opening chorale on the same hymn (as in the Oratorios, run 24)",
    "48486cd6-e305-40fb-a7ec-551f32ed4c88": "Dick Koomans on Het Historische Orgel in Nederland: an organ piece on 'Jesu, meine Freude' linked to the whole motet; organ alone, no choir",
    "b0adfb63-1119-4ae1-9e59-72ec139eb0e4": "Marie-Louise Beckman's Pastoral: an organ chorale prelude on 'Jesu, meine Freude' linked to the motet's opening chorale",
}
_R25 = "the same performers and recording year; complementary movements or a reissue (run 25)"
JOIN_BY_SNAPSHOT["motets"] = {
    "79a65d74-1392-4e89-9ae4-3d2b6f5542e9": ("41030619-4ed5-4c7d-ab83-460acd8d8456", "Gardiner's Erato motets (1980), BWV 228 on another issue of the set: " + _R25),
    "d784bfae-3627-47df-a2af-328476b32053": ("41030619-4ed5-4c7d-ab83-460acd8d8456", "Gardiner's Erato motets (1980), Jesu, meine Freude reissued on Motetten und Kantaten: " + _R25),
    "4ed6e6d3-b8db-4e8a-ad5e-dd1b7815220b": ("8f6e98b7-416d-4ce0-a16e-d4a79c0942e7", "Eschenburg's motets with the Rostocker Motettenchor (1982-83), BWV 225 on Vokalmusik 2: " + _R25),
    "f769ec80-f8c9-4885-bdcd-e92109055d23": ("8f6e98b7-416d-4ce0-a16e-d4a79c0942e7", "Eschenburg's motets (1982-83), BWV 227 on Vokalmusik 2: " + _R25),
    "2d98b1e4-3b10-49ff-88f1-1fc6b4459222": ("8f6e98b7-416d-4ce0-a16e-d4a79c0942e7", "Eschenburg's motets (1982-83), BWV 229 on Vokalmusik 2: " + _R25),
    "43887765-589e-45c5-a2f6-3c28863dff30": ("8f6e98b7-416d-4ce0-a16e-d4a79c0942e7", "Eschenburg's motets (1982-83), BWV 230 on Christmas Music: " + _R25),
    "2b135398-1d3a-4676-beca-1157031475c6": ("7bc2fb9c-51bb-41ae-bbc6-22bf83f8b886", "Jacobs's motets (1995), BWV 225 on A New Approach to Johann Sebastian Bach: " + _R25),
    "8098ab33-406b-4449-b006-d0c73d7ef565": ("2fa8c179-ddfe-427b-b729-753254b7281d", "Marlow's motets with Trinity College (1988), BWV 226 on The Great Tradition: " + _R25),
    "71ee2df4-fcbc-45a4-a52a-a4bdf80d183e": ("2fa8c179-ddfe-427b-b729-753254b7281d", "Marlow's motets with Trinity College (1988), BWV 230 on Inspired Voices: " + _R25),
    "cae564c4-d440-4111-8901-5b5a9a7fae81": ("9becd188-8eea-4aec-84d2-f7eb054cd61f", "Schneidt's 1973 Singet dem Herrn on Tune Your Brain With Bach, the original recording, not an arrangement (as Richter, run 24): " + _R25),
}
OVERRIDE_BY_SNAPSHOT["motets"] = {
    "c9524c6e-ce19-42f3-a4df-69982cd9c873": ({"arrangement": False},
        "Biller's BWV 118 with the Baroque Brass of London: the first version is scored for litui, cornett and trombones, so the brass group plays the original, not an arrangement"),
    "434c8891-e213-4b6c-be56-8f348c6dece7": ({"arrangement": True},
        "Re-Switched: Bach on the Phone: Rainer Sauer's electronic version of Jesu, meine Freude"),
    "01dce589-425b-411c-8093-dee2f2861b3a": ({"arrangement": True},
        "Bach Coltrane: Raphaël Imbert's jazz quartet plays Jesu, meine Freude"),
}

_C25 = "(checker, run 25)"
JOIN_BY_SNAPSHOT["motets"].update({
    "03ce01ae-4cd7-4343-b81f-49fb70616936": ("b97ee1ef-1ad9-49e2-996f-24fc4f21c5a2", "Jürgens's BWV 118 (1966-67) on Bach 2000; the Teldec LP credits the Leonhardt-Consort, the reissue Concerto Amsterdam: " + _R25 + " " + _C25),
    "24a78b99-c5b2-4372-9206-c049ced2f0b8": ("ef5cd19b-2108-4926-b56d-4493430ef2e7", "Bernius's 2012 Carus motets, Jesu, meine Freude on Les Diapason d'or (Septembre 2012): a reissue " + _C25),
    "0e49a6a6-a069-4a31-bc8a-cbccacb650bf": ("1e70b23e-9036-46ef-b67e-30dec46fd49b", "Gardiner's live motets (2011, SDG), Der Geist hilft on Les Diapason d'or (Été 2012): a reissue " + _C25),
    "e7de42a2-bf74-4f40-8297-6ccbf9024869": ("346c8078-7488-4672-9173-65e6caa24a26", "Schweizer's Pforzheim recordings (1990), BWV 118 on another budget reissue: " + _R25 + " " + _C25),
    "a7cd411f-ef1c-4568-b0a6-6e1f5689af1f": ("8f6e98b7-416d-4ce0-a16e-d4a79c0942e7", "Eschenburg's Rostock motets with Capella Fidicinia (Hans Grüß), Jesu, meine Freude on Sternstunden der Musik: a reissue " + _C25),
})
JOIN_BY_SNAPSHOT["missae-breves"] = {
    "5ac28cca-c49b-4eb9-8d68-1d7516785f33": ("a3e2dcd9-ddd4-42cf-b367-9367f6600967", "Schreier's missae with the RIAS Kammerchor (Philips, 1994), the choruses reissued in Bach 333: " + _R25 + " " + _C25),
    "8650636f-2b2c-43ff-b2e0-f6a48c3ec60c": ("a3e2dcd9-ddd4-42cf-b367-9367f6600967", "Schreier's missae (Philips, 1994), the choruses reissued in Bach 333: " + _R25 + " " + _C25),
    "bb29b3c2-d71f-465d-9813-ab9aa808f1ed": ("f7400229-6c81-4c2b-8987-fb11695d9ff6", "Corboz's 1973 Latin church music on Bach 2000: the Kyrie of BWV 234, the one movement the set's other row lacks " + _C25),
}
NO_JOIN_BY_SNAPSHOT["missae-breves"] = {
    "bde951cf-f899-4967-979e-ba38f7154125": "Rilling's earlier BWV 234 (Figuralchor der Gedächtniskirche, Württembergisches Kammerorchester Heilbronn; Bence, Fahberg, Maier, Schaible) is coupled with his Gächinger Kantorei 233 and 236 on one undated disc: two performances " + _C25,
}
_BCJ = "Suzuki is credited twice, in Latin and Japanese script, and sometimes only as performer (as in run 24) " + _C25
OVERRIDE_BY_SNAPSHOT["motets"].update({
    "c3f855a7-7425-4f86-9953-0bd46822db24": ({"performers": [{"name": "Regensburger Domspatzen", "role": "choir"},
        {"name": "Capella Academica Wien", "role": "orchestra"}, {"name": "Hanns‐Martin Schneidt", "role": "conductor"},
        {"name": "Eduard Melkus", "role": "director"}]},
        "Schneidt conducts the Domspatzen, as on his 1973 motets; Melkus directs his Capella Academica Wien (the rows swap the credits) " + _C25),
    "8bd9fe87-086c-46c9-926e-9eebf5a01e7f": ({"notes": "Sung with a viol consort on an album of chorale preludes for viols. Which four-part setting of 'Jesu, meine Freude' this is (the motet's opening chorale or another harmonisation such as BWV 358) has not been checked."},
        "Preludi ai corali: the chorale may be another harmonisation of the hymn; flagged for a contributor " + _C25),
    "8f6e98b7-416d-4ce0-a16e-d4a79c0942e7": ({"performers": [{"name": "Rostocker Motettenchor", "role": "choir"},
        {"name": "Capella Fidicinia", "role": "orchestra"}, {"name": "Hartwig Eschenburg", "role": "conductor"},
        {"name": "Hans Grüß", "role": "director"}]},
        "Hans Grüß directs Capella Fidicinia; the joined rows credit him twice, once as Grüss " + _C25),
    "03e0b39f-0ddc-4dd4-b495-59d4293990f1": ({"performers": [{"name": "Choir of King’s College, Cambridge", "role": "choir"},
        {"name": "Stephen Cleobury", "role": "conductor"}, {"name": "Benjamin Bayl", "role": "organ"}]},
        "Cleobury's 1999-2000 disc: the rows credit Benjamin Bayl on the organ; Willcocks comes from another track " + _C25),
    "7ad1cc1a-d52a-4560-8b32-bb39ad6c3373": ({"performers": [{"name": "St. Olaf Choir", "role": "choir"},
        {"name": "Olaf C. Christiansen", "role": "conductor"}]}, "Olaf C. Christiansen directed the St. Olaf Choir " + _C25),
    "3003a0e5-e1d4-4a35-a8f3-0302ca8634f2": ({"performers": [{"name": "Bach Collegium Japan", "role": "orchestra"},
        {"name": "Masaaki Suzuki", "role": "conductor"}]}, _BCJ),
    "418cb778-4b9f-4af5-b24e-28848f8f79b9": ({"arrangement": True, "notes": None, "performers": [{"name": "Calmus Ensemble", "role": "choir"},
        {"name": "Lautten Compagney", "role": "orchestra"}, {"name": "Wolfgang Katschner", "role": "conductor"}]},
        "BACHArkaden (Carus): an arranged programme, with bells and flute added to Jesu, meine Freude (MusicWeb review); Calmus is credited twice " + _C25),
    "1771796c-2da9-4c6b-b181-4b11a6dd33f1": ({"performance_practice": "historical"},
        "Herreweghe's Bach is with the period forces of Collegium Vocale Gent " + _C25),
    "7e8730a7-1725-4e00-bf23-8f083e0fe5d9": ({"performance_practice": "historical"},
        "Hermann Max's Rheinische Kantorei motets are with his period group Das Kleine Konzert, credited only on the album " + _C25),
    "61978acd-7fbb-4975-a040-a947bafcdf7e": ({"performance_practice": "unknown"},
        "Nicol Matt's Brilliant chorales: the Freiburger Barockorchester credit is probably album-level, from other tracks " + _C25),
    "1b8f7745-d471-4a7f-bc64-b9cf58c639f2": ({"performance_practice": "unknown"},
        "Nicol Matt's Brilliant chorales: the Freiburger Barockorchester credit is probably album-level, from other tracks " + _C25),
    "0a7b4ead-196f-4f47-b06f-084b3f3d6f66": ({"notes": None}, "Parrott's \"Jesu, meine Freude\" disc holds the whole motets, not a selection " + _C25),
    "17eee693-b84c-4292-bc42-f86aa57157f1": ({"notes": None}, "Biller's Bach in Leipzig holds all six motets, not a selection " + _C25),
})
OVERRIDE_BY_SNAPSHOT["missae-breves"] = {
    "bde951cf-f899-4967-979e-ba38f7154125": ({"performers": [{"name": "Figuralchor der Gedächtniskirche Stuttgart", "role": "choir"},
        {"name": "Württembergisches Kammerorchester Heilbronn", "role": "orchestra"}, {"name": "Helmuth Rilling", "role": "conductor"},
        {"name": "Antonia Fahberg", "role": "soprano"}, {"name": "Margarethe Bence", "role": "alto"}, {"name": "Theophil Maier", "role": "tenor"},
        {"name": "Ulrich Schaible", "role": "bass"}]},
        "Rilling's earlier BWV 234, kept apart from the disc's other performance (NO_JOIN): the conductor credit sits on the coupled row " + _C25),
    "0887f136-99de-4c1b-817c-8a5faddd5f8c": ({"performers": [{"name": "The Sixteen", "role": "choir"},
        {"name": "Orchestra of The Sixteen", "role": "orchestra"}, {"name": "Harry Christophers", "role": "conductor"}]},
        "Harry Christophers conducts; MusicBrainz gives him the orchestra role " + _C25),
    "e144695e-1a69-448c-b7f4-0c0ae2f9f881": ({"performers": [{"name": "Collegium Vocale Gent", "role": "choir"},
        {"name": "Philippe Herreweghe", "role": "conductor"}, {"name": "Agnès Mellon", "role": "soprano"},
        {"name": "Gérard Lesne", "role": "alto"}, {"name": "Christoph Prégardien", "role": "tenor"}, {"name": "Peter Kooy", "role": "bass"}]},
        "Herreweghe's 1990 Missae BWV 233 & 236: Rubens, Houtzeel and Bauer are the soloists of his 2003 performance, from a joined reissue " + _C25),
    "c02236ad-c043-4872-b3dd-91742217572b": ({"performers": [{"name": "Bach Collegium Japan", "role": "orchestra"},
        {"name": "Masaaki Suzuki", "role": "conductor"}, {"name": "Hana Blažíková", "role": "soprano"}, {"name": "Robin Blaze", "role": "countertenor"},
        {"name": "Gerd Türk", "role": "tenor"}, {"name": "Peter Kooij", "role": "bass"}]}, _BCJ),
    "4673a494-e2c4-4550-9cf0-57175428f46e": ({"performers": [{"name": "Bach Collegium Japan", "role": "orchestra"},
        {"name": "Masaaki Suzuki", "role": "conductor"}, {"name": "Hana Blažíková", "role": "soprano"}, {"name": "Robin Blaze", "role": "countertenor"},
        {"name": "Peter Kooij", "role": "bass"}]}, _BCJ),
    "23df9875-10c0-41ed-a00c-85b947b38286": ({"performers": [{"name": "Bach Collegium Japan", "role": "orchestra"},
        {"name": "Masaaki Suzuki", "role": "conductor"}, {"name": "Joanne Lunn", "role": "soprano"}, {"name": "Robin Blaze", "role": "countertenor"}]}, _BCJ),
    "594b2de2-7561-46ec-9626-058c9e3feaf8": ({"performers": [{"name": "Bach Collegium Japan", "role": "orchestra"},
        {"name": "Masaaki Suzuki", "role": "conductor"}]}, _BCJ),
    "a3e2dcd9-ddd4-42cf-b367-9367f6600967": ({"performers": [{"name": "Kammerorchester Carl Philipp Emanuel Bach", "role": "orchestra"},
        {"name": "RIAS Kammerchor", "role": "choir"}, {"name": "Peter Schreier", "role": "conductor"}, {"name": "Barbara Bonney", "role": "soprano"},
        {"name": "Birgit Remmert", "role": "mezzo-soprano"}, {"name": "Rainer Trost", "role": "tenor"}, {"name": "Olaf Bär", "role": "baritone"}]},
        "Schreier conducts his 1994 Philips missae; the soloists' roles are from the release " + _C25),
}

INSTRUMENTS = {
    "cello": "cello", "violoncello": "cello",
    "baroque cello": "baroque-cello", "baroque violoncello": "baroque-cello",
    "violoncello piccolo": "violoncello-piccolo", "five-string cello": "violoncello-piccolo",
    "violoncello da spalla": "violoncello-da-spalla", "viola da spalla": "violoncello-da-spalla",
    "viola": "viola", "viola da gamba": "viola-da-gamba", "violin": "violin",
    "baroque violin": "baroque-violin",
    "guitar": "guitar", "classical guitar": "guitar", "acoustic guitar": "guitar",
    "lute": "lute", "harpsichord": "harpsichord", "piano": "piano", "grand piano": "piano",
    "organ": "organ", "pipe organ": "organ", "clavichord": "clavichord", "fortepiano": "fortepiano",
    "harpsichord / cembalo": "harpsichord", "cembalo": "harpsichord",
    "lautenwerck": "harpsichord", "tangent piano": "fortepiano", "lute-harpsichord": "harpsichord",
    "flute": "flute", "transverse flute": "flute", "concert flute": "flute",
    "baroque flute": "traverso", "traverso": "traverso", "flauto traverso": "traverso",
    "transverse flute (baroque)": "traverso", "recorder": "recorder", "alto recorder": "recorder",
    "treble recorder": "recorder", "oboe": "oboe", "baroque oboe": "oboe",
    "bass viol": "viola-da-gamba", "treble recorder / alto recorder": "recorder",
}
SAME_PERSON = {"Kovács László": "László Kovács", "Leonardo García-Alarcón": "Leonardo García Alarcón", "鈴木雅明": "Masaaki Suzuki", "Александр Титов": "Alexander Titov", "정명훈": "Myung-Whun Chung", "寺神戸亮": "Ryo Terakado"}
# One group credited under two or more names on one recording (local-language names, old and new names, an
# umbrella credit next to the group's own), run 30. The first one credited stays.
GROUP_ALIASES = [
    ("Tampere Filharmonia", "Tampereen kaupunginorkesteri"),  # run 35
    ("Chamber Orchestra of the Warsaw Philharmonic", "Orkiestra Kameralna Filharmonii Narodowej"),
    ("Failoni Chamber Orchestra", "Failoni Kamarazenekar", "Budapest Failoni Chamber Orchestr", "Budapest Failoni Chamber Orchestra"),
    ("Hungarian Radio Choir", "Magyar Rádió énekkara", "Magyar Rádió és Televízió énekkara"),
    ("I Solisti di Zagreb", "Zagrebački solisti"),
    ("Ostrobothnian Chamber Orchestra", "Keski‐Pohjanmaan Kamariorkesteri", "Keski-Pohjanmaan Kamariorkesteri"),
    ("Prague Philharmonia", "Pražská komorní filharmonie"),
    ("Netherlands Chamber Orchestra", "Nederlands Kamerorkest"),
    ("Klaipėda Chamber Orchestra", "Klaipėdos kamerinis orkestras"),
    ("Swedish Radio Choir", "Radiokören"),
    ("Orchestre de Chambre de la Sarre", "Kammerorchester des Saarländischen Rundfunks"),
    ("Ensemble vocal Yves Rudelle", "Yves Rudelle Vocal Ensemble"),
    ("Camerata Academica of Salzburg", "Camerata Academica Salzburg", "Camerata Salzburg"),
    ("Chor der St.-Hedwigs‐Kathedrale Berlin", "Chor der St. Hedwigs‐Kathedrale Berlin"),
    ("Domkapelle Berlin", "Berliner Domkapelle"),
    ("BBC Welsh Chorus", "BBC National Chorus of Wales"),
    ("The Choir of St John’s College, Cambridge", "Choir of St John’s College, Cambridge", "Choir of St John's College, Cambridge"),
    ("Thomanerchor Leipzig", "Thomanerchor"),
    ("Gewandhausorchester Leipzig", "The Gewandhaus Orchestra of Leipzig"),
    ("The New Symphony Orchestra mit Chor", "New Symphony Orchestra of London"),
    ("The Orchestra of Emmanuel Music", "The Orchestra and Chorus of Emmanuel Music"),
    ("Publick Musick", "Publick Musick Orchestra and Choir"),
    ("Pulcinella", "Pulcinella Orchestra"),
    ("Pygmalion", "Ensemble Pygmalion"),
    ("Pforzheimer Kammerorchester", "Pforzheim Chamber Orchestra", "Südwestdeutsches Kammerorchester Pforzheim"),
    ("Les petits chanteurs de Versailles", "Les petits chanteurs de Saint-François de Versailles"),
    ("Sinfonie Saint-Julien", "Les Musiciens de Saint-Julien"),
    ("Deutsche Bachsolisten", "German Bach Orchestra"),
    ("Wandsworth School Choir", "Wandsworth School Boys’ Choir", "Wandsworth School Boys' Choir"),
    ("Gabrieli Players", "Gabrieli Consort & Players"),
    ("Gaechinger Cantorey", "Gächinger Kantorei Stuttgart"),
    ("Basel Boys Choir", "Knabenkantorei Basel"),
]
IMPLIED = {"1048": {1: [0, 2]},
           "127": {5: [0, 1, 2, 3, 4]},  # the appendix version of the opening chorus (run 29): a set with I–V is complete
           "811": {4: [3]}}  # the Double of English Suite No. 6 is usually on the Sarabande's track
CELLO_FAMILY = ["cello", "baroque-cello", "violoncello-piccolo", "violoncello-da-spalla"]
HISTORICAL = {"baroque-cello", "violoncello-piccolo", "violoncello-da-spalla", "viola-da-gamba", "baroque-violin",
              "harpsichord", "clavichord", "fortepiano"}
MODERN = {"piano"}
KEYBOARD = ["harpsichord", "piano", "clavichord", "organ", "fortepiano"]
# Chamber mode: instruments that usually play the continuo, so a credit for one of them alone does not say
# what the solo part was played on.
CONTINUO = {"harpsichord", "piano", "organ", "fortepiano", "lute", "cello", "baroque-cello", "viola-da-gamba"}
HISTORICAL_LEAD = {"baroque-violin", "baroque-cello", "viola-da-gamba", "traverso", "recorder", "violoncello-piccolo"}
# Chamber mode: credits for an accompaniment the music was not written for (a harp or kantele for the
# harpsichord, percussion added). The solo part keeps its instrument; the recording is an arrangement.
CHAMBER_ARRANGED = re.compile(r"\bharp\b|kantele|percussion", re.I)
# Chamber mode: players known to play the flute parts on a period flute, often credited just "flute" or
# "transverse flute" (which maps to the modern flute).
TRAVERSO_PLAYERS = re.compile(r"barthold kuijken|frans br.ggen|wilbert hazelzet|lazarevitch|frank theuns|konrad h.nteler|"
                              r"karl kaiser|jed wentz|alexander murray|ashley solomon|janet see|kossenko|marc hanta|"
                              r"stephen preston|beznosiuk|linde brunmayr|stephen schultz|toshiyuki shibata|anna besson|"
                              r"emi ferguson|diana baroni|marten root|pauliina fred|leopold stastny|christopher krueger", re.I)

# Orchestral and other ensemble works (snapshot native ["ensemble"]): the group plays; what needs
# working out is whether the group plays period instruments, and whether it is an arrangement.
GROUP_TYPES = {"Orchestra", "Group", "Choir"}
# Credits that only a period-instrument performance has.
PERIOD_INSTRUMENT = re.compile(r"baroque|natural (horn|trumpet)|corno da caccia|traverso|transverse flute \(baroque\)")
# Ensembles that play on period instruments. Matched against performer names, so it also
# catches them when MusicBrainz gives no instrument credits.
PERIOD_ENSEMBLE = re.compile(
    r"hannoversche hofkapelle|magdalena consort|the bach players|huelgas|"  # run 29
    r"k.lner akademie|"  # run 34
    r"baroque|barock|barroc|baroc|antiqua|alte musik|ancient music|concentus musicus|leonhardt|collegium aureum|"
    r"petite bande|english concert|taverner|brandenburg consort|giardino armonico|concerto italiano|bach collegium|"
    r"europa galante|age of enlightenment|tafelmusik|concert des nations|caf. zimmermann|dunedin consort|concerto copenhagen|"
    r"musiciens du louvre|zefiro|gardellino|b.rock|\barcangelo\b|accademia bizantina|apollo.s fire|capriccio stravagante|"
    r"freiburger barock|netherlands bach society|nederlandse bachvereniging|pratum integrum|la stravaganza|collegium musicum 90|"
    r"orchestra of the antipodes|australian brandenburg|concerto k.ln|kammerakademie|cantus c.lln|il pomo d.oro|"
    r"les arts florissants|le concert d.astr.e|ensemble 415|harmonie universelle|sonnerie|la serenissima|"
    r"academy of ancient|monteverdi(?![-‐ ]?chor\b)|concerto amsterdam|english baroque|holland baroque|il complesso barocco|modo antiquo|ensemble 1700|"
    r"incogniti|florilegium|freitagsakademie|hanover band|musica florea|simphonie du marais|ensemble caprice|"
    r"wiener akademie(?! ?kammerchor|chor)|eighteenth century|new london consort|linde consort|schola cantorum basiliensis|musica amphion|"
    r"combattimento|harmony of nations|nova stravaganza|muses galantes|new dutch academy|magnifica comm?unit|"
    r"dantone|beznosiuk|barok|ensemble masques|les surprises|il fondamento|concert fran.ais|insula orchestra|"
    r"early music|voices of music|tulipa consort|trillium consort|apollon ensemble|american bach soloists|"
    r"ama deus|madeuf|blumenstock|boulder bach festival|king.s consort|musica alta ripa|musica alchemica|harmonie des saisons|"
    r"voce strumentale|capella academica wien|helicon ensemble|mosa.ques|talens lyriques|caravans.rail|retrospect ensemble|"
    r"capricornus|ensemble odyss|parlement de musique|phantasm|fretwork|hesp.rion|suonar parlante|les r.cr.ations|"
    r"musica ad rhenum|ricercar consort|ausonia|ensemble diderot|aulos ensemble|basses r.unies|"
    r"vox luminis|gabrieli consort|collegium vocale|chapelle royale|orchestra of the sixteen|gaechinger cantorey|"
    r"washington bach consort|les ambassadeurs|gioiosa marca|capella fidicinia|"
    # Run 25: period brass and continuo groups the Motets and Missae breves turned up.
    r"lautten compagney|concerto palatino|his majest(y|ie)s?.? sag|purcell quartet|"
    r"balthasar.neumann|kleine konzert|chapelle harmonique|solomon.s knot|pygmalion|gli angeli gen|la cetra|bach-stiftung|"
    # Run 23 (checker): period groups the Passions turned up.
    r"akad.mia\b|chapelle rh.nane|grande .curie|agr.mens|smithsonian chamber|collegium cartusianum|das neue orchester|"
    r"van diemen|pulcinella|op.ra royal|ensemble vanitas|"
    # Run 26: period groups the Secular Cantatas turned up.
    r"collegium 1704|parley of instruments|m.sicos do tejo|cappella coloniensis|"
    # Run 27: period groups the first part of the Church Cantatas turned up.
    r"banquet c.leste|alia mens|\bamarillis\b|aradia ensemble|ensemble correspondances|publick musick|i febiarmonici|orfeo 55|"
    # Run 30: period groups the last parts of the Church Cantatas turned up.
    r"clematis|ensemble matheus|la nuova musica", re.I)
# Modern-instrument groups whose names would otherwise match PERIOD_ENSEMBLE or whose credits mention period instruments.
MODERN_ENSEMBLE = re.compile(r"m.nchener bach|amsterdam chamber orchestra|kammerakademie potsdam|zurich baroque ensemble|^baroque chamber orchestra|"
                             r"hamburg symphony baroque|festival baroque orchestra|berliner barock solisten|french baroque orchestra|"
                             r"new bach collegium|neues bachisches|deutsche kammerakademie neuss|bach.collegium (stuttgart|m.nchen)", re.I)
# Credits or names that mean the music was arranged for other forces (jazz trio, brass band, synthesizer …).
ARRANGED = re.compile(r"drum|saxophone|synthesi[sz]er|moog|electric|accordion|marimba|vibraphone|tuba|"
                      r"clarinet|banjo|mandolin|ukulele|harmonica|beatbox|bass guitar|guitar", re.I)
ARRANGED_NAMES = re.compile(r"brass|blechbl|\bsax(ophone?)?\b(?<!manfred sax)|swingle|jazz|loussier|guitar|gitarr|switched.on|synth|\bbeat\b|"
                            r"loeki|seldom sene|baby einstein|babies|sweet little band|pink mice|\bthe nice\b|"
                            r"\ble orme\b|softcore|camarata|mantovani|rond. veneziano|stringfever|colliery|crusaders|"
                            r"percussion|duckmandu|galliano|trombone|alfee|moorhouse|anugama|dan gibson|syrinx|"
                            r"early learning centre|malmsteen|alkaloid|allegaeon|drinkall|\bfragile\b|ritenour|max richter|pieranunzi|alperin|dellarole|allhoff|joachim k.hn|"
                            r"glorvigen|horacio franco|mehmari|symphonette|ayasa|vomitron|\bdj\b|myleene klass|richard souther|\be nomine\b|thijs van leer|lingua ignota|dominic miller|david d.or|דוד ד׳אור|"
                            r"sarband|dance of joy|haitham haidar|\btarja\b|tord gustavsen", re.I)
# In orchestral works only: names of groups that are not orchestras, so play the music arranged.
ARRANGED_GROUP_NAMES = re.compile(r"quartet|quartett|quatuor|quartetto|\bcellos\b|(?<!hanover )\bband\b|"
                                  r"trumpet ensemble|brass|\btrio\b", re.I)
# In ensemble works with a scoring: solo wind and other obbligato instruments credited that the work is not
# written for mean an arrangement (a flute and an oboe in the double violin concerto, a violoncello piccolo
# for the second violin, a piccolo trumpet in a violin concerto), checked against the scoring of the works the
# recording plays when it plays only one. Continuo, string-section and recorder credits (often from other tracks of the album) are not checked.
OBBLIGATO = re.compile(r"flute|traverso|oboe|trumpet|horn|clarinet|violoncello piccolo|gamba", re.I)
# Release titles that say the performance is on period instruments.
PERIOD_RELEASE = re.compile(r"(antique|period|original) instruments", re.I)
# Keyboard concertos (BWV 1052–1065): works whose scoring starts with the solo harpsichord(s).
KEYBOARD_SOLO = re.compile(r"^(\d+ )?harpsichords?\b", re.I)
# In a keyboard concerto, melody soloists that mean a reconstruction for the lost original instrument.
RECONSTRUCTED_SOLO = re.compile(r"violin|oboe|flute|trumpet", re.I)
# Chamber mode: credits for a solo instrument the schema has no name for (filed as "other").
CHAMBER_OTHER_SOLO = re.compile(r"\bharp\b|pardessus|bandone|bassoon|fagott|pan flute", re.I)
# Credits MusicBrainz lists among instruments that name no instrument ("solo" from "solo piano" credits).
NOT_INSTRUMENTS = {"solo"}
# Performer names that are groups even when MusicBrainz gives no artist type.
SCORINGS: dict[str, str] = {}  # scoring of each work, set in main()
WORK_COLLECTION: dict[str, str] = {}
SNAPSHOT_BWVS: set[str] = set()  # the works of the snapshot being imported, set in main()
# Run 35: songs for one voice and continuo (the Schemelli songs, the Notebook songs). An orchestra or wind band
# credited with no singer and no choir plays a transcription (Stokowski's Komm, süßer Tod), and so does a
# performer with no credit at all who is not a choir (a jazz trumpeter, a pan flutist, a pianist's Notebook album).
SONG_SNAPSHOTS = {"schemelli", "songs-arias"}
# Run 36: the Canons and the later additions.
EXCLUDE_BY_SNAPSHOT["canons"] = {
    "d0fb31ee-46d0-4f95-8fa0-3c630fd49fe8": "Baby Bach's music-box track 'Goldberg Variations, Canons, BWV 988' is a canonic variation "
        "of BWV 988 among Variations 1, 4 and 30, not the fourteen canons BWV 1087 (checker)",
}
EXCLUDE_BY_SNAPSHOT["additions"] = {
    "07bf51e5-f43b-4354-83f5-3868b91992d6": "the Amen of Hengelbrock's 1998 Tilge, Höchster (same release and place, no year): "
        "folded into balthasar-neumann-ensemble-1998, which is completed by its override (checker)",
}
NO_JOIN_BY_SNAPSHOT["canons"] = {
    "895f2af5-8c10-47e5-820a-b531c616cdfa": "Gustav Leonhardt Edition (box, undated): the Leonhardt-Consort's BWV 1077 and Leonhardt's "
        "harpsichord canons are different recordings that only share the box (checker)",
}
OVERRIDE_BY_SNAPSHOT["canons"] = {
    "b3805a4a-16c3-4f8c-996a-ed46e268fd58": ({"performance_practice": "historical",
                                              "place": "Pfarrkirche Mariä Krönung, Oberried (the canons, 28 Sep 1999); Zentralsaal, Bamberg (BWV 1078, May 1999)"},
        "von der Goltz, Behringer and the other players are the Freiburger Barockorchester's period players (as their Musical "
        "Offering file, gottfried-von-der-goltz-1999). Hänssler CD 92.133 gives two sessions (bach-cantatas.com), which is why "
        "the Musical Offering file names the Zentralsaal"),
    "a3e312e9-793c-4e66-8e43-582e1b8ff74f": ({"performers": [{"name": "Marlboro Festival Orchestra", "role": "orchestra"},
                                              {"name": "Rudolf Serkin", "role": "piano"}],
                                              "performance_practice": "modern",
                                              "notes": "Marlboro Festival, 1976, arranged by Rudolf Serkin, with Marlboro players (Isidore Cohen, "
                                                       "Felix Galimir, Irene Serkin and others; bach-cantatas.com). Issued by Sony on Bach: "
                                                       "Orchestral Suites Nos. 2 & 3 with Casals's suites, which is why MusicBrainz credits Pau "
                                                       "Casals as conductor; he died in 1973 and the canons were found in 1974. No conductor is "
                                                       "named for the canons."},
        "the checker found the 1976 Marlboro recording of BWV 1087 (Sony; Wolff's notes); only the Casals credit is wrong"),
    "c026dca0-df8c-459b-9106-c46360ef19b9": ({"movements": ["1087:11", "1087:5", "1087:9", "1087:10", "1087:13"],
                                              "performance_practice": "modern"},
        "Anderson & Roe's The Art of Bach plays Nos. 12, 6, 10, 11 and 14 of BWV 1087 (the duo's track list), on modern pianos "
        "as their other files"),
    "5701f84e-ccce-4a3e-9115-82879fecd602": ({"performers": [{"name": "Bach Collegium Japan", "role": "ensemble"},
                                              {"name": "Masaaki Suzuki", "role": "harpsichord"}]},
        "鈴木雅明 is credited on the harpsichord; the role did not match the Latin name"),
    "2c414f04-3453-49b4-bcff-f4647f7dbc22": ({"performance_practice": "historical"},
        "the Palladian Ensemble (Thorby, Podger, Levine, Carter) plays period instruments; Linn CKD 036 has BWV 1087 as track 17"),
    "08684c4d-8a2d-4485-8f6d-a88a22fdb4e1": ({"performance_practice": "historical"},
        "Camerata Köln is a period-instrument group; BWV 1074 was printed in Telemann's Der getreue Music-Meister (1728)"),
    "aece2cef-f9ca-4691-bedf-ac21aaded74a": ({"performance_practice": "historical"},
        "Daniel Stepner and Music from Aston Magna (Centaur) play fortepiano, gamba and baroque flute"),
    "27fc2b54-8b1e-4611-ab5d-25c431096952": ({"performers": [{"name": "Glen Wilson", "role": "harpsichord"},
                                              {"name": "Jan-Piet Knijff", "role": "harpsichord"}]},
        "Wilson and Knijff on two harpsichords (Teldec, 1990; bach-cantatas.com)"),
}
OVERRIDE_BY_SNAPSHOT["additions"] = {
    "38841cdb-4b6d-4c70-8f18-519847da9cc5": ({"performers": [{"name": "English Baroque Soloists", "role": "orchestra"},
                                              {"name": "Elin Manahan Thomas", "role": "soprano"},
                                              {"name": "John Eliot Gardiner", "role": "conductor"}],
                                              "notes": None},
        "Gardiner's 2005 first recording of Alles mit Gott (SDG, a release of its own): the release credits leak Suzuki in as a "
        "conductor, which also made the orchestra a 'conductor'"),
    "bc847932-96ed-4261-b818-91cf971a04f5": ({"arrangement": False, "performance_practice": "historical"},
        "American Bach Soloists' Transcriptions of Italian Music are Bach's own transcriptions; BWV 1083 is itself one "
        "(of Pergolesi's Stabat Mater), so the word in the title does not make an arrangement. ABS is a period group"),
    "7a8259b4-5747-410a-9823-e607815f3522": ({"performers": [{"name": "Ars Antiqua Austria", "role": "orchestra"},
                                              {"name": "St. Florianer Sängerknaben", "role": "choir"},
                                              {"name": "Gunar Letzbor", "role": "conductor"},
                                              {"name": "Siegfried Ertelthalner", "role": "treble"},
                                              {"name": "Michael Moucka", "role": "alto"},
                                              {"name": "Martin Sturm", "role": "alto"},
                                              {"name": "Franz Farnberger", "role": "chorus master"}]},
        "the choir was credited twice (with and without 'St.'); Farnberger directs the St. Florian boys"),
    "886bfd3d-d283-4bfa-9eff-d2a56a0094e9": ({"performers": [{"name": "Rundfunkchor Berlin", "role": "choir"},
                                              {"name": "Robin Gritton", "role": "conductor"},
                                              {"name": "Sigurd Brauns", "role": "organ"},
                                              {"name": "Katharina Maechler", "role": "cello"},
                                              {"name": "Laszlo Tamas", "role": "violone"}]},
        "the Rundfunkchor Berlin is a choir; MusicBrainz credits it as the orchestra"),
    "ee29e967-4239-491f-a3f4-7f1043ab9e30": ({"performers": [{"name": "Bach‐Collegium Stuttgart", "role": "orchestra"},
                                              {"name": "Gächinger Kantorei Stuttgart", "role": "choir"},
                                              {"name": "Helmuth Rilling", "role": "conductor"},
                                              {"name": "Christiane Oelze", "role": "soprano"},
                                              {"name": "Birgit Remmert", "role": "alto"},
                                              {"name": "Thomas Quasthoff", "role": "bass"}]},
        "Rilling's A Book of Chorale-Settings: the soloists' voices and the choir are left out of the artist credit"),
    "00ff15f1-3b91-46d4-80b0-bc7731638e33": ({"performers": [{"name": "Gächinger Kantorei Stuttgart", "role": "choir"},
                                              {"name": "Helmuth Rilling", "role": "conductor"},
                                              {"name": "Gerhard Gnann", "role": "organ"}]},
        "Gnann is the organist of Rilling's A Book of Chorale-Settings (as in run 34)"),
    "284ca2f4-3adf-445f-a7dc-08416e475ebd": ({"movements": [f"1083:{i}" for i in range(14)], "years": [2015], "released": None,
                                              "notes": "BCJ's Alles mit Gott BWV 1127 (2005, Carolyn Sampson) is on Cantatas vol. 30 "
                                                       "(BIS-SACD-1471), not on this disc; MusicBrainz joins the two by performer. "
                                                       "It has its own hand-made file, bach-collegium-japan-2005-9."},
        "BIS-2181 Secular Cantatas vol. 6 (Trauerode) holds BWV 198, 53 and 1083, recorded in February 2015; not 1127 (checker)"),
    "d9a57821-f2a5-4fa5-9b2f-37b330bb4748": ({"movements": [f"1083:{i}" for i in range(14)]},
        "the Amen of the same performance is a separate undated row on the release (excluded above): the motet is complete"),
    "4aab51bb-88f8-4ab2-9561-ce42e0857f64": ({"performance_practice": "historical"},
        "The Bach Sinfonia (Daniel Abraham, Washington) is a period-instrument orchestra"),
    "ec227700-5d4a-49e4-92e9-fa857169497b": ({"performers": [{"name": "Le Banquet Céleste", "role": "ensemble"},
                                              {"name": "Damien Guillon", "role": "countertenor"},
                                              {"name": "Céline Scheen", "role": "soprano"}]},
        "Guillon directs from the alto part (countertenor)"),
    "0f302fbd-718e-4abb-ba3c-1acf2a240522": ({"performers": [{"name": "St Salvator’s Chapel Choir", "role": "choir"},
                                              {"name": "Ars Eloquentiae", "role": "orchestra"},
                                              {"name": "Fitzwilliam String Quartet", "role": "string quartet"},
                                              {"name": "Tom Wilkinson", "role": "conductor"}]},
        "the Fitzwilliam String Quartet is a quartet, not an orchestra"),
}

# Run 36: snapshots collected in a mode that does not fit their works. The later additions (BWV 1081-1083, 1088,
# 1089, 1122-1127) are all vocal (a Credo intonation, a Magnificat movement, the Pergolesi motet, an arioso, chorales
# and an aria), but the plan gave the collection the "open" mode of the canons, whose rules file every choir as an
# arrangement. They are read with the vocal rules.
MODE_BY_SNAPSHOT = {"additions": "vocal"}
SONG_MODE: list[bool] = [False]  # set in main()
# Run 35 (checker): a modern orchestra with a singer plays an orchestration of a song too; Rilling's Bach-Collegium is
# credited from the album on his Schemelli discs and plays the continuo, as the period groups do.
SONG_CONTINUO_GROUPS = re.compile(r"bach.collegium stuttgart", re.I)
SINGING_ROLES = re.compile(r"soprano|alto|tenor|bass(?!oon)|baritone|counter|treble|voice|vocal|choir|chorus|mezzo|contralto", re.I)
GROUP_NAME = re.compile(r"\bensemble\b|orchest|consort|collegium|camerata|soloists|sinfonia", re.I)
# Release titles that mean an arrangement (film and game soundtracks, lessons, nursery and relaxation albums).
ARRANGED_RELEASES = re.compile(r"soundtrack|learn to play|nursery|lullab|\bbaby\b|babies|bossa|switched.on|"
                               r"\bspa\b|for sleep|relaxation|relaxing|meditation|stress relief|healing|tune your brain|lifescapes|suzuki|dangerous liaisons|פסקול|motion picture|movies go baroque|bach minimaliste|"
                               r"concertos? for recorder|bachbusters|remix|l.alphabet des grands musiciens|production music|bedtime|majors for minors|f.r inl.rning|classical background|orchestral excerpts|sing & moovie|サウンドトラック|inspector morse|fireplace", re.I)

# Open-score works (mode "open", the Art of Fugue): keyboards, strings, viols and orchestra are native (plan note);
# winds, brass, saxophones, recorders, guitars and crossover groups play it arranged. Credits, then group names.
OPEN_ARRANGED = re.compile(r"recorder|blockfl|brass|trumpet|trombone|saxophon|guitar|accordion", re.I)
OPEN_ARRANGED_NAMES = re.compile(r"(?<!hanover )\bband\b|recorder|blockfl|quinta essentia|cellisten|laibach", re.I)

# Keyboard works: a release title that names the instrument, for a lone performer with no instrument credit.
KEYBOARD_RELEASE = re.compile(r"\b(harpsichord|cembalo|piano)\b|pour (clavecin)", re.I)
INSTRUMENTS_EXTRA = {"clavecin": "harpsichord"}

# Lute works (mode "lute"): instruments of the lute family credited under their own names are filed as the lute,
# with the credit kept in the notes (decided with guitar, 28 Oct 2026: the lute works are played on many plucked
# instruments). Other credits (often the album's) make an arrangement only when they are not native and not a
# keyboard: a double bass, percussion or fiddle with the guitar.
LUTE_FAMILY = re.compile(r"theorbo|archlute|arciliuto|baroque lute|\bliuto\b(?! forte)|chitarrone", re.I)
# Lute works: a release title naming the guitar, for a lone performer with no instrument credit. Titles naming the
# lute often name the works ("Works for Lute" played on guitar), so they are not used.
GUITAR_RELEASE = re.compile(r"\bguitar|gitarre|guitare|guitarra|chitarra", re.I)
# Lute works: crossover names, beyond ARRANGED_NAMES (whose "guitar" words do not apply here).
LUTE_RELEASE = re.compile(r"\blute|\bluth|\blaute|la[uú]d\b|liuto", re.I)
LUTE_ARRANGED_NAMES = re.compile(r"acoustic alchemy", re.I)
# Trio sonatas (chamber mode, native ["ensemble"]): melody instruments the works' scoring does not name (oboes
# for the flutes of BWV 1039, a viola) mean an arrangement. Recorders count as flutes; continuo credits and the
# bassoon (a continuo instrument) are not checked.
# Trio sonatas: players known to play these on period instruments, for the ensemble's performance practice.
CHAMBER_PERIOD_PLAYERS = re.compile(r"reinhard goebel|jaap ter linden|hendrik bouman|harnoncourt|tachezi|^rebel$|"
                                    r"rare fruits council|shunske sato|van der velden|benjamin alard|leonhardt|kuijken|bylsma", re.I)
TRIO_MELODY = {"violin": "violin", "baroque-violin": "violin", "viola": "viola", "flute": "flute", "traverso": "flute",
               "recorder": "flute", "oboe": "oboe"}

class Flow(list):
    """A list written in YAML flow style: [a, b]."""


class FlowDict(dict):
    """A mapping written in YAML flow style: { a: 1 }."""


# Run 26: the Secular Cantatas (BWV 201-216; 210 and 216 from the 27 Nov 2026 collection).
EXCLUDE_BY_SNAPSHOT["secular-cantatas"] = {
    "2d521c23-0729-48a3-929b-cb776ab83e32": "Rademann's Weihnachtsoratorium: 'Jauchzet, frohlocket' (BWV 248 No. 1) linked to the chorus of BWV 214 it parodies",
    "3a21bfab-482c-4233-8438-fdbb443d4a86": "Classical Christmas (Universitätschor Leipzig, Pommer): 'Jauchzet, frohlocket' from the Christmas Oratorio linked to the chorus of BWV 214 it parodies",
}
_R26 = "the same performers and recording year on another issue of the disc (run 26)"
JOIN_BY_SNAPSHOT["secular-cantatas"] = {
    "e4555e90-ddb5-4b28-bd5c-8f6bac1a1be4": ("1112d187-42ce-499c-a674-1400c8b21a44", "Hogwood's Coffee and Peasant Cantatas (1986), the Peasant Cantata: " + _R26),
    "944957c0-48b1-449b-bfdc-11a67fb48ae9": ("fef7def6-d304-4f4b-a7be-8f77867c42dc", "Ameling and Marriner (1972), BWV 209 with their BWV 202: " + _R26),
    "5ac39cd1-673f-43fe-9066-8833c6fa6d8c": ("0332565f-b073-45b6-bed8-055892e42331", "Harnoncourt's Bauern- und Kaffee-Kantate (1967), the Peasant Cantata: " + _R26),
    "a220e546-4d24-44f1-980b-3223b06dd272": ("0332565f-b073-45b6-bed8-055892e42331", "Harnoncourt's 1967 Coffee Cantata on Bach 2000, credited to the Leonhardt-Consort (Leonhardt plays the harpsichord): " + _R26),
    "5a0a2206-d4d9-407a-8c5c-4fd21aa3eb47": ("20d2355b-be50-4e43-93f1-47ff4eed352c", "Harnoncourt's Hunting and Peasant Cantatas (1988), the choruses credited to the Arnold Schoenberg Chor: " + _R26),
    "79c6e6bd-ea68-4b36-88b9-3bb12281e37e": ("20d2355b-be50-4e43-93f1-47ff4eed352c", "Harnoncourt's 1988 Hunting and Peasant Cantatas reissued in 2008 (Blasi, Holl): " + _R26),
    "ca400645-182f-4a38-928d-c477d294bd7e": ("20d2355b-be50-4e43-93f1-47ff4eed352c", "Harnoncourt's 1988 Hunting and Peasant Cantatas reissued in 2008 (Blasi, Holl): " + _R26),
    "197c7854-f96a-43cc-aca9-a8155a9e85d0": ("4916fd47-2b40-45f1-9828-dddd1a863f43", "Harnoncourt's Aeolus (1983), the choruses credited to the Arnold Schoenberg Chor: " + _R26),
    "1aef80ac-8cf7-4384-b726-bb9374462853": ("c4e6f001-f3e8-4a26-99ce-98f4f1fac3ff", "Leonhardt's Philips disc of BWV 211 and 213 with the OAE (1994), the Coffee Cantata on another issue: " + _R26),
    "0eb646a8-4b59-479c-a161-f04c1d4737a9": ("c4e6f001-f3e8-4a26-99ce-98f4f1fac3ff", "Leonhardt's Philips disc of BWV 211 and 213 with the OAE (1994), Hercules auf dem Scheidewege: " + _R26),
    "bcd749f2-e8d3-411a-8f58-0d19b86eaa2f": ("6ec96821-ef8c-441c-bd50-a0f40d3634b1", "Argenta and Sonnerie's BWV 202 (1993) reissued on In the Nursery: Music for My Baby 2, the original recording, not an arrangement: " + _R26),
}
OVERRIDE_BY_SNAPSHOT["secular-cantatas"] = {
    "47a43f22-4230-45f6-af14-ef51a43ab9b7": ({"arrangement": True},
        "Bach für Kinder: Marko Simsa's children's programme with narration and song"),
    "55f65b74-9d24-4b2b-adf2-c1f0f0c9724c": ({"years": [], "notes": "MusicBrainz dates this recording 1967, before Musica Antiqua Köln was founded (1973); the real year is not known."},
        "Goebel's BWV 207 with Ex Tempore: the 1967 date in MusicBrainz is impossible, so the year is left for a contributor"),
}


_C26 = "(checker, run 26)"
EXCLUDE_BY_SNAPSHOT["secular-cantatas"].update({
    "dd9764cf-3c68-47ff-bc2c-51e97514ef4c": "Pommer's Die Bach-Trompete (1984): the Christmas Oratorio's opening chorus, on the same release, year and place as his BWV 248 tracks, linked to the chorus of BWV 214 it parodies " + _C26,
    "f5d3f835-4f2b-4b8f-a09e-b7675f9057f0": "Schiersteiner Kantorei on Klangraum: a lone opening chorus with an oratorio cast on a church-choir anthology, the Christmas Oratorio's 'Jauchzet, frohlocket' linked to BWV 214 " + _C26,
})
JOIN_BY_SNAPSHOT["secular-cantatas"].update({
    "88bece97-55ea-440c-a105-cc08cc48aa29": ("f2e16406-ccb0-49b1-b8f9-4b4b56a0c32b", "Rieu's Telefunken Cantatas BWV 206 & 208, the Hunting Cantata on a reissue " + _C26),
    "0f58a115-ec1a-4dc8-a6e8-3f2a0306e4dc": ("12d492c7-1933-4344-b565-466e91c4d74e", "Schreier's BWV 213 choruses on Die Grössten Chorwerke " + _C26),
    "c7629a2d-ae3a-470e-a66a-b0aff30a0731": ("e898be12-95d5-47cb-9618-bf600dd0bfeb", "Schreier's BWV 214 choruses on Die Grössten Chorwerke " + _C26),
    "eb06c831-1f39-4dac-bb3f-45400bd4301d": ("e445cc0e-2b16-4adb-98d1-8f77100df909", "Augér's 'Schafe können sicher weiden' from Schreier's Hunting Cantata (1976) on a compilation " + _C26),
    "4ef33d9d-3de4-4b3d-b6fd-dfe011720336": ("0c7c5642-b4b0-446d-90c8-65fe2177fc38", "Ewerhart's 1966 Wedding and Peasant Cantatas with Buckel and Ocker: one disc " + _C26),
    "cdd35aef-0e22-46de-aef5-58ecb0c0fed2": ("50d853bf-15b3-4537-879b-d73d77c0efd5", "Battle, Perlman and Nelson's DG Arias (1989-90): one album " + _C26),
    "eba0ed09-4929-44f2-b6f4-67bb7cd249b9": ("8b1a7137-923d-403a-8d29-f08280ae4e52", "Wunderlich's tenor numbers from Forster's 1961 Hunting Cantata on an EMI compilation " + _C26),
})
_BCJ26 = "Suzuki is credited twice, in Latin and Japanese script, and sometimes only as performer (as in runs 24-25) " + _C26
OVERRIDE_BY_SNAPSHOT["secular-cantatas"].update({
    "94c1e9fc-e8c1-4d8d-96c6-d9fc05bfa6f8": ({"performers": [{"name": "Bach Collegium Japan", "role": "ensemble"}, {"name": "Masaaki Suzuki", "role": "conductor"}, {"name": "Stephan Schreckenberger", "role": "performer"}, {"name": "Carolyn Sampson", "role": "performer"}, {"name": "Makoto Sakurada", "role": "tenor"}]}, _BCJ26),
    "6dd4c0cf-99f4-4746-8809-758666e56a64": ({"performers": [{"name": "Bach Collegium Japan", "role": "orchestra"}, {"name": "Bach Collegium Japan Chorus", "role": "choir"}, {"name": "Masaaki Suzuki", "role": "conductor"}, {"name": "Sophie Junker", "role": "soprano"}, {"name": "Makoto Sakurada", "role": "performer"}, {"name": "Roderick Williams", "role": "performer"}, {"name": "Joanne Lunn", "role": "performer"}]}, _BCJ26),
    "60c1a4aa-5a5e-47dd-a90f-aaeca334bac6": ({"performers": [{"name": "Bach Collegium Japan", "role": "ensemble"}, {"name": "Joanne Lunn", "role": "soprano"}, {"name": "Masaaki Suzuki", "role": "conductor"}]}, _BCJ26),
    "0bf7cf24-54d5-4d7d-9239-86111dd4fd08": ({"performers": [{"name": "Bach Collegium Japan", "role": "ensemble"}, {"name": "Masaaki Suzuki", "role": "conductor"}, {"name": "Roderick Williams", "role": "performer"}, {"name": "Joanne Lunn", "role": "performer"}, {"name": "Wolfram Lattke", "role": "performer"}, {"name": "Robin Blaze", "role": "performer"}]}, _BCJ26),
    "be29cb36-f498-4936-8d41-51f1d9702883": ({"performers": [{"name": "Bach Collegium Japan", "role": "orchestra"}, {"name": "Masaaki Suzuki", "role": "conductor"}, {"name": "Makoto Sakurada", "role": "performer"}, {"name": "Robin Blaze", "role": "performer"}, {"name": "Joanne Lunn", "role": "performer"}, {"name": "Dominik Wörner", "role": "performer"}]}, _BCJ26),
    "8bbca03e-c8aa-4b58-994f-91d40bbba7bc": ({"performers": [{"name": "Bach Collegium Japan", "role": "ensemble"}, {"name": "Masaaki Suzuki", "role": "conductor"}]}, _BCJ26),
    "6fb6019d-f0cb-4841-93f3-6c6c087a221c": ({"performers": [{"name": "Bach Collegium Japan", "role": "orchestra"}, {"name": "Masaaki Suzuki", "role": "conductor"}]}, _BCJ26),
    "75c24470-dc76-4e20-81a5-1ba40248d2fd": ({"performers": [{"name": "Bach Collegium Japan", "role": "ensemble"}, {"name": "Masaaki Suzuki", "role": "conductor"}]}, _BCJ26),
    "87e2225b-4eff-4014-97bf-b64196474f3e": ({"performers": [{"name": "Bach Collegium Japan", "role": "orchestra"}, {"name": "Carolyn Sampson", "role": "soprano"}, {"name": "Masaaki Suzuki", "role": "conductor"}]}, _BCJ26),
    "b7311a2c-7273-4232-a3b2-988ec93c53c1": ({"performers": [{"name": "Il Gardellino", "role": "orchestra"}, {"name": "Dominik Wörner", "role": "bass"}, {"name": "Ryo Terakado", "role": "conductor"}]}, 'Ryo Terakado is credited twice, in Latin and Japanese script' + " " + _C26),
    "6e0716b7-df47-4521-98cc-5dcefc45ae22": ({"performers": [{"name": "Collegium 1704", "role": "orchestra"}, {"name": "Martina Janková", "role": "soprano"}, {"name": "Václav Luks", "role": "conductor"}]}, 'Václav Luks is credited twice, once without accents' + " " + _C26),
    "60d8ca3c-0b00-4262-b23e-36d75d7fa714": ({"performers": [{"name": "Felix Prohaska", "role": "conductor"}, {"name": "Anny Felbermayer", "role": "soprano"}]}, "The Bach Guild is Vanguard's label, not an orchestra" + " " + _C26),
    "f2b597ba-982e-4a25-9370-c69c8f12210c": ({"performers": [{"name": "Orchester der Wiener Staatsoper", "role": "orchestra"}, {"name": "Anton Heiller", "role": "conductor"}]}, "The Bach Guild is Vanguard's label, not an orchestra" + " " + _C26),
    "df743fc0-1ee5-4712-9fdb-5c30c33af6e0": ({"performers": [{"name": "Koninklijk Concertgebouworkest", "role": "orchestra"}, {"name": "Elisabeth Schwarzkopf", "role": "soprano"}, {"name": "Otto Klemperer", "role": "conductor"}]}, "Klemperer's 1957 BWV 202 with Schwarzkopf: Ameling and Jochum come from other tracks of the box" + " " + _C26),
    "a6b6cc64-454f-4a24-823b-4ef78e44fd63": ({"performers": [{"name": "English Chamber Orchestra", "role": "orchestra"}, {"name": "Elly Ameling", "role": "soprano"}, {"name": "William Bennett", "role": "flute"}, {"name": "Raymond Leppard", "role": "conductor"}]}, "Ameling and Leppard's BWV 209 has no choir: London Voices and their director come from other tracks of the box" + " " + _C26),
    "d0ff41b3-4da8-4d34-9239-4c0b954e3e3f": ({"performers": [{"name": "Akademie für Alte Musik Berlin", "role": "orchestra"}, {"name": "René Jacobs", "role": "conductor"}, {"name": "Andreas Scholl", "role": "countertenor"}, {"name": "RIAS Kammerchor", "role": "choir"}]}, "Andreas Scholl is a countertenor, not a choir " + _C26),
    "3f46a9ae-235b-4772-a13f-7275e19ab3ba": ({"performers": [{"name": "Danielle de Niese", "role": "soprano"}, {"name": "The English Concert", "role": "orchestra"},
        {"name": "Harry Bicket", "role": "conductor"}], "performance_practice": "historical"},
        "Beauty of the Baroque was recorded with The English Concert under Harry Bicket; the row credits only the singer " + _C26),
    "98f9f54e-cd25-410f-b5b9-8d54ee875cef": ({"performers": [{"name": "Nina Dorliak", "role": "soprano"}, {"name": "Sviatoslav Richter", "role": "piano"}], "arrangement": True},
        "Dorliak sings the aria with Richter at the piano in place of the orchestra (as run 24's piano-accompanied arias) " + _C26),
    "f5e5dd6a-e47d-48fa-b805-c7fffc0b921e": ({"performers": [{"name": "Jean-Pierre Rampal", "role": "flute"}]},
        "Rampal plays the flute in the Sinfonia of BWV 209 " + _C26),
    "4d7ece10-7b78-44cc-b9dc-b22b796943b4": ({"arrangement": True},
        "The Plymouth Trio: a trio cannot play 'Sich üben im Lieben' in Bach's scoring (soprano, oboe, strings, continuo) " + _C26),
    "ac15b782-147c-4ee3-ba28-2cb89b98cfe5": ({"performance_practice": "historical"},
        "Rifkin's Bach Ensemble plays period instruments: his 1980 O holder Tag, collected on 27 Nov 2026 (run 26)"),
    "06b649f3-690e-4a64-a70d-6c9e09ceb349": ({"performance_practice": "historical"},
        "Rifkin's Bach Ensemble plays period instruments (the-bach-ensemble-1981 is filed historical) " + _C26),
    "a8658abe-57c6-4548-a7a8-31ed718201bb": ({"performance_practice": "historical"},
        "Amore traditore with Benjamin Alard at the harpsichord in his complete keyboard series " + _C26),
    "17b4e103-270d-471b-ba9e-d353935f9060": ({"notes": "Live recording. One track linked to the whole of BWV 214 on a sampler; it may be a Christmas Oratorio chorus ('Jauchzet, frohlocket') rather than this cantata. Not checked: flagged for a contributor."},
        "Koopman's live Melk track: possibly the Christmas Oratorio; flagged " + _C26),
    "5b82a625-db44-42d3-8ac4-22577df4132c": ({"notes": "'Schlafe, mein Liebster' shares its opening with the Christmas Oratorio's No. 19 ('… genieße der Ruh'); which of the two this track is has not been checked."},
        "Sabadus's arias album: possibly the Christmas Oratorio aria; flagged " + _C26),
    "68736a61-54bd-44f1-8e01-5a535b07107c": ({"notes": "'Schlafe, mein Liebster' shares its opening with the Christmas Oratorio's No. 19 ('… genieße der Ruh'); which of the two this track is has not been checked."},
        "Rydén's arias: possibly the Christmas Oratorio aria; flagged " + _C26),
    "c45a2566-8528-4e9b-aa3b-a55a8035b64c": ({"notes": "Linked to the whole work on a narrated programme, so probably a selection. The artist credit names Günter Kehr and the Mainz Chamber Orchestra, the track relationships Helmuth Rilling and the Bach-Collegium Stuttgart: which performance this is has not been checked."},
        "The Story of Bach in Words and Music: conflicting credits; flagged " + _C26),
    "03222585-6362-4949-b6a6-14c041edccea": ({"notes": "The artist credit of the BWV 209 track names Helmuth Rilling, its relationships Rudolf Ewerhart (with Helmut Steinkraus, flute); not checked."},
        "Ewerhart/Rilling credit conflict on BWV 209; flagged " + _C26),
})

# Run 27: the first part of the Church Cantatas (BWV 1–10, 12–49; BWV 50 was not found by the collector).
OVERRIDE_BY_SNAPSHOT["church-cantatas-1"] = {
    "f9458f38-0985-43b5-a452-dc497087d1ba": ({"arrangement": True},
        "Rainer Sauer's Sinfonia of BWV 29 on Re-Switched: Bach on the Phone, an electronic tribute album to Switched-On Bach (run 27)"),
    "3ed010bc-b7d0-4e74-b6eb-428c40d85638": ({"arrangement": True},
        "The Plymouth Trio: a trio cannot play the soprano aria of BWV 32 in Bach's scoring (as for BWV 202 in run 26)"),
}
EXCLUDE_BY_SNAPSHOT["church-cantatas-1"] = {
    "5705627b-791d-4d5d-b875-29551b45496c": "Koopman's Organ Works Vol. 2: the choir sings the plain chorale between organ settings, not a movement of BWV 5 or 36 (run 27, decided with Gonçalo)",
    "de74995b-fa7b-42eb-bfe3-6153b5d98719": "Koopman's Organ Works Vol. 2: the choir sings the plain chorale between organ settings, not a movement of BWV 5 or 36 (run 27, decided with Gonçalo)",
    "c0066954-503b-4dc3-8a97-ca2898f5549a": "Albrecht's Orgelmesse: the choir sings the plain chorale Aus tiefer Not, not the opening chorus of BWV 38 (run 27, decided with Gonçalo)",
    "fc164a4e-69f5-43b7-ae05-f2340af7981a": "Anna Magdalena Notebook album: the song O Ewigkeit, du Donnerwort BWV 513, not the chorale of BWV 20 (checker, run 27)",
    "98c341ff-b0c2-475a-bbb4-a7909c3be389": "Orgelbüchlein album: an organ chorale (BWV 612/644), not a movement of BWV 26 or 40 (checker, run 27)",
    "f862daa8-b2ac-44fd-8a49-a3e1de4240e4": "Orgelbüchlein album: an organ chorale (BWV 612/644), not a movement of BWV 26 or 40 (checker, run 27)",
    "3ccf5cb7-bb81-41f1-acb7-80d25abf3f52": "Stich-Randall, André and Ristenpart's Cantata BWV 51, mislinked to BWV 41 (checker, run 27)",
}
JOIN_BY_SNAPSHOT["church-cantatas-1"] = {
    "9e73393a-2686-4cd3-95b6-272ea20b911d": ("acb15a58-52a6-41c4-b144-51e02ddd9fc6", "Harnoncourt's BWV 20: the chorales credited to the choir (checker, run 27)"),
    "2a4073db-c63c-48a9-8675-88e808a8f47b": ("6f45b2d6-025c-44ac-aaa5-30929336e9da", "Harnoncourt's BWV 31: the choruses credited to the choir (checker, run 27)"),
    "af0c862c-ab4d-4537-baca-2a13d13a1cbd": ("6f45b2d6-025c-44ac-aaa5-30929336e9da", "Harnoncourt's BWV 31: the choruses credited to the choir (checker, run 27)"),
    "bcee7e8d-9007-4e1b-aab9-54ccb32d4abf": ("6f45b2d6-025c-44ac-aaa5-30929336e9da", "Harnoncourt's BWV 31 and 34 again, on Das Kantatenwerk Vol. 9 (checker, run 27)"),
    "c2e7b640-7e1a-446d-aa6f-b10bc6619f3c": ("6a1dedf5-3568-4fda-98e1-f83c189549b0", "Harnoncourt's BWV 31 and 34 again, on Das Kantatenwerk Vol. 9 (checker, run 27)"),
    "4dbd769c-705a-4fb1-9aac-09a4e88eebc2": ("8177d0fe-492f-460a-bcee-c1726667f7d8", "Leonhardt's BWV 32 and 33 credited to the choir (checker, run 27)"),
    "d6a2d9b1-4d08-4fb7-aa51-b525f8f2dadc": ("f5f61035-9f70-4c92-bba7-0f6d4619fd2d", "Leonhardt's BWV 32 and 33 credited to the choir (checker, run 27)"),
    "e0362109-a3d6-4cbb-b004-c8fc4a160f68": ("18ba8008-7be2-4249-9647-c3b3f5bdd2cf", "Leonhardt's BWV 7 with King's College Choir (Willcocks), same soloists (checker, run 27)"),
    "ca925446-e073-4da9-a0eb-05098cb695d4": ("7b6c1fc9-5c88-482d-a910-649e5846445b", "Leonhardt's 1995 BWV 34: the last movement credited to the choir (checker, run 27)"),
    "3f1b7642-c5bf-4a65-ac38-2858c3b783be": ("4b1f947c-2d9e-4e56-82dd-5a9429e21eb3", "Koopman's BWV 14 and 29: the choruses credited to the choir (checker, run 27)"),
    "9c445d72-44aa-4161-b38e-f35e5399bc06": ("27f10fb4-a143-4baf-b3cb-7fde148ab3a8", "Koopman's BWV 14 and 29: the choruses credited to the choir (checker, run 27)"),
    "097e7e6c-8a2e-4fac-9423-3270ee3b1ee4": ("3a1d6663-3d52-405d-a63d-5b049200820f", "Koopman's BWV 30: the choruses credited to the choir (checker, run 27)"),
    "162bd2b2-f8a9-4177-8f4c-6a46aacf74f3": ("c585bec1-7d31-49e8-a759-3d03225661d2", "Koopman's BWV 47: the choruses credited to the choir (checker, run 27)"),
    "b65c2bdc-2062-42e2-a303-ec02822ce4e3": ("ef9b18cb-5bab-485e-9d58-8901c41e64c5", "Koopman's BWV 9: the undated rest of the set (checker, run 27)"),
    "3080303d-5701-4521-a2d6-619e1491131a": ("76b85b9c-19e7-4091-82c3-7fd784155c7a", "Rilling's BWV 19: the choruses credited to the choir (checker, run 27)"),
    "d9a51a2d-c42b-429f-8d0e-c8aa013e5d43": ("eb701e62-16b6-4ffe-bd7d-cb6d4cf71419", "Rilling's BWV 32: movements I-V on their own row (checker, run 27)"),
    "a9e8e8c3-fa4e-437f-be9c-3f2658e0da00": ("598b2814-da8e-46b7-96b3-ecc7ef544b47", "Rilling's BWV 44: one movement on the same release dated 1973 in MusicBrainz (checker, run 27)"),
    "17393257-30a3-49e6-9dba-059dbedc1935": ("18732d3c-f427-4014-9c05-992ca57c47ad", "Rotzsch's BWV 26: the chorales credited to the choir (checker, run 27)"),
    "92ec618b-9940-4316-b158-fe94109af971": ("5d023071-8fc9-4a86-9871-246111a53b9c", "Rotzsch's BWV 36 again (Kantaten BWV 140, 61, 36), same soloists (checker, run 27)"),
    "886b1ebe-0140-4caf-8769-6299805cd019": ("5805f68a-62d8-4027-8142-becc1678c297", "Prohaska's BWV 4: the one movement missing from the 1951 set (checker, run 27)"),
    "96857b5f-11d4-4160-b6bc-62d8dc30b496": ("395413cb-c642-4fce-be70-3bb9adae1169", "Robert King's BWV 1 movements on a second compilation (checker, run 27)"),
}
OVERRIDE_BY_SNAPSHOT["church-cantatas-1"].update({
    "abbe2c71-1262-4587-9c08-3d3a31cab268": ({"arrangement": True}, "Tenebrae sing the chorales inside the Partita No. 2 and Chaconne for violin, in the Morimur manner (run 27, decided with Gonçalo)"),
    "0868975a-665d-40a8-8d7e-94d053f1228b": ({"arrangement": True}, "Bach Privat: house-music reductions with violin, cello and harpsichord in place of the orchestra (run 27, decided with Gonçalo)"),
    "e53c7646-d862-42ce-902f-a5f396ef16f6": ({"arrangement": True}, "Calmus Ensemble's Luther Collage: an a cappella collage, not Bach's setting (run 27, decided with Gonçalo)"),
    "76f4bbad-6a1d-4552-9455-679dbb2e6482": ({"arrangement": True}, "Café Zimmermann's Imaginary Music Book: the Sinfonia of BWV 29 rearranged for their ensemble (run 27, decided with Gonçalo)"),
    "56bd00dd-3458-467f-b850-9b327e159db3": ({"arrangement": False}, "Albrecht Mayer plays the Sinfonia of BWV 12 in Bach's scoring (oboe and strings), as on deutsche-kammersolisten-undated-3; only the album is of transcriptions (run 27, decided with Gonçalo)"),
    "311fb2b2-7975-40ed-a186-d00ff3c28458": ({"years": [2000]}, "Gardiner's Bach Cantata Pilgrimage was recorded in 2000; 2007 is the release (run 27, decided with Gonçalo)"),
    "528ac66a-1bf4-43b5-97dc-cc0bb5c7a599": ({'performance_practice': 'historical'}, "Rifkin's Bach Ensemble plays period instruments (as run 26) (checker, run 27)"),
    "f2d6a61f-45ef-412b-8fdf-1903384fcd34": ({'arrangement': True}, "Battle and Wynton Marsalis: a trumpet plays the oboe obbligato (checker, run 27)"),
    "531f9427-7459-4412-a152-021041293f1e": ({'performance_practice': 'historical'}, "The Sixteen's orchestra played period instruments on its 1990 Collins Bach recordings (checker, run 27)"),
    "041d626d-ca4d-4b62-8581-3a782933532d": ({'performers': [{'name': 'Mormon Tabernacle Choir', 'role': 'choir'}, {'name': 'Richard P. Condie', 'role': 'conductor'}]}, "the choir is credited as a conductor (checker, run 27)"),
    "199bbfcc-1703-4b64-a33f-447d4a4ea05f": ({'performers': [{'name': 'Thomanerchor Leipzig', 'role': 'choir'}, {'name': 'Philharmonie Leipzig', 'role': 'orchestra'}, {'name': 'Hans-Joachim Rotzsch', 'role': 'conductor'}, {'name': 'Peter Schreier', 'role': 'voice'}, {'name': 'Siegfried Lorenz', 'role': 'voice'}, {'name': 'Ortrun Wenkel', 'role': 'voice'}, {'name': 'Arleen Augér', 'role': 'voice'}]}, "the Thomanerchor is credited as an orchestra (checker, run 27)"),
    "d7a13739-31c1-4060-b661-40a90d089c0d": ({'performers': [{'name': 'Gaechinger Cantorey', 'role': 'choir'}, {'name': 'David Franke', 'role': 'organ'}, {'name': 'Hans-Christoph Rademann', 'role': 'conductor'}, {'name': 'Lenneke Ruiten', 'role': 'performer'}, {'name': 'Benedikt Kristjansson', 'role': 'performer'}, {'name': 'Peter Harvey', 'role': 'performer'}]}, "Gächinger Kantorei Stuttgart is the Gaechinger Cantorey's old name, not a second group (checker, run 27)"),
    "05e711ae-99bf-451c-888b-f7bead078c46": ({'performers': [{'name': 'Gaechinger Cantorey', 'role': 'choir'}, {'name': 'Hans-Christoph Rademann', 'role': 'conductor'}, {'name': 'Núria Rial', 'role': 'performer'}, {'name': 'Benedikt Kristjánsson', 'role': 'performer'}, {'name': 'Matthias Winckhler', 'role': 'performer'}]}, "Gächinger Kantorei Stuttgart is the Gaechinger Cantorey's old name, not a second group (checker, run 27)"),
    "a1088ff7-3fd1-4dc5-80cb-636df0bd2058": ({'performers': [{'name': 'Gaechinger Cantorey', 'role': 'choir'}, {'name': 'Hans-Christoph Rademann', 'role': 'conductor'}, {'name': 'Tobias Berndt', 'role': 'performer'}, {'name': 'Benedikt Kristjánsson', 'role': 'performer'}, {'name': 'Miriam Feuersinger', 'role': 'performer'}]}, "Gächinger Kantorei Stuttgart is the Gaechinger Cantorey's old name, not a second group (checker, run 27)"),
})



# Run 28: the second part of the Church Cantatas (BWV 51–99; BWV 100 was not found by the collector).
EXCLUDE_BY_SNAPSHOT["church-cantatas-2"] = {
    "013afdde-90ed-43d0-b99b-266c9fbdf3af": "Koopman's Organ Works Vol. 2: the choir sings the plain chorale between organ settings, not a movement of BWV 59, 62 or 93 (as run 27)",
    "31a3b8ec-b506-4f23-85f6-b2524a538fef": "Koopman's Organ Works Vol. 2: the choir sings the plain chorale between organ settings, not a movement of BWV 59, 62 or 93 (as run 27)",
    "9aea019a-5f42-4803-9541-a3697163ad2c": "Koopman's Organ Works Vol. 2: the choir sings the plain chorale between organ settings, not a movement of BWV 59, 62 or 93 (as run 27)",
    "774b7a98-189a-425f-b78e-9763b56b5cbc": "Orgelbüchlein album: an organ chorale, not the closing chorale of BWV 62 or 93 (as run 27)",
    "e3ff8349-d290-42e4-bd86-a7bd9bd53023": "Orgelbüchlein album: an organ chorale, not the closing chorale of BWV 62 or 93 (as run 27)",
    "df506913-d681-43b7-8aa8-97d22e6b41b6": "Spányi's organ disc (Dorian Toccata, Trio Sonata No. 4): an organ chorale on Nun komm, der Heiden Heiland, not the cantata BWV 62 (run 28)",
    "6bdc234f-f7e7-4606-89f1-7ff7ef929c83": "Żmijewski's Singing Lesson: the soundtrack of a video artwork, and its work links are doubtful (checker, run 28)",
    "e327f26a-b630-490e-882d-a9fce9df2a2c": "Żmijewski's Singing Lesson: the soundtrack of a video artwork, and its work links are doubtful (checker, run 28)",
    "c1e30c3f-d981-43a3-82b0-ccfa587f14e0": "Fischer-Dieskau and Ristenpart's 1951 BWV 82 recitative again in a DG box whose credits (piano, Fricsay) come from other tracks; the performance is filed from its own release (run 28, decided with Gonçalo)",
    "7334273a-0a74-4ea4-9acd-387ee1e2fd90": "The King's Singers sing Bach's four-part chorale on Ein feste Burg a cappella, not the opening chorus of BWV 80 (run 28, decided with Gonçalo)",
    "d605183b-7048-44e3-ab96-6d9f3961aa74": "Ultimate Piano: a lone author credit on a piano compilation, not a performance of BWV 97 (run 28, decided with Gonçalo)",
    "8ef03fc5-63f7-4786-86b2-d664593a4068": "Le Concert Français's Sinfonia on a trio-sonata album: the organ trio sonata BWV 528, not BWV 76 (run 28, decided with Gonçalo)",
    "f6ffdc4d-b176-4722-ba87-13335b695ccf": "Ein feste Burg compilation: a reissue of Rilling's Hänssler cantatas with credits mixed from other tracks (run 28, decided with Gonçalo)",
    "b899ca01-84b2-4867-8160-a0f9e35074e0": "Ein feste Burg compilation: a reissue of Rilling's Hänssler cantatas with credits mixed from other tracks (run 28, decided with Gonçalo)",
    "f427431c-9814-45c3-97cf-17a8b425ea83": "Ein feste Burg compilation: a reissue of Rilling's Hänssler cantatas with credits mixed from other tracks (run 28, decided with Gonçalo)",
}


OVERRIDE_BY_SNAPSHOT["church-cantatas-2"] = {
    "f0aad5bf-ef9e-48ae-8482-6fa30e34c6a8": ({"performance_practice": "historical"}, "Rifkin's Bach Ensemble plays period instruments (as runs 26 and 27)"),
    "1007e436-774a-43c8-8d72-e6299c60ef3f": ({"performance_practice": "historical", "performers": [{"name": "The Bach Ensemble", "role": "orchestra"}, {"name": "Jan Opalach", "role": "bass"}, {"name": "Joshua Rifkin", "role": "conductor"}]}, "Rifkin's Bach Ensemble plays period instruments (as runs 26 and 27); Helmuth Rilling is credited by mistake (run 28, decided with Gonçalo)"),
    "535af0ba-2bb7-45e9-9bed-3ae654b29fa0": ({"arrangement": True}, "Tord Gustavsen Trio: a jazz piano trio plays the chorale of BWV 56 (run 28)"),
    "91b9f092-b488-41c4-97cd-3deee28a6251": ({"arrangement": True}, "The Plymouth Trio: a trio cannot play the soprano aria of BWV 72 in Bach's scoring (as run 27)"),
    "f0f0db20-80e4-4aa0-b5ec-0058a3873233": ({"arrangement": True}, "The Royal Wind Music: a recorder consort plays the chorale of BWV 90 (run 28)"),
    "7578d849-a582-4833-8488-09234342d724": ({'performance_practice': 'historical'}, "Rifkin's Bach Ensemble plays period instruments (checker, run 28)"),
    "6846f049-2028-4fa6-8c2b-2c4e74270dfc": ({"performance_practice": "historical", "performers": [{"name": "The Bach Ensemble", "role": "orchestra"}, {"name": "Julianne Baird", "role": "soprano"}, {"name": "Joshua Rifkin", "role": "conductor"}]}, "Rifkin's Bach Ensemble plays period instruments; Helmuth Rilling is credited by mistake (run 28, decided with Gonçalo)"),
    "8c84c777-9110-41cb-996a-50274e117bc2": ({'performance_practice': 'historical'}, "Rifkin's Bach Ensemble plays period instruments (checker, run 28)"),
    "55dfb427-be89-41d2-8316-1ac4aa882cd5": ({'performance_practice': 'historical'}, "Rifkin's Bach Ensemble plays period instruments (checker, run 28)"),
    "9d459736-f2e4-4d7a-9eee-62be5cda3e83": ({'performance_practice': 'historical'}, "The Sixteen's orchestra played period instruments on its Lutheran Masses recordings (as run 27) (checker, run 28)"),
    "5b6445b1-f18a-472a-bec5-b56c25b11db5": ({'performance_practice': 'historical'}, "La Nuova Musica is a period-instrument ensemble (checker, run 28)"),
    "cace0b90-ae7c-44ad-ac2c-b12c0d3571e8": ({'performance_practice': 'historical'}, "The Bach Players are a period-instrument ensemble (checker, run 28)"),
    "8a1adefc-986f-4c3b-ba64-c0fc363b2bc0": ({'performance_practice': 'historical'}, "The Bach Players are a period-instrument ensemble (checker, run 28)"),
    "946a05e8-8acd-49a1-9510-5b44515d47cc": ({'performance_practice': 'historical'}, "Magdalena Consort is a period-instrument ensemble (checker, run 28)"),
    "552b5f04-22b8-4aaf-bb6c-595955ba40dc": ({'performance_practice': 'historical'}, "Tragicomedia is a period-instrument ensemble (checker, run 28)"),
    "ba5eaa1b-982e-4553-ace4-6fe289434ac6": ({'performance_practice': 'historical'}, "Young Bach Fellows of the Netherlands Bach Society play period instruments (checker, run 28)"),
    "98d62171-df0d-42d6-a55d-8993c29a56f1": ({"arrangement": True}, "Hamilton de Holanda: a bandolim duo (checker, run 28)"),
    "d6a5ddcc-67d2-47b4-8275-299e23ab6f15": ({"arrangement": True}, "Mönkemeyer's Broken Hearts: viola and strings in place of the singer (checker, run 28)"),
    "cde050af-6896-467f-84bb-7c3206322bf5": ({"performers": [{"name": "Thomanerchor Leipzig", "role": "choir"}, {"name": "Hans-Joachim Rotzsch", "role": "conductor"}, {"name": "Arleen Augér", "role": "voice"}, {"name": "Siegfried Lorenz", "role": "voice"}, {"name": "Peter Schreier", "role": "voice"}, {"name": "Ortrun Wenkel", "role": "voice"}]}, "the Thomanerchor is credited as an orchestra (as run 27) (checker, run 28)"),
    "25dbd801-5dc3-4890-9952-6b8983f0f36d": ({"arrangement": True}, "King's College's Ein feste Burg on Best Loved Hymns, with brass: a hymn arrangement (run 28, decided with Gonçalo)"),
    "39fc1816-a2c7-4a43-bcf4-ce638f01cb9e": ({"arrangement": True}, "Mormon Tabernacle Choir and Ormandy's Ein feste Burg: a hymn arrangement (run 28, decided with Gonçalo)"),
    "ff65d66d-bef0-4f81-af7e-afe36d242fc7": ({"arrangement": True}, "Wiener Sängerknaben and Domingo's Ein feste Burg on a pops album: a hymn arrangement (run 28, decided with Gonçalo)"),
    "9859784a-6491-4faa-bd28-50ba8e61c21e": ({"arrangement": True}, "Soundtrack of the film Schlafes Bruder, conducted by its composer (run 28, decided with Gonçalo)"),
    "37d4e58f-3263-421e-8dfd-7bd494b663ae": ({"arrangement": True}, "Lautten Compagney's Bacharkaden: Katschner's arrangements (as run 27's Calmus collage) (run 28, decided with Gonçalo)"),
    "d309cfac-6cc6-4c97-87b1-4063025463ed": ({"arrangement": True}, "Three instrumentalists play the soprano aria of BWV 68 without a singer (run 28, decided with Gonçalo)"),
    "4622becd-b73e-4369-ae44-fe1c9f3df353": ({"arrangement": True}, "Kathleen Battle's Grace: Sadin's arrangements (run 28, decided with Gonçalo)"),
    "09f05db4-6e1c-4637-a3da-8d73e2202d26": ({"performance_practice": "historical"}, "Brüggen's 1977 Seon recording is on period instruments (run 28, decided with Gonçalo)"),
    "24ef0f26-6f43-41db-b4ac-b9b0778e4320": ({"performance_practice": "historical"}, "Brüggen's 1977 Seon recording is on period instruments (run 28, decided with Gonçalo)"),
    "9fe5be8a-b88b-43cd-864d-d14771761e3f": ({"performance_practice": "historical"}, "Brüggen's 1977 Seon recording is on period instruments (run 28, decided with Gonçalo)"),
    "279aef4c-5d8f-40de-b4ea-662c59cddb23": ({"performance_practice": "historical"}, "Fiori Musicali Bremen (Thomas Albert) is a period-instrument ensemble (run 28, decided with Gonçalo)"),
    "c4928d00-b86a-46eb-a88d-f050aa7437ab": ({"performance_practice": "historical"}, "Armonico Consort plays period instruments (run 28, decided with Gonçalo)"),
    "1609a635-cfa6-4c63-8f60-eb33a2c248bc": ({"performance_practice": "historical"}, "Huelgas Ensemble sings with period instruments (run 28, decided with Gonçalo)"),
    "b9edca08-53cd-4624-9372-68eb08767e73": ({"performance_practice": "historical"}, "Huelgas Ensemble sings with period instruments (run 28, decided with Gonçalo)"),
    "17eb1964-72d2-42ba-aca5-bb82cce19f44": ({"performance_practice": "historical"}, "Van Mechelen's a nocte temporis plays period instruments (Besson, traverso) (run 28, decided with Gonçalo)"),
    "24ce4803-c598-430f-81f4-087d8c9952ee": ({"performance_practice": "historical"}, "Van Mechelen's a nocte temporis plays period instruments (Besson, traverso) (run 28, decided with Gonçalo)"),
    "3c7fd5e9-2cea-4b7f-951a-d40978a1c638": ({"performance_practice": "historical"}, "Van Mechelen's a nocte temporis plays period instruments (Besson, traverso) (run 28, decided with Gonçalo)"),
    "d40d5f67-3112-4d50-b2f5-0a2b9a3ce38a": ({"performance_practice": "historical"}, "Van Mechelen's a nocte temporis plays period instruments (Besson, traverso) (run 28, decided with Gonçalo)"),
    "379d916b-d8bb-419d-9f2f-bc5b48140cec": ({"performance_practice": "historical"}, "Lorraine Hunt with McGegan's period players (run 28, decided with Gonçalo)"),
    "5f3e99ab-47a3-4f5c-9ff2-e71c03b9516d": ({"notes": "Linked to the whole work on a narrated programme, so probably a selection. The artist credit names Günter Kehr and the Mainz Chamber Orchestra, the track relationships Helmuth Rilling and the Bach-Collegium Stuttgart: which performance this is has not been checked."}, "The Story of Bach in Words and Music: conflicting credits, as run 26 (run 28, decided with Gonçalo)"),
}


OVERRIDE_BY_SNAPSHOT["church-cantatas-1"].update({
    "0ff983dc-1628-491c-a399-009e8f0ba428": ({"performance_practice": "unknown"}, "Nicol Matt's Brilliant chorales: the Freiburger Barockorchester credit is the album's (as run 25; set in run 29, decided with Gonçalo)"),
    "1a085197-9e8a-44b9-b7f6-2d25a6045d20": ({"performance_practice": "unknown"}, "Nicol Matt's Brilliant chorales: the Freiburger Barockorchester credit is the album's (as run 25; set in run 29, decided with Gonçalo)"),
})
OVERRIDE_BY_SNAPSHOT["church-cantatas-2"].update({
    "3cd8e56a-f820-4f0b-8124-daabd05c95ec": ({"performance_practice": "unknown"}, "Nicol Matt's Brilliant chorales: the Freiburger Barockorchester credit is the album's (as run 25; set in run 29, decided with Gonçalo)"),
    "30f1790a-ecf1-451d-afc9-06f64a056e5f": ({"performance_practice": "unknown"}, "Nicol Matt's Brilliant chorales: the Freiburger Barockorchester credit is the album's (as run 25; set in run 29, decided with Gonçalo)"),
})
JOIN_BY_SNAPSHOT["church-cantatas-2"] = {
    "f0aad5bf-ef9e-48ae-8482-6fa30e34c6a8": ("8c84c777-9110-41cb-996a-50274e117bc2", "Rifkin's BWV 78: movement V on a compilation (checker, run 28)"),
    "b4178be1-4d4d-4800-812f-950ebfd5e5e1": ("2b8a1101-58f8-42b9-ae93-ea4f091bceb7", "Koopman's BWV 88: the closing chorale (checker, run 28)"),
    "56a5678b-a897-4b1d-b874-eae89e6311fb": ("2e2d8588-5198-480c-809c-5cdcc994d2b5", "Koopman's BWV 72: the choruses (checker, run 28)"),
    "9198e119-6b0b-4fef-9450-31b53621d05c": ("02fa9f59-e99a-4b09-a0b9-e4cfbdf8a9d1", "Koopman's BWV 52: the closing chorale (checker, run 28)"),
    "ead201c1-29e9-4d04-8cb4-b2fd3e427f99": ("9345c466-0146-42c3-a4f8-98eba93ead04", "Koopman's BWV 80: the choruses (checker, run 28)"),
    "f767c6ad-0e83-40d5-b318-6a97ac547081": ("4381a087-3f9c-49ea-9c98-50f71481a863", "Koopman's BWV 98: the opening chorus (checker, run 28)"),
    "0aa3c92c-0a42-45bc-9268-ee0682e17d8f": ("2130cc1d-0b5f-4340-95f0-1932cdef01db", "Koopman's BWV 71 again on Bach und ich (checker, run 28)"),
    "eb768df3-c3df-4760-a531-a3c294ceb3f3": ("fb399a4b-2df9-4c6f-b491-bfccc5b46fbe", "Harnoncourt's BWV 57 again on Christmas Cantatas (checker, run 28)"),
    "210ff22a-43c1-4f79-af69-bf48ddd67d39": ("33e2f656-a95a-474b-b157-35548b475dc5", "Harnoncourt's BWV 63 again on Christmas Cantatas (checker, run 28)"),
    "6dc5f78c-fded-45a9-97b8-a98ed9157c74": ("6fc12cc7-b825-445b-b673-c21ae0cefbf8", "Harnoncourt's BWV 64 again on Christmas Cantatas (checker, run 28)"),
    "e727d422-2fc6-497b-bbf8-08458715246f": ("d49e4d2d-4bc5-40f6-ad58-08b18d81297a", "Harnoncourt's BWV 80: the choruses credited to the Tölzer Knabenchor (checker, run 28)"),
    "e3d946b5-562a-45f3-80ab-3ee76576bb59": ("100f41ab-fb6b-43ba-8aad-6cf034e99f0b", "Gönnenwein's BWV 80 again (checker, run 28)"),
    "fee72167-763f-496c-94f3-0755b7cc83c9": ("a5e94c39-ea56-4448-8823-fe1f995d7439", "Kurt Thomas's BWV 71 again (checker, run 28)"),
    "6ecf16c3-ed62-45b2-a938-6b11093adfdd": ("d172a8a1-0330-4e17-90a1-44242cfa9e4a", "Rotzsch's BWV 61 again (Kantaten BWV 140, 61, 36, as run 27) (checker, run 28)"),
    "c2c6c6a9-42c5-445f-b923-ddacbd8045b0": ("2e8895cc-c1c1-47a6-9d33-de5a81e17dc3", "Rotzsch's BWV 80 again (checker, run 28)"),
    "d335e4e9-2247-492a-97aa-e803d0046f11": ("2e8895cc-c1c1-47a6-9d33-de5a81e17dc3", "Rotzsch's BWV 80 again (checker, run 28)"),
    "b9245bb9-cb40-4447-8d00-c9f4c8ba9987": ("556d0f6d-5f71-47bf-97e3-ae74a6d2ab22", "Somary's BWV 80 again (checker, run 28)"),
    "080f4b9b-7cfe-4fce-9c13-73745ef05e64": ("a07ee280-a995-430c-8ee4-7e7ed34874ff", "Deller and Leonhardt's BWV 54 again on Vanguard (checker, run 28)"),
    "8a7edb36-c5a3-4db8-a324-93b484f21857": ("0448351b-96c7-4181-8d26-9764eb9d63dd", "Vox Luminis's BWV 73: movement V credited to a soloist (checker, run 28)"),
    "290375f8-e84a-4d11-9a69-f66cf8234072": ("6d1c56f9-f69e-41e4-99ed-45c9393c7d33", "Gardiner and Kirkby's BWV 51 again (checker, run 28)"),
    "280bb119-13e8-4bc9-87c6-a073b0c1f4ab": ("9ff58b6d-f29b-4e2a-ba8c-4c46dca12bcb", "Rilling's BWV 80: same release and year (checker, run 28)"),
    "786ed252-83b1-49d9-9e34-0431c35b8a40": ("28593c0a-b2e1-4d5f-a94b-dfd0fe27123b", "Rilling's BWV 80: same release and year (checker, run 28)"),
    "d2fb6f35-059e-4f6c-aad3-a5dce7073595": ("16b01c8e-bc57-48a1-8154-1618eaa81afd", "Werner's BWV 98 again (checker, run 28)"),
    "79876b40-62d0-4b43-9037-977b4c6f960f": ("55e46479-c546-4365-b752-e40f0fa71864", "Gould and Oberlin's BWV 54 again on the Complete Bach Collection (run 28, decided with Gonçalo)"),
    "46990a44-28c5-4272-88ec-32d6043865d4": ("516e50b6-435a-4948-b170-d08cda58ba66", "Marian Anderson's 1946 recording with Robert Shaw again (run 28, decided with Gonçalo)"),
    "31eb2df4-fba6-4156-b143-5ed2148a8166": ("b68e69e9-3b03-442c-83ec-9498b8b06eb2", "Forster and Fischer-Dieskau's 1958 BWV 73 again (run 28, decided with Gonçalo)"),
    "09a74326-9ce6-42e7-bd73-e47df3631858": ("b4ef663f-4de6-4829-bd69-53d889d6778f", "Pommer and Frimmer's BWV 51 again (run 28, decided with Gonçalo)"),
    "277a7864-1114-4de7-8ba2-3413b9950fa6": ("ded88467-6208-4ebf-b317-6348462df65e", "Jürgens's 1967 recording again in the Teldec box (run 28, decided with Gonçalo)"),
    "b5058804-502c-40db-a77c-a8a7068aaa00": ("032aa678-a3de-4cf2-b2a5-24115039d65f", "Jürgens's 1969 recording again in the Teldec box (run 28, decided with Gonçalo)"),
    "63a88bf0-5957-4c95-afe1-fe7dae04ce13": ("89451643-a5c8-4a32-a53c-5aa3b8b0461d", "Werner's 1959 BWV 80: the choruses on another release (run 28, decided with Gonçalo)"),
    "d479706c-ca3d-48f1-abd9-d44230ac5ad4": ("10ad61de-3670-4d56-aca6-83bbf8f1cc2c", "Hotter's 1950 BWV 82 again (run 28, decided with Gonçalo)"),
    "28e8f63b-c60a-46b2-b185-0608f0f5adc2": ("6c39778d-464e-4552-853f-1565b942b032", "Richter's 1964 BWV 60 again (run 28, decided with Gonçalo)"),
}


# Run 29: the third part of the Church Cantatas (BWV 101–117, 119–150). BWV 101, 105, 106, 108 and 147 were not found
# by the collector; BWV 120 is left out (SKIP_WORKS_BY_SNAPSHOT) until it is collected again with the plan's pin.
OVERRIDE_BY_SNAPSHOT["church-cantatas-3"] = {
    "7e4597dd-40ed-4fb1-8d4c-7f0e496f5a76": ({"arrangement": True}, "Calmus Ensemble's Luther Collage: an a cappella collage, not Bach's setting (as run 27)"),
    "f52d4679-db3a-4dcb-b7dd-093c1191b098": ({"arrangement": True}, "Rainer Sauer on Re-Switched: Bach on the Phone, an electronic tribute album (as run 27)"),
    "0455e9aa-e016-4487-b13f-c06f9f7fab12": ({"arrangement": True}, "van Husen, Hünteler and Forg on Meine Seele hört im Sehen: instrumentalists without a singer (as run 28)"),
    "7c6236cd-6079-4fb9-b530-8051d3932e7d": ({"arrangement": True}, "Neymar Dias's Feels Bach: viola caipira arrangements (run 29)"),
    "e6acaa04-3fcc-4293-8a06-8a65ad876cd6": ({"arrangement": True}, "Steve Howe's Time: a rock guitarist's album (run 29)"),
    "e086c942-9c9e-41f7-b9f3-8f54ff8dc11e": ({"arrangement": True}, "Rita Ford Music Boxes: a music box (run 29)"),
    "5510dd0d-b780-4837-93e3-6aace2cce8db": ({"arrangement": True}, "Kaliopi and Edin Karamazov's Oblivion: a pop singer with lute (run 29)"),
    "bd033e85-2d34-4b90-8776-dad5c2d9deda": ({"performance_practice": "historical"}, "Rifkin's Bach Ensemble plays period instruments (as runs 26-28)"),
    "e4fc1ead-bfff-4281-b545-6d1073456cc6": ({"performance_practice": "historical"}, "Rifkin's Bach Ensemble plays period instruments (as runs 26-28)"),
    "354039ba-91c7-4d44-b408-5a4f0d75feac": ({"performers": [{"name": "Thomanerchor Leipzig", "role": "choir"}, {"name": "Hans-Joachim Rotzsch", "role": "conductor"}, {"name": "Siegfried Lorenz", "role": "voice"}, {"name": "Peter Schreier", "role": "voice"}, {"name": "Arleen Augér", "role": "voice"}, {"name": "Ortrun Wenkel", "role": "voice"}]}, "the Thomanerchor is credited as an orchestra (as runs 27-28)"),
}

EXCLUDE_BY_SNAPSHOT["church-cantatas-3"] = {
    "b4a34bdb-6a47-4eea-9cd4-e517f95b51f1": "Tragicomedia's Notenbüchlein für Anna Magdalena Bach: 'Wachet auf' sung with harp and lute, not the cantata (as in the Schübler snapshot) (run 29)",
    "05706925-cbd5-4e27-aa74-b43811994316": "Koopman's Organ Works Vol. 2: the choir sings the plain chorale between organ settings, not a movement of a cantata (as runs 27-28) (checker, run 29)",
    "b477bde4-58cd-4dce-a6d1-d9442b3ea89e": "Ein feste Burg compilation: a reissue of Rilling's Hänssler cantatas with credits mixed from other tracks (as run 28) (checker, run 29)",
    "2c276cba-c760-4f99-83bc-8f39ec1d1a0a": "solo organ Wachet auf on a Christmas compilation: the Schübler chorale BWV 645, not the cantata (checker, run 29)",
    "a66a25b7-54c1-4507-bb50-86b839463df7": "solo organ Wachet auf on The Baroque: the Schübler chorale BWV 645, not the cantata (checker, run 29)",
}
OVERRIDE_BY_SNAPSHOT["church-cantatas-3"].update({
    "5bf983a2-5960-4a5b-862e-864e73b184dc": ({'arrangement': True}, "Brüggen's chorale of BWV 128 transcribed for orchestra on a Mendelssohn disc (checker, run 29)"),
    "12b1e9f5-c443-4029-a59f-035b1c7e34ec": ({'arrangement': True}, "the opening chorus of BWV 140 played by orchestra alone (checker, run 29)"),
    "577d0fd3-8567-4e65-a5d3-61a32e6d1a52": ({'arrangement': True}, "the opening chorus of BWV 140 played by orchestra alone on Baroque Favourites (checker, run 29)"),
    "68d393ed-b759-484d-a1ce-d946d29677e7": ({'arrangement': True}, "the opening chorus of BWV 140 played by orchestra alone on a relaxation album (checker, run 29)"),
    "dc0053af-4b50-4bb2-9018-50c0bc6ac729": ({'arrangement': True}, "the chorale of BWV 140 played by orchestra alone on Classic Commercials (checker, run 29)"),
    "96be6cf1-c147-4161-b728-35847e47be1b": ({'arrangement': True}, "Tabernacle Choir and the Philadelphia Orchestra's Zion hört: a hymn arrangement (as their Ein feste Burg, run 28) (checker, run 29)"),
    "a20a0c1f-54e9-4c8c-977a-72fe39584f4d": ({'arrangement': True}, "Battle and Perlman: a violin replaces Bach's flute and violoncello piccolo (as Battle/Marsalis, run 27) (checker, run 29)"),
    "4f3e459d-56bd-48a1-afb6-a90492212650": ({'arrangement': True}, "Jochen Kowalski sings the opening chorus of BWV 133 solo on a Christmas album (checker, run 29)"),
    "4a51ec8b-af8b-4150-aab3-d163f04e9ed0": ({'performance_practice': 'historical'}, "Van Mechelen's a nocte temporis plays period instruments (as run 28) (checker, run 29)"),
    "051bed3f-c30a-400e-a501-5705f94969ab": ({'performance_practice': 'unknown'}, "Nicol Matt's Brilliant chorales: the Freiburger Barockorchester credit is the album's (as run 25) (checker, run 29)"),
    "2887eeb9-18c6-40ab-a614-042dbdf523c8": ({'performance_practice': 'unknown'}, "Nicol Matt's Brilliant chorales: the Freiburger Barockorchester credit is the album's (as run 25) (checker, run 29)"),
    "7982a042-2044-4947-a082-6cdd861d9a32": ({'performance_practice': 'historical', 'performers': [{'name': 'Leonhardt‐Consort', 'role': 'orchestra'}, {'name': 'Collegium Vocale Gent', 'role': 'choir'}, {'name': 'Knabenchor Hannover', 'role': 'choir'}, {'name': 'Gustav Leonhardt', 'role': 'conductor'}, {'name': 'Kurt Equiluz', 'role': 'tenor'}]}, "Leonhardt's BWV 127: the artist credit names Concentus Musicus and Harnoncourt by mistake (checker, run 29)"),
    "7ebeef32-746d-4173-b83e-106bbb42b9b7": ({'performers': [{'name': 'Bach‐Collegium Stuttgart', 'role': 'orchestra'}, {'name': 'Helmuth Rilling', 'role': 'conductor'}, {'name': 'Arleen Augér', 'role': 'soprano'}, {'name': 'Gächinger Kantorei Stuttgart', 'role': 'choir'}]}, "Arleen Augér is credited as a choir (checker, run 29)"),
    "752192b3-0143-474c-961f-c0939a8ec289": ({'performers': [{'name': 'Stuttgarter Kammerorchester', 'role': 'orchestra'}, {'name': 'Karl Münchinger', 'role': 'conductor'}, {'name': 'Gösta Winbergh', 'role': 'tenor'}, {'name': 'Stuttgarter Hymnus-Chorknaben', 'role': 'choir'}]}, "Gösta Winbergh is credited as a choir (checker, run 29)"),
    "6346fe59-c162-4b0c-9f54-08dca58d9100": ({'performers': [{'name': 'Gaechinger Cantorey', 'role': 'choir'}, {'name': 'David Franke', 'role': 'organ'}, {'name': 'Hans-Christoph Rademann', 'role': 'conductor'}, {'name': 'Anke Vondung', 'role': 'performer'}, {'name': 'Benedikt Kristjansson', 'role': 'performer'}, {'name': 'Peter Harvey', 'role': 'performer'}, {'name': 'Lenneke Ruiten', 'role': 'performer'}]}, "Gächinger Kantorei Stuttgart is the Gaechinger Cantorey's old name, not a second group (as run 27) (checker, run 29)"),
    "63e4c637-7cd2-4a5e-977f-8aac8594d83e": ({'performers': [{'name': 'Gaechinger Cantorey', 'role': 'choir'}, {'name': 'Hans-Christoph Rademann', 'role': 'conductor'}, {'name': 'Alex Potter', 'role': 'performer'}, {'name': 'Daniel Johannsen', 'role': 'performer'}, {'name': 'Miriam Feuersinger', 'role': 'performer'}]}, "Gächinger Kantorei Stuttgart is the Gaechinger Cantorey's old name, not a second group (as run 27) (checker, run 29)"),
    "19250b4a-48c8-4baa-af00-1416fcac3d48": ({'performers': [{'name': 'American Bach Soloists', 'role': 'orchestra'}, {'name': 'Jeffrey Thomas', 'role': 'conductor'}, {'name': 'Julianne Baird', 'role': 'soprano'}, {'name': 'Drew Minter', 'role': 'countertenor'}, {'name': 'Benjamin Butterfield', 'role': 'tenor'}, {'name': 'James Weaver', 'role': 'bass'}]}, "American Bach Soloists credited as other instruments (checker, run 29)"),
    "22f2f5cc-fa06-4521-865c-df4abdf29a8c": ({'performers': [{'name': 'Netherlands Bach Society', 'role': 'ensemble'}, {'name': 'Jos van Veldhoven', 'role': 'conductor'}, {'name': 'Stephan MacLeod', 'role': 'performer'}, {'name': 'William Towers', 'role': 'performer'}, {'name': 'Charles Daniels', 'role': 'performer'}, {'name': 'Dorothee Mields', 'role': 'performer'}]}, "the Netherlands Bach Society is listed twice, under its Dutch name too (checker, run 29)"),
})
OVERRIDE_BY_SNAPSHOT["church-cantatas-3"].update({
    "61a0515b-00e5-473d-9a89-570f2835646d": ({"released": 2006}, "the joined choruses' row carries the Vol. 8 release date (1999) of its shared recording (run 29)"),
    "2199ef4c-9297-454d-806e-a5f25ec86abd": ({"arrangement": True}, "Lautten Compagney's Redemption: Katschner's arrangements, the BWV 135 chorale on cornett and trombones without singers (as Bacharkaden, run 28) (run 29, decided with Gonçalo)"),
    "e04e08ab-b982-491e-9cf7-ecf6098df95a": ({"notes": "The opening chorus of BWV 133 on Stutzmann's Une cantate imaginaire, with no choir credited: possibly an instrumental version. Not checked."}, "run 29, decided with Gonçalo"),
    "aa8d8089-dbea-4dc8-81fc-3800c6f25175": ({"notes": "MusicBrainz dates this Rotzsch recording 1964 and 1989; Rotzsch became Thomaskantor in 1972, so 1964 is doubtful. Not checked."}, "run 29, decided with Gonçalo"),
})
JOIN_BY_SNAPSHOT["church-cantatas-3"] = {
    "8f571d8d-1623-439f-ac06-42f3154e27e7": ("61a0515b-00e5-473d-9a89-570f2835646d", "Koopman's BWV 140 choruses (I, IV, VII) into the rest of his BWV 140; see SHARED_RECORDING_BY_SNAPSHOT (run 29, decided with Gonçalo)"),
    "66bd4b26-8b7e-4f02-bb5a-94ff529aa1e2": ("9ef3d259-f315-4fe6-adde-74ca4b3fa436", "Rilling's BWV 113: movement VII on the same release, dated 1981 (run 29, decided with Gonçalo)"),
    "ddcf656f-83cf-440a-97ee-4260717552b9": ("9435ba06-4268-4ee2-8b4c-1e0eda294408", "Rilling's BWV 114: movements V and VII on the same release, dated 1981 (run 29, decided with Gonçalo)"),
    "fb3a6de4-df31-40a3-bdb6-f2488840d44a": ("03ddea9b-ced4-4a07-8d01-d216ddf170f6", "Rilling's BWV 109: movements IV-VI on the same release, dated 1981 (as Rilling's BWV 44 in run 27) (run 29, decided with Gonçalo)"),
    "4b1cb8dd-dfc2-4844-a8f5-6364ff84fbb6": ("f7ce173c-a3b1-4ac5-b25d-5d8864949f53", "Harnoncourt and Equiluz's BWV 140 opening chorus again on a compilation (run 29, decided with Gonçalo)"),
    "3e57211c-aa79-4a82-9640-72df4466557f": ("c4c82813-b1b5-4dbb-a531-37a77fcdb52b", "Richter and Schreier's 1978 BWV 140 chorale again on a compilation (run 29, decided with Gonçalo)"),
    "ca7d5a0b-8429-4fb9-bec5-c456c6207861": ("7bbdf9a2-d758-401b-973d-bc8681b66319", "Titov's BWV 122 opening chorus reissued in 2024 (run 29, decided with Gonçalo)"),
    "7307478e-eddc-4ec3-8ee0-b3cee7bf8ed5": ("4870777d-21b4-4d8d-9ced-4eb732791ed7", "Harnoncourt's BWV 131: the choruses credited to the Tölzer Knabenchor (checker, run 29)"),
    "a2909f60-b875-4e54-809b-66d32d873aa0": ("4870777d-21b4-4d8d-9ced-4eb732791ed7", "Harnoncourt's BWV 130: the choruses credited to the Tölzer Knabenchor (checker, run 29)"),
    "002a5b8d-3499-4278-a16a-a1330a8ebc50": ("0b5ea834-e025-4b93-afb8-e2188734c5fc", "Harnoncourt's BWV 137: the choruses credited to the Tölzer Knabenchor (checker, run 29)"),
    "024fd1e4-ef11-4ad9-bea5-08b56f71c914": ("c2bd2721-a1d8-4d83-b894-dfee2cd402ef", "Koopman's BWV 143 (Vol. 21): the choruses (checker, run 29)"),
    "3e8ad597-a120-4b1a-9c63-19c935769b63": ("c2bd2721-a1d8-4d83-b894-dfee2cd402ef", "Koopman's BWV 143 (Vol. 21): movement IV undated (checker, run 29)"),
    "5441210e-67bb-4c55-a0e3-1866c4168d8f": ("0e7584bf-b118-47ae-916a-9db3d3954156", "Koopman's BWV 112 and 149 (Vol. 20): the choruses (checker, run 29)"),
    "75d1b008-7bc6-4407-8d7f-78eaa0fd9fc7": ("18e4e3bb-9571-4d45-b0b9-98d25b5fd74f", "Koopman's BWV 117 (Vol. 19): the choruses (checker, run 29)"),
    "61aa0077-e4d8-4066-bb16-e6d88b2efdc0": ("10faf6d2-48b5-48d1-b0ab-331253dee7f4", "Rilling's BWV 124: movement IV on the same release, undated (checker, run 29)"),
    "f7873788-2f68-409c-9cdb-d6f6e446bd9e": ("47ff2e53-729e-46b7-b1b7-0ed95e7e5d91", "Rilling's BWV 143: the same release, undated (checker, run 29)"),
    "d2a2203d-84b3-4d96-b14b-3c4449b79f2a": ("4a517bac-8058-4dbb-afe8-a86a3eb49b55", "Rilling's BWV 140 on Die Bach-Kantate Vol. 6: the arias and recitatives (checker, run 29)"),
    "3709ff00-2c84-41a5-b581-93cdb56a62bb": ("e1007db4-f7c5-40aa-8d2a-2372dc52a33b", "Cleobury's 1999-2000 BWV 140: the opening chorus on a compilation (checker, run 29)"),
    "dbeafc62-4d50-41a1-893a-355e9601a070": ("b14676f4-7bc9-451d-9973-5f9fe08d4efa", "the same release and conductor, dated 1983 and 1984 (checker, run 29)"),
    "7b0e75e9-92a4-42e7-8796-a7c86d1cdd4e": ("20251652-b94a-45e6-8900-f55a7ec100f4", "Marian Anderson's 1946 BWV 112 aria with Robert Shaw (as run 28) (checker, run 29)"),
    "c4300957-8dea-40f2-9d7d-b2dacb9c3e73": ("318d0bf9-5340-46b0-b1ef-ae13eeae15ff", "Richter's BWV 148 again on Kantaten Vol. 4 (checker, run 29)"),
    "edd0e179-82f4-4a21-badb-5c482bb91eaf": ("a8190986-42e4-4ff7-930f-0e8217b54993", "Rotzsch's BWV 143: movements I-II (checker, run 29)"),
    "f0a57ada-5ff5-49af-b7e1-4cb4fa9c99b3": ("a8190986-42e4-4ff7-930f-0e8217b54993", "Rotzsch's BWV 143: movement VII (the choir credited as Thomaner Kreuzchor) (checker, run 29)"),
}


# Run 30: church-cantatas-3 collected again (BWV 101, 105, 106, 108, 120.1 and 147 added) and the fourth part (BWV 151–200, 217–222).
OVERRIDE_BY_SNAPSHOT["church-cantatas-3"].update({
    "03cbc35b-bad3-4d64-ac04-1258b297e2d9": ({"arrangement": True}, "Artur Żmijewski's Singing Lesson: a video artwork sung by a deaf choir (run 30)"),
    "4bbe9c30-6505-4d73-bad0-a59a053cdb02": ({"arrangement": True}, "Bolt's Harmony Leech: a crossover album (run 30)"),
    "965dfacf-d532-453d-be88-c3129e4d98d0": ({"arrangement": True}, "Choro das 3's Merry Christmas: a Brazilian choro group (run 30)"),
    "67ed0ff5-4c7c-47e1-8580-9422ac5c79fa": ({"arrangement": True}, "Dan Schwartz's Classical Guitar: 'Tis the Season: solo guitar (run 30)"),
    "e46e2d98-ebe1-4da9-9073-b3d320bd9018": ({"arrangement": True}, "Egbert Juffer and Hugo van Neck on Golden Christmas Classics: a Christmas instrumental (run 30)"),
    "42c31159-a76b-446f-b2bb-818dbb4524fb": ({"arrangement": True}, "Knut Reiersrud Band's Heat: a blues band (run 30)"),
    "0ada9606-758a-4a13-97d4-1e8544b04d12": ({"arrangement": True}, "Michele Nobler's Twilight: a solo crossover album (run 30)"),
    "ce316563-bbf8-4dca-8064-335132eb168f": ({"arrangement": True}, "Reginald Dixon at the Blackpool Wurlitzer (run 30)"),
    "dde070df-ba65-49ae-a944-3a588bfb7a74": ({"arrangement": True}, "Reginaldo Frazatto's As mais belas melodias de Natal: Christmas instrumentals (run 30)"),
    "4071b232-d72f-426c-b005-e9a5f10c2415": ({"arrangement": True}, "Richard Clayderman's A Romantic Christmas: easy-listening piano (run 30)"),
    "9859ba5c-29c4-4bac-9972-5ff5aea346ab": ({"arrangement": True}, "S.E.N.S.'s Asunaro Hakusho: a TV drama soundtrack (run 30)"),
    "bf642db3-37a3-4119-b168-816941e3f067": ({"arrangement": True}, "Richard Crooks sings Jesu, Joy as a solo song (run 30)"),
    "63d02d3c-305b-4cc0-9861-c763ad8af4ff": ({"arrangement": True}, "José Carreras on The Three Tenors at Christmas: a solo tenor arrangement (run 30)"),
    "a94164a1-8f57-4604-82ce-dd92d99d8f60": ({"arrangement": True}, "Anne Sofie von Otter and Bengt Forsberg's Noël: voice and piano (run 30)"),
    "e1f5fd0e-1514-4576-a7e2-79dc7f949912": ({"arrangement": True}, "the chorale of BWV 147 played by orchestra alone on a Classical Hits compilation (as BWV 140, run 29) (run 30)"),
    "bbb3876a-4829-47d9-976c-42504c92d8d1": ({"arrangement": True}, "the chorale of BWV 147 played by orchestra alone on Favourite Collection (as BWV 140, run 29) (run 30)"),
    "920aa3f5-50a2-4e1b-8a3f-27bf27de500d": ({"arrangement": True}, "the chorale of BWV 147 played by string orchestra alone on Zauber des Barock (as BWV 140, run 29) (run 30)"),
    "804fe997-44ac-4c9b-8b61-df0fe6852101": ({"arrangement": True}, "the chorale of BWV 147 played by orchestra alone on a royal-wedding compilation (as BWV 140, run 29) (run 30)"),
    "fa4cdb51-855f-428c-9a68-e2a1c19e5c1f": ({"arrangement": True}, "the chorale of BWV 147 played by strings and organ on Celebrated Baroque Pieces (as BWV 140, run 29) (run 30)"),
    "c4d709d9-827a-4434-bf89-d25272e6904e": ({"arrangement": True}, "the chorale of BWV 147 played by orchestra alone as a Brandenburg filler (as BWV 140, run 29) (run 30)"),
    "c0e44dc7-da21-4be5-8a9c-4e4095ac20a1": ({"arrangement": True}, "the chorale of BWV 147 played by Paillard's orchestra alone on a Canon/Adagio compilation (as BWV 140, run 29) (run 30)"),
    "4493ac02-a500-468b-af38-f66682f25caf": ({"arrangement": True}, "the chorale of BWV 147 played by orchestra alone on a Japanese compilation (as BWV 140, run 29) (run 30)"),
    "4766f5ba-e1dd-4881-9e09-bd9ae554a950": ({"arrangement": True}, "the chorale of BWV 147 played by orchestra alone on The Basic Bach (as BWV 140, run 29) (run 30)"),
    "95e6eea4-a1fb-44ae-86cb-c4503109f3ca": ({"arrangement": True}, "the chorale of BWV 147 played by orchestra alone (as BWV 140, run 29) (run 30)"),
    "9bc76d01-0d64-4b31-a2e0-0a34d59bf317": ({"arrangement": True}, "the opening chorus of BWV 147 played by orchestra alone as a Brandenburg filler (as BWV 140, run 29) (run 30)"),
    "e4e41e94-9003-4ab7-8262-104cf51d6e69": ({"arrangement": True}, "Maurice André with a wind ensemble and organ on Best of Brass (run 30)"),
})
OVERRIDE_BY_SNAPSHOT["church-cantatas-4"] = {
    "60a0a8db-4a7e-489b-87c4-f5f2ea0545ff": ({"arrangement": True}, "Freddy Quinn's Christmas album: a schlager singer (run 30)"),
    "a7b86aa1-dc36-41e6-84e6-4e22e78f30cf": ({"arrangement": True}, "the aria of BWV 161 played by orchestra alone on Coffee Time Classics (run 30)"),
    "6b469af6-8187-4834-88e6-3dd906451f0f": ({"arrangement": True}, "the chorale of BWV 167 played by Paillard's orchestra alone on a Canon/Adagio compilation (as BWV 140, run 29) (run 30)"),
    "7ed35382-2417-4b72-9c70-68bde710aa8c": ({"arrangement": True}, "Ormandy's orchestral transcription of the BWV 156 aria (run 30)"),
    "8bfcb817-cdd1-4e6a-997c-4b71dee6743a": ({"performers": [{"name": "Münchener Bach‐Orchester", "role": "orchestra"}, {"name": "Münchener Bach‐Chor", "role": "choir"}, {"name": "Karl Richter", "role": "conductor"}, {"name": "Edith Mathis", "role": "soprano"}, {"name": "Hertha Töpper", "role": "alto"}, {"name": "Peter Schreier", "role": "tenor"}, {"name": "Dietrich Fischer‐Dieskau", "role": "bass"}, {"name": "Trompetenensemble Edward H. Tarr", "role": "trumpet"}]}, "Richter's 1970 BWV 171: the trumpet ensemble led the credits; the orchestra, choir and soloists come first (run 30)"),
}
EXCLUDE_BY_SNAPSHOT["church-cantatas-4"] = {
    "e7737a66-4cd6-4bc8-890e-fc11be0ff6a6": "Douglas E. Bush's Orgelbüchlein: the organ chorale Ich ruf zu dir, BWV 639, not a chorus of BWV 177 (run 30)",
}

# Run 30: the checker's findings.
OVERRIDE_BY_SNAPSHOT.setdefault("church-cantatas-3", {}).update({
    "865a7225-efc5-467a-9a09-7ffb3b068712": ({"arrangement": True}, "the chorale of BWV 147 played by orchestra, oboe and harpsichord without choir on The Academy - By Request (as BWV 140, run 29) (checker, run 30)"),
    "a27e0474-ebab-44e0-a1fb-f16ca01c0259": ({"arrangement": True}, "the chorale of BWV 147 played by orchestra alone (as BWV 140, run 29) (checker, run 30)"),
    "82f8abf9-0e39-4e0d-940b-1e157b4cb989": ({"arrangement": True}, "a drum corps championship album (checker, run 30)"),
    "13229a4b-63a4-418e-baa3-829328ab1cff": ({"arrangement": True}, "a drum corps championship album (checker, run 30)"),
    "6fa3026d-8ab3-4ab4-bfb7-860e8da9d19f": ({"performance_practice": "historical"}, "Rifkin's Bach Ensemble plays period instruments (as runs 26-29) (checker, run 30)"),
    "c6cc339d-592a-4daf-8c04-4ece01b7899b": ({"performance_practice": "historical", "performers": [{"name": "The Sixteen", "role": "choir"}, {"name": "Harry Christophers", "role": "conductor"}, {"name": "Gillian Fisher", "role": "soprano"}, {"name": "Michael George", "role": "bass"}, {"name": "David James", "role": "countertenor"}, {"name": "Ian Partridge", "role": "tenor"}]}, "The Sixteen with its period orchestra; credited as an orchestra (checker, run 30)"),
    "1742bc84-43d3-47c8-a2de-f16bde21d6bf": ({"performance_practice": "historical"}, "Amici Voices with viols, violone and recorders (checker, run 30)"),
})
JOIN_BY_SNAPSHOT.setdefault("church-cantatas-3", {}).update({
    "c1c94b27-054e-469e-9e43-4634dc56551e": ("437c1efd-864e-4abd-97a1-dfaad7748b9a", "Koopman's Vol. 20: BWV 120 split between choir and orchestra rows (checker, run 30)"),
    "5f8a448f-6a93-4eae-b165-408fd3dd45c9": ("437c1efd-864e-4abd-97a1-dfaad7748b9a", "Koopman's Vol. 20: BWV 120 split between choir and orchestra rows (checker, run 30)"),
    "2d3747aa-efd1-431e-950c-862ed3f31443": ("064129de-b797-4e92-b4a1-18f3aa5049f4", "Koopman's Vol. 1: BWV 106 movements VI-VII (checker, run 30)"),
    "361ee264-dced-4312-8fe8-dbe3aca2111c": ("064129de-b797-4e92-b4a1-18f3aa5049f4", "Koopman's Vol. 1: BWV 106 movements VI-VII (checker, run 30)"),
    "78b5407f-cdc9-458a-b997-efef0eb67a44": ("064129de-b797-4e92-b4a1-18f3aa5049f4", "Koopman's Vol. 1: BWV 106 movements VI-VII (checker, run 30)"),
    "81206e03-8929-4c81-84a5-4bdadf41fb28": ("064129de-b797-4e92-b4a1-18f3aa5049f4", "Koopman's Vol. 1: BWV 106 movements VI-VII (checker, run 30)"),
    "d652a7d6-fd5a-4121-b5aa-60b5264d7726": ("064129de-b797-4e92-b4a1-18f3aa5049f4", "Koopman's Vol. 1: BWV 106 movements VI-VII (checker, run 30)"),
    "01d0e994-ae0e-4c72-bb44-0ccac855a37d": ("064129de-b797-4e92-b4a1-18f3aa5049f4", "Koopman's Vol. 1: BWV 106 movements VI-VII (checker, run 30)"),
    "adab2568-3dd6-4b2d-9d21-5d328b26676b": ("625039e4-ce5f-473e-ac8c-3cbc86cdf4b9", "Ansermet's BWV 101: movements VI-VII (checker, run 30)"),
    "3f4c7f14-a023-4be7-8f47-751f83987afa": ("ffea2fa6-c21b-4ef6-a882-ee720af054cf", "Ansermet's 1966 BWV 105: movement V on Bach 333 (checker, run 30)"),
    "c291f894-e656-4546-b0d8-a87ad793e380": ("887a24f1-1ea3-4ad9-a2e4-c01aedd045ae", "Richter's 1961 BWV 147: the closing chorale (checker, run 30)"),
    "73ad7b35-3fa9-4d32-80fd-594a60e1bdba": ("887a24f1-1ea3-4ad9-a2e4-c01aedd045ae", "Richter's 1961 BWV 147: the closing chorale (checker, run 30)"),
    "2735b5f5-9936-4718-a600-264f053fc9bd": ("070b872d-6917-45b0-8a81-2197d2d39e07", "Willcocks's 1970 BWV 147: the closing chorale (checker, run 30)"),
    "faf30ae5-c90f-48c4-a98e-8667cf771aa4": ("e7d681fb-98c0-4819-a56d-2956120894b9", "Scherchen's recording again on a compilation (checker, run 30)"),
    "440e2ae0-a3c0-47dc-b6bb-acc959c60955": ("e7d681fb-98c0-4819-a56d-2956120894b9", "Scherchen's recording again on a compilation (checker, run 30)"),
})
OVERRIDE_BY_SNAPSHOT.setdefault("church-cantatas-4", {}).update({
    "f329f11f-e565-4041-9a3a-ff69d62f6ff8": ({"arrangement": True}, "the BWV 156 Sinfonia with a cello in place of the oboe (checker, run 30)"),
    "28d4142a-6f94-426f-aac2-625f91a18f28": ({"arrangement": True}, "Batiashvili plays the oboe solo of the BWV 156 Sinfonia on the violin (checker, run 30)"),
    "2224679d-8063-4177-99ba-3e27f5ae0bd3": ({"arrangement": True}, "Battle and Perlman's Arias: a violin replaces the oboe and oboe d'amore (as their BWV 140 duet, run 29) (checker, run 30)"),
    "173b8b0c-15d5-42e5-b396-6a8ea3c13c96": ({"performance_practice": "unknown"}, "Nicol Matt's Brilliant chorales: the Freiburger Barockorchester credit is the album's (as run 25) (checker, run 30)"),
    "1e475fe4-097f-4335-9042-de68d29c4f5d": ({"performance_practice": "unknown"}, "Nicol Matt's Brilliant chorales: the Freiburger Barockorchester credit is the album's (as run 25) (checker, run 30)"),
    "1e615e6d-8f9d-439d-9be3-443b6f865184": ({"performance_practice": "unknown"}, "Nicol Matt's Brilliant chorales: the Freiburger Barockorchester credit is the album's (as run 25) (checker, run 30)"),
    "47fc7428-545f-48e9-a74b-a9491b51b639": ({"performance_practice": "unknown"}, "Nicol Matt's Brilliant chorales: the Freiburger Barockorchester credit is the album's (as run 25) (checker, run 30)"),
    "499d41fa-77ad-43fa-9a10-eb663d73fc71": ({"performance_practice": "unknown"}, "Nicol Matt's Brilliant chorales: the Freiburger Barockorchester credit is the album's (as run 25) (checker, run 30)"),
    "4dac9f80-29f4-47b1-afdd-ee180ea8ffb1": ({"performance_practice": "unknown"}, "Nicol Matt's Brilliant chorales: the Freiburger Barockorchester credit is the album's (as run 25) (checker, run 30)"),
    "4e300690-ba0e-407a-872c-7c209fe975a3": ({"performance_practice": "unknown"}, "Nicol Matt's Brilliant chorales: the Freiburger Barockorchester credit is the album's (as run 25) (checker, run 30)"),
    "570cf8f9-5d4d-46eb-bfad-9fe50fcc6d96": ({"performance_practice": "unknown"}, "Nicol Matt's Brilliant chorales: the Freiburger Barockorchester credit is the album's (as run 25) (checker, run 30)"),
    "6feb5c97-9b02-4c54-999a-a550e1fe8408": ({"performance_practice": "unknown"}, "Nicol Matt's Brilliant chorales: the Freiburger Barockorchester credit is the album's (as run 25) (checker, run 30)"),
    "800bbab5-df54-456b-b7f9-c49508e325f6": ({"performance_practice": "unknown"}, "Nicol Matt's Brilliant chorales: the Freiburger Barockorchester credit is the album's (as run 25) (checker, run 30)"),
    "af012dba-a620-45fa-bbcf-d875f78d54c4": ({"performance_practice": "unknown"}, "Nicol Matt's Brilliant chorales: the Freiburger Barockorchester credit is the album's (as run 25) (checker, run 30)"),
    "c7197014-16db-45a4-9966-04773d91969c": ({"performance_practice": "unknown"}, "Nicol Matt's Brilliant chorales: the Freiburger Barockorchester credit is the album's (as run 25) (checker, run 30)"),
    "fc2f35db-48dc-422d-8878-12d7457f9962": ({"performance_practice": "unknown"}, "Nicol Matt's Brilliant chorales: the Freiburger Barockorchester credit is the album's (as run 25) (checker, run 30)"),
    "223c9acc-aec3-428f-8d06-7d961c9569ea": ({"performance_practice": "unknown"}, "Nicol Matt's Brilliant chorales: the Freiburger Barockorchester credit is the album's (as run 25) (checker, run 30)"),
    "4415503a-f8e3-43e2-8b58-f8702ac47543": ({"performance_practice": "unknown"}, "Nicol Matt's Brilliant chorales: the Freiburger Barockorchester credit is the album's (as run 25) (checker, run 30)"),
    "4bf442d8-8239-4427-9551-6afd00302e24": ({"performance_practice": "unknown"}, "Nicol Matt's Brilliant chorales: the Freiburger Barockorchester credit is the album's (as run 25) (checker, run 30)"),
    "7fa8754a-0698-40df-96f6-1f43415aab5e": ({"performance_practice": "unknown"}, "Nicol Matt's Brilliant chorales: the Freiburger Barockorchester credit is the album's (as run 25) (checker, run 30)"),
    "86fd3310-f8ee-4567-b54c-7da403433308": ({"performance_practice": "unknown"}, "Nicol Matt's Brilliant chorales: the Freiburger Barockorchester credit is the album's (as run 25) (checker, run 30)"),
    "976473b3-786c-4316-a4e4-9a676277c12d": ({"performance_practice": "unknown"}, "Nicol Matt's Brilliant chorales: the Freiburger Barockorchester credit is the album's (as run 25) (checker, run 30)"),
    "d93365fc-a40c-4d37-8884-e5754f5db582": ({"performance_practice": "unknown"}, "Nicol Matt's Brilliant chorales: the Freiburger Barockorchester credit is the album's (as run 25) (checker, run 30)"),
    "e11560d8-0fe4-4be5-950c-8dd80a05e017": ({"performance_practice": "unknown"}, "Nicol Matt's Brilliant chorales: the Freiburger Barockorchester credit is the album's (as run 25) (checker, run 30)"),
    "e57019d4-dee8-4fb3-8b56-642d8f581a1b": ({"performance_practice": "unknown"}, "Nicol Matt's Brilliant chorales: the Freiburger Barockorchester credit is the album's (as run 25) (checker, run 30)"),
    "fbd47b79-3ef7-4dca-bbaf-a10231090672": ({"performance_practice": "unknown"}, "Nicol Matt's Brilliant chorales: the Freiburger Barockorchester credit is the album's (as run 25) (checker, run 30)"),
    "38a56dd2-ef4d-459e-8583-56e8ff0cd25f": ({"performance_practice": "unknown"}, "Nicol Matt's Brilliant chorales: the Freiburger Barockorchester credit is the album's (as run 25) (checker, run 30)"),
    "6f106917-e7f4-4fb3-913f-a4647bc6923d": ({"performance_practice": "unknown", "performers": [{"name": "Netherlands Chamber Orchestra", "role": "orchestra"}, {"name": "De Nederlandse Bachvereniging", "role": "choir"}, {"name": "Anthon van der Horst", "role": "conductor"}, {"name": "Aafje Heynis", "role": "alto"}]}, "van der Horst's BWV 169 with the modern Netherlands Chamber Orchestra; the Bachvereniging is the choir, and two credits repeat it (checker, run 30)"),
    "a072becf-a313-4d56-9818-4d4fcd6d1410": ({"performance_practice": "unknown", "performers": [{"name": "Netherlands Chamber Orchestra", "role": "orchestra"}, {"name": "De Nederlandse Bachvereniging", "role": "choir"}, {"name": "Anthon van der Horst", "role": "conductor"}, {"name": "Aafje Heynis", "role": "alto"}]}, "van der Horst's BWV 169 with the modern Netherlands Chamber Orchestra; the Bachvereniging is the choir, and two credits repeat it (checker, run 30)"),
    "b902d0d6-4828-4fa4-9459-dddda0eca5ea": ({"performance_practice": "historical"}, "Rifkin's Bach Ensemble plays period instruments (as runs 26-29) (checker, run 30)"),
    "69224155-01f1-4381-869d-5008502b6876": ({"performance_practice": "historical"}, "Bach Privat with Staier, Müllejans and Dieltiens: period instruments (checker, run 30)"),
    "4f7b051b-2884-4f71-8ec1-d2a70a3e7c61": ({"performance_practice": "historical"}, "Amici Voices with viols, violone and recorders (checker, run 30)"),
    "05888658-3d84-42cf-99fe-a03468e8ba21": ({"performance_practice": "historical"}, "Kammerorchester Basel under Julia Schröder plays period instruments in Baroque music (checker, run 30)"),
    "60a95c31-6d29-497e-b93f-3f88a60f2dd2": ({"performance_practice": "historical"}, "Kammerorchester Basel under Julia Schröder plays period instruments in Baroque music (checker, run 30)"),
    "8b0b7972-6aec-4a4d-a410-b779b6a78f15": ({"performance_practice": "historical"}, "Kammerorchester Basel under Julia Schröder plays period instruments in Baroque music (checker, run 30)"),
    "1a5b1419-a33d-4aa9-a71d-bacafd0a4cb8": ({"performance_practice": "historical"}, "Kammerorchester Basel under Julia Schröder plays period instruments in Baroque music (checker, run 30)"),
    "0e1ff0bf-ce5f-473b-9e48-3603484cf8cb": ({"performance_practice": "historical"}, "Kammerorchester Basel under Julia Schröder plays period instruments in Baroque music (checker, run 30)"),
})
EXCLUDE_BY_SNAPSHOT.setdefault("church-cantatas-4", {}).update({
    "6f7b4eba-d0db-494a-9e60-51baa93ad2d4": "Stokowski's transcription of the Orgelbüchlein chorale Ich ruf zu dir, BWV 639, not BWV 177 (checker, run 30)",
    "7c28afe7-0dc9-40a9-831d-daeb3d44ef4c": "Koopman's Organ Works Vol. 2: the choir sings the plain chorale between organ settings, not a cantata movement (as run 29) (checker, run 30)",
    "4d2f6fd0-b060-443a-90a3-b2dbdae39c96": "a cappella Thomanerchor on Geistliche Chormusik von Thomaskantoren: the motet Ich lasse dich nicht (BWV Anh. 159), not BWV 157 (checker, run 30)",
    "809ef0a6-6cb3-4e6b-8c11-a7c552d721ca": "organ Trio on Famous Organ Works: the Trio BWV 584, not the aria of BWV 166 (checker, run 30)",
})
JOIN_BY_SNAPSHOT.setdefault("church-cantatas-4", {}).update({
    "a6b914f6-d89b-4ca1-a37b-ff437b72768a": ("2224679d-8063-4177-99ba-3e27f5ae0bd3", "Battle and Perlman's Arias, recorded 1989-90 (checker, run 30)"),
    "c35fe5a3-fa48-4b25-9318-39fbb72b8363": ("2224679d-8063-4177-99ba-3e27f5ae0bd3", "Battle and Perlman's Arias, recorded 1989-90 (checker, run 30)"),
    "becd406c-494f-4d77-a65b-bd919f87050b": ("2a81a84a-1951-47aa-9686-6656b99957f2", "Koopman's Vol. 21: BWV 177, 195 and 197 split between choir and orchestra rows (checker, run 30)"),
    "cd8dc44a-d480-45a0-b545-2546dfa4e517": ("2a81a84a-1951-47aa-9686-6656b99957f2", "Koopman's Vol. 21: BWV 177, 195 and 197 split between choir and orchestra rows (checker, run 30)"),
    "b3b3e735-8000-4c0e-bba3-c2705803840c": ("2a81a84a-1951-47aa-9686-6656b99957f2", "Koopman's Vol. 21: BWV 177, 195 and 197 split between choir and orchestra rows (checker, run 30)"),
    "f40d93d4-ee84-4d3a-8e31-dbf259069cf6": ("2a81a84a-1951-47aa-9686-6656b99957f2", "Koopman's Vol. 21: BWV 177, 195 and 197 split between choir and orchestra rows (checker, run 30)"),
    "f640c9ea-5722-4541-b8da-c138eedeb99f": ("2a81a84a-1951-47aa-9686-6656b99957f2", "Koopman's Vol. 21: BWV 177, 195 and 197 split between choir and orchestra rows (checker, run 30)"),
    "e99d0459-917a-4f6f-9536-5588bc893f61": ("2a81a84a-1951-47aa-9686-6656b99957f2", "Koopman's Vol. 21: BWV 177, 195 and 197 split between choir and orchestra rows (checker, run 30)"),
    "99b176a6-1d0c-4a7d-876e-4dc8abfdd397": ("2a81a84a-1951-47aa-9686-6656b99957f2", "Koopman's Vol. 21: BWV 177, 195 and 197 split between choir and orchestra rows (checker, run 30)"),
    "9cdebc4c-9d61-4408-9f9e-ede7f104e1f0": ("9b0c1173-af4d-43bd-97f1-21fa0ff14dd5", "Koopman's Vol. 20: BWV 156 choruses (choir credited as soprano) (checker, run 30)"),
    "c5522d82-fb1c-4719-af1d-4d2d271847c1": ("9b0c1173-af4d-43bd-97f1-21fa0ff14dd5", "Koopman's Vol. 20: BWV 156 choruses (choir credited as soprano) (checker, run 30)"),
    "726edcb9-3714-4df5-ba13-650ffd5eda54": ("9b0c1173-af4d-43bd-97f1-21fa0ff14dd5", "Koopman's Vol. 20: BWV 156 choruses (choir credited as soprano) (checker, run 30)"),
    "5cb9b014-23af-429a-bd04-704789df33a4": ("2d1441d6-e6be-44d4-babe-0c8ef8574f28", "Koopman's Vol. 19: BWV 171, 174 and 188 split (checker, run 30)"),
    "cfd43982-fcd5-4530-95cd-ecd147e9950e": ("2d1441d6-e6be-44d4-babe-0c8ef8574f28", "Koopman's Vol. 19: BWV 171, 174 and 188 split (checker, run 30)"),
    "d47f37fc-f08a-4fd4-a870-5a9025102293": ("2d1441d6-e6be-44d4-babe-0c8ef8574f28", "Koopman's Vol. 19: BWV 171, 174 and 188 split (checker, run 30)"),
    "92827147-6458-4a68-b1b1-4f816132e3c9": ("2d1441d6-e6be-44d4-babe-0c8ef8574f28", "Koopman's Vol. 19: BWV 171, 174 and 188 split (checker, run 30)"),
    "f0d18bdf-cf72-458f-8f56-889f8d51c1ac": ("2d1441d6-e6be-44d4-babe-0c8ef8574f28", "Koopman's Vol. 19: BWV 171, 174 and 188 split (checker, run 30)"),
    "b140792a-ce25-4186-be62-70c57553bff6": ("2d1441d6-e6be-44d4-babe-0c8ef8574f28", "Koopman's Vol. 19: BWV 171, 174 and 188 split (checker, run 30)"),
    "db4ea4fc-8db3-4b64-8e00-e109824f15db": ("2d1441d6-e6be-44d4-babe-0c8ef8574f28", "Koopman's Vol. 19: BWV 171, 174 and 188 split (checker, run 30)"),
    "fd69e45d-666b-4bba-a1c6-4150ade20f84": ("c13c9b18-daa4-4f3a-9d75-3e730e0a40d7", "Koopman's Vol. 18: BWV 157 and 164 split (checker, run 30)"),
    "1fce8417-8243-4368-8bd0-f49734b01d6e": ("c13c9b18-daa4-4f3a-9d75-3e730e0a40d7", "Koopman's Vol. 18: BWV 157 and 164 split (checker, run 30)"),
    "73812bff-d016-47d5-9bdf-a9ef9b0de7f6": ("c13c9b18-daa4-4f3a-9d75-3e730e0a40d7", "Koopman's Vol. 18: BWV 157 and 164 split (checker, run 30)"),
    "8b076790-d27c-4653-8a45-a6cf233cea39": ("c13c9b18-daa4-4f3a-9d75-3e730e0a40d7", "Koopman's Vol. 18: BWV 157 and 164 split (checker, run 30)"),
    "9f48a3da-d69a-4921-a6e0-305fc9903883": ("c13c9b18-daa4-4f3a-9d75-3e730e0a40d7", "Koopman's Vol. 18: BWV 157 and 164 split (checker, run 30)"),
    "bf5bc0f3-2083-4b29-801a-5885393e498e": ("c13c9b18-daa4-4f3a-9d75-3e730e0a40d7", "Koopman's Vol. 18: BWV 157 and 164 split (checker, run 30)"),
    "1276e151-d5c5-44d9-b363-fb785c1b1bbc": ("c13c9b18-daa4-4f3a-9d75-3e730e0a40d7", "Koopman's Vol. 18: BWV 157 and 164 split (checker, run 30)"),
    "1eb9ee33-f948-420f-b496-dc8074024fd6": ("a4aa86c4-e378-48e8-b278-051ee6881c88", "Koopman's BWV 198: the choruses on Funeral Cantatas (checker, run 30)"),
    "89a63231-03e4-4832-8983-e177c809de55": ("6c63cc93-5b7d-4ac5-aa47-d1c8c060198f", "Werner's BWV 180: movements II-VI (1907 is a date typo) (checker, run 30)"),
    "5b836c5c-08a2-4437-8e3a-f2f56569e00e": ("c7171d0d-4dbe-4c69-9558-bb83dff0a1c2", "Werner's 1966 BWV 200 with Scherler (checker, run 30)"),
    "71074400-e277-4d6b-bc7f-d864d2e4c15b": ("71ad24ef-0c71-4276-8dfb-574bd4891507", "Rilling's BWV 179: movements II, IV and V on the same release, dated 1979 (checker, run 30)"),
    "9f432969-4e4b-4b11-877a-da7334e83bb6": ("6bc3ac1e-c495-4ac3-a748-a704724bd9ec", "Linde Consort: same release and place (checker, run 30)"),
    "a9a65042-e3ef-4aa7-ab33-4a98089e5086": ("6bc3ac1e-c495-4ac3-a748-a704724bd9ec", "Linde Consort: same release and place (checker, run 30)"),
    "af12a9aa-4101-415b-8831-6e9044c7e534": ("6bc3ac1e-c495-4ac3-a748-a704724bd9ec", "Linde Consort: same release and place (checker, run 30)"),
    "f2427622-4247-4cf1-b6e0-b6af5974cf14": ("6bc3ac1e-c495-4ac3-a748-a704724bd9ec", "Linde Consort: same release and place (checker, run 30)"),
    "6396d473-ce6a-4554-a91b-46257b953b77": ("6bc3ac1e-c495-4ac3-a748-a704724bd9ec", "Linde Consort: same release and place (checker, run 30)"),
    "85292ca5-be8c-4139-907d-26d32fa8d331": ("6bc3ac1e-c495-4ac3-a748-a704724bd9ec", "Linde Consort: same release and place (checker, run 30)"),
    "0f4a11c3-4fe9-43b9-9b52-c7ae7991d782": ("bf236df2-0dc4-404b-bfeb-60380a86bc4a", "Deller and Leonhardt's 1954 BWV 170 again on Bach 333 (checker, run 30)"),
    "edcf1f92-ebcd-427f-9030-cf2317d74c44": ("a8990433-fb0d-4bb0-833c-83b8def89353", "the same recording on a compilation (checker, run 30)"),
    "7e0cfbb0-70d5-41b8-bd8a-411d3587db23": ("5d78bd60-130d-4f45-8ecd-ad51bd1ce77c", "the same recording on a compilation (checker, run 30)"),
    "a14582be-eedb-4b28-bc5d-90748bf2eeaf": ("5d78bd60-130d-4f45-8ecd-ad51bd1ce77c", "the same recording on a compilation (checker, run 30)"),
    "b3c56d26-f3d5-48a4-af2b-a4b1808c52fe": ("5d78bd60-130d-4f45-8ecd-ad51bd1ce77c", "the same recording on a compilation (checker, run 30)"),
    "e3168173-a73e-414a-965a-891287be5324": ("5d78bd60-130d-4f45-8ecd-ad51bd1ce77c", "the same recording on a compilation (checker, run 30)"),
    "f51f7cdd-531a-4774-8033-c5e7204d4fdc": ("5d78bd60-130d-4f45-8ecd-ad51bd1ce77c", "the same recording on a compilation (checker, run 30)"),
    "0e931ab3-6417-43f7-8add-fb83dbb5f7c5": ("5d78bd60-130d-4f45-8ecd-ad51bd1ce77c", "the same recording on a compilation (checker, run 30)"),
    "8ba9044c-3fc4-404c-9a1a-0aed78f86794": ("5d78bd60-130d-4f45-8ecd-ad51bd1ce77c", "the same recording on a compilation (checker, run 30)"),
    "fcbd861e-9990-4d72-bf11-d3bf12db0f9c": ("5d78bd60-130d-4f45-8ecd-ad51bd1ce77c", "the same recording on a compilation (checker, run 30)"),
    "74460683-a292-46bb-8e18-ca958ecb9b9a": ("8cc2fec2-88d1-4020-a79a-5c6aa70db272", "Neil Black and Leppard's recording again on a compilation (checker, run 30)"),
})

# Run 30: the open findings, settled (decided with Gonçalo).
OVERRIDE_BY_SNAPSHOT.setdefault("church-cantatas-3", {}).update({
    "1a896577-9f3c-4956-817b-7c98f618b844": ({'performers': [{'name': 'English Baroque Soloists', 'role': 'orchestra'}, {'name': 'Monteverdi Choir', 'role': 'choir'}, {'name': 'Sir John Eliot Gardiner', 'role': 'conductor'}, {'name': 'Nancy Argenta', 'role': 'soprano'}, {'name': 'Michael Chance', 'role': 'countertenor'}, {'name': 'Anthony Rolfe Johnson', 'role': 'tenor'}, {'name': 'Stephen Varcoe', 'role': 'bass'}], 'place': 'St John’s, Smith Square'}, "the 1989 performers; the Cadogan Hall reissue's later singers dropped (run 30, decided with Gonçalo)"),
    "c4161b5d-94d9-4d6d-b796-484682f55354": ({'notes': "MusicBrainz credits E. Power Biggs (organ) with Rotzsch and the Gewandhaus orchestra on this NPR compilation; probably Rotzsch's recording with the Thomanerchor. Not checked."}, "mixed credits on a compilation (run 30, decided with Gonçalo)"),
})
JOIN_BY_SNAPSHOT.setdefault("church-cantatas-3", {}).update({
    "13b51bcf-3a33-4204-adb9-78e7ea669a95": ("74257b7c-c8b8-43a4-8492-5f9d50276f84", "Antal's Naxos BWV 147 chorale again on Life and Works (run 30, decided with Gonçalo)"),
    "002cc650-165c-4e9f-8686-7572cf899edb": ("138e38aa-4be9-4fe0-848e-b2f8b4704e10", "Rilling's 1976-77 BWV 147 chorale again on a compilation (run 30, decided with Gonçalo)"),
    "66c9f408-62fa-40e6-8738-185c32685ee7": ("372ffd48-d4de-408e-b2c5-6cebb6fc3b66", "Harnoncourt's BWV 147 chorale again on compilations (run 30, decided with Gonçalo)"),
    "91567bf6-a252-4bdb-aea9-e66e0af3ada2": ("372ffd48-d4de-408e-b2c5-6cebb6fc3b66", "Harnoncourt's BWV 147 chorale again on compilations (run 30, decided with Gonçalo)"),
    "5613b6ce-d856-4b83-9f93-7b191d1878e5": ("81129931-6847-4683-9a38-c81b771ce272", "Herreweghe's 2012 BWV 105 aria again on Klara Serveert 3 (run 30, decided with Gonçalo)"),
    "906d0895-36f7-4531-a3e6-829104c65392": ("56904245-f730-493d-818c-a82740b82f41", "Parrott's BWV 106 Sonatina on the same release as his BWV 147 chorale (run 30, decided with Gonçalo)"),
    "0cdba4b5-73b0-4c52-8764-53a199ba5e6a": ("887a24f1-1ea3-4ad9-a2e4-c01aedd045ae", "Richter's 1961 BWV 147 on a 1978 coupling with BWV 60 and on a compilation (run 30, decided with Gonçalo)"),
    "1fd6187c-53f8-4514-a2d8-d5fe806d7cfb": ("887a24f1-1ea3-4ad9-a2e4-c01aedd045ae", "Richter's 1961 BWV 147 on a 1978 coupling with BWV 60 and on a compilation (run 30, decided with Gonçalo)"),
    "02d87164-3f7e-4f0c-b42f-33e7050f76de": ("1a896577-9f3c-4956-817b-7c98f618b844", "Gardiner's 1989 BWV 106 again on Easter Oratorio / Actus Tragicus (1997); its later singers' credits are the album's (run 30, decided with Gonçalo)"),
    "22ff216a-87dd-42d5-8da2-b0e180ad9083": ("941148cb-5b3e-445b-8395-cc4d531da65d", "Suzuki's BWV 105 soprano aria again on Bach for Japan (2012) (run 30, decided with Gonçalo)"),
})
OVERRIDE_BY_SNAPSHOT.setdefault("church-cantatas-4", {}).update({
    "bf236df2-0dc4-404b-bfeb-60380a86bc4a": ({'performers': [{'name': 'Leonhardt‐Consort', 'role': 'orchestra'}, {'name': 'Alfred Deller', 'role': 'countertenor'}, {'name': 'Gustav Leonhardt', 'role': 'conductor'}, {'name': 'Nikolaus Harnoncourt', 'role': 'viola da gamba'}]}, "the Vanguard reissue credits the Deller Consort, who do not sing in BWV 170 (run 30, decided with Gonçalo)"),
    "0c8b17ec-f5c8-44d2-bac9-c45f293dfac5": ({'performers': [{'name': 'Leonhardt‐Consort', 'role': 'orchestra'}, {'name': 'Collegium Vocale Gent', 'role': 'choir'}, {'name': 'Knabenchor Hannover', 'role': 'choir'}, {'name': 'Gustav Leonhardt', 'role': 'conductor'}, {'name': 'Heinz Hennig', 'role': 'chorus master'}, {'name': 'Philippe Herreweghe', 'role': 'chorus master'}, {'name': "Jan Patrick O'Farrell", 'role': 'soprano'}, {'name': 'René Jacobs', 'role': 'alto'}, {'name': 'John Elwes', 'role': 'tenor'}, {'name': 'Harry van der Kamp', 'role': 'bass'}, {'name': 'Max van Egmond', 'role': 'bass'}, {'name': 'Siebe Henstra', 'role': 'harpsichord'}], 'years': [1988], 'place': 'Lutherse Kerk, Haarlem'}, "Leonhardt's Vol. 45 credits (Teldec); the Bach 333 row's Harnoncourt credits dropped (run 30, decided with Gonçalo)"),
    "2eefdf13-9de8-40c2-bfa6-9a9ce4b9c906": ({'years': [1983]}, "Rilling's BWV 198 with its closing chorus: 1983 (run 30, decided with Gonçalo)"),
    "fca18d9a-3332-4f8e-80ed-d7e869d330e8": ({'arrangement': True}, "Hilary Hahn's violin takes the obbligato of the BWV 197 aria on Violin and Voice (run 30, decided with Gonçalo)"),
    "4460ee0d-df05-4d43-b53f-6b6663f8c3c1": ({'arrangement': True}, "the soprano aria of BWV 151 sung by a choir (run 30, decided with Gonçalo)"),
    "872a351d-b801-48fa-8436-b968fa4633c3": ({'performance_practice': 'historical'}, "the Netherlands Bach Society's Young Bach Fellows play period instruments (run 30, decided with Gonçalo)"),
    "e74e3911-c224-499b-928e-ab00505d23a7": ({'performers': [{'name': 'Orchestre de Collegium Vocale Gent', 'role': 'orchestra'}, {'name': 'Collegium Vocale Gent', 'role': 'choir'}, {'name': 'Philippe Herreweghe', 'role': 'conductor'}, {'name': 'Andreas Scholl', 'role': 'alto'}]}, "Collegium Vocale Gent is the choir, not a second orchestra (run 30, decided with Gonçalo)"),
})
EXCLUDE_BY_SNAPSHOT.setdefault("church-cantatas-4", {}).update({
    "18e7bca8-a64c-4d1f-954c-17f13ecf1da6": "Biller's Matthäus-Passion release: a Passion chorale mislinked to the closing chorale of BWV 194 (run 30, decided with Gonçalo)",
})
JOIN_BY_SNAPSHOT.setdefault("church-cantatas-4", {}).update({
    "cebab6f5-427a-4d1a-a616-e3335595febd": ("0ef67afd-5059-4d0e-be41-2fa706209308", "van Veldhoven's BWV 196 again on Aangenaam Klassiek 2008 (run 30, decided with Gonçalo)"),
    "51a3a04e-eca8-4470-890d-00aaa305a27e": ("a0282f12-53dd-432f-b1ae-1558106066ae", "Schwarzkopf and Dart's 1958 BWV 199 again on Twenty Masterpieces (run 30, decided with Gonçalo)"),
    "e4bd521f-de01-4e56-ac21-418d4d7e51af": ("bf236df2-0dc4-404b-bfeb-60380a86bc4a", "Deller and Leonhardt's 1954 BWV 170 on The Complete Vanguard Recordings (run 30, decided with Gonçalo)"),
    "72ce5afb-1820-40a9-a3fa-e959ddfd0980": ("0c8b17ec-f5c8-44d2-bac9-c45f293dfac5", "Leonhardt's BWV 197 and 198 (Das Kantatenwerk Vol. 45, Haarlem 1988): the arias on Vol. 10 and the reissue on Bach 333, which credits Harnoncourt by mistake (run 30, decided with Gonçalo)"),
    "c1f3ef5d-c8e1-4a3a-b84b-6a814be25f2d": ("0c8b17ec-f5c8-44d2-bac9-c45f293dfac5", "Leonhardt's BWV 197 and 198 (Das Kantatenwerk Vol. 45, Haarlem 1988): the arias on Vol. 10 and the reissue on Bach 333, which credits Harnoncourt by mistake (run 30, decided with Gonçalo)"),
    "f650bed5-5368-477c-82d4-c834de31ce0a": ("0c8b17ec-f5c8-44d2-bac9-c45f293dfac5", "Leonhardt's BWV 197 and 198 (Das Kantatenwerk Vol. 45, Haarlem 1988): the arias on Vol. 10 and the reissue on Bach 333, which credits Harnoncourt by mistake (run 30, decided with Gonçalo)"),
    "5db9ad1f-afbc-4e9b-b06d-a8a391afda7b": ("2eefdf13-9de8-40c2-bfa6-9a9ce4b9c906", "Rilling's BWV 198: the closing chorus, dated 1976, on the same release asI-IX (1983) (run 30, decided with Gonçalo)"),
})

# Run 31 (Kirnberger Chorale Preludes, Chorale Partitas). Organ-chapter works for manuals alone, per snapshot:
# played on a Clavier with Bach's text unchanged they are not arrangements (as BWV 1121 in run 17 and the
# manualiter chorales of Clavier-Übung III in run 21). Only works whose manualiter scoring a source confirms.
CLAVIER_NATIVE_BY_SNAPSHOT: dict[str, tuple[set[str], str]] = {
    "kirnberger": ({"691", "695", "696", "697", "698", "699", "701", "702", "703", "704", "711", "712", "713"},
                   "manualiter in the sources (list of Bach's organ works; Bach Digital for BWV 702); BWV 691 is in the Clavier-Büchlein for "
                   "Wilhelm Friedemann Bach and the 1725 Notebook for Anna Magdalena Bach"),
    "chorale-partitas": ({"766", "767", "770"},
                         "the early partitas are for manuals alone and are commonly played on harpsichord or clavichord"),
}
EXCLUDE_BY_SNAPSHOT.setdefault("kirnberger", {}).update({
    "e3ea0a2f-6965-4654-ae69-5de2e359efad": "the King's College choir sings the hymns on Best Hymns 100 (1967); the chorale melody, "
        "not Bach's organ fughetta BWV 700 (as in run 19)",
})
EXCLUDE_BY_SNAPSHOT.setdefault("chorale-partitas", {}).update({
    "e5ac96bd-4e4e-41cc-add4-7d4c4b021959": "Leontyne Price's Christmas album with Karajan and the Vienna Philharmonic (1961): a sung "
        "'Vom Himmel hoch' with the children's choir; the carol, not the Canonic Variations BWV 769 (as in run 19)",
})
JOIN_BY_SNAPSHOT.setdefault("kirnberger", {}).update({
    "48b12680-c221-44c8-801b-bb184e0e9e0f": ("b31de7fe-bef4-4268-bc15-d815242654ca", "Rilling's A Book of Chorale-Settings (Hänssler): "
        "the organ preludes on every volume are Gerhard Gnann's, recorded 1998-99 (as in runs 19-21)"),
})
JOIN_BY_SNAPSHOT.setdefault("chorale-partitas", {}).update({
    "87473c7f-fe67-4c29-9919-feb9621aa16c": ("73da66b9-eef7-45db-b4d0-5584917581f9", "Rilling's A Book of Chorale-Settings (Hänssler): "
        "the organ preludes on every volume are Gerhard Gnann's, recorded 1998-99; the Passion volume's row credits only the album (as in runs 19-21)"),
})
OVERRIDE_BY_SNAPSHOT.setdefault("kirnberger", {}).update({
    "b31de7fe-bef4-4268-bc15-d815242654ca": ({"performers": [{"name": "Gerhard Gnann", "role": "organ"}], "place": "Église Saint-Jean-Baptiste de Saessolsheim"},
        "Rilling's A Book of Chorale-Settings: the organ preludes are Gnann's, at Saessolsheim; the Bach-Collegium, the Gächinger Kantorei "
        "and Rilling belong to the sung chorales (as in runs 19-21)"),
    "fbfbfb22-ac15-4ddc-9704-c0dba8d82434": ({"performers": [{"name": "Ton Koopman", "role": "organ"}]},
        "Koopman's organ solos on Geistliche Lieder (Michaëlskerk, 2023); Klaus Mertens sings only the songs (as in runs 17 and 21)"),
    "b729cddf-7e88-4631-b526-46c06a76a476": ({"performers": [{"name": "Robert Quinney", "role": "organ"}]},
        "the Sarum Consort's motets album: the chorale prelude BWV 713 is Quinney's organ solo (the role credit); the voices and Mackay belong to the motets"),
    "c1f5c0f0-5b77-41d8-b1b6-e67b3817c896": ({"performers": [{"name": "Benjamin Alard", "role": "organ"}, {"name": "Gerlinde Sämann", "role": "soprano"}]},
        "Alard's Complete Works for Keyboard 1: the chorales are Alard's, on organ; the soprano sings the chorale melody (as BWV 957 in run 15)"),
    "e8db5f4a-29a3-4bca-a07a-790eaf97521e": ({"performers": [{"name": "Benjamin Alard", "role": "clavichord"}]},
        "Alard's Complete Works for Keyboard 10 (Notebook for Anna Magdalena Bach): BWV 691 is Alard's, on clavichord; Sämann sings the songs"),
    "c6e6cafd-8aa4-4f33-b6d4-6147759c7109": ({"instrument": "ensemble", "arrangement": True, "performance_practice": "historical"},
        "Tragicomedia's Notebook for Anna Magdalena Bach: BWV 691 played by gamba, organ and plucked continuo, an instrumental arrangement; "
        "a period-instrument ensemble (as in run 28; checker, run 31)"),
    "ff7077bf-5d32-45ae-8e55-de2a2988e23f": ({"instrument": "piano", "arrangement": False},
        "Claudio Colombo is a pianist (bach-cantatas.com lists only his piano work); his Notebook for Anna Magdalena Bach & Inventions "
        "album is a piano record; no instrument credit (checker, run 31)"),
    "0dfc9b53-c5ca-42f2-85c9-cb7ff0155e5a": ({"performance_practice": "historical"},
        "D!ssonanti's Bach (Incises, 2024): period strings and winds with harpsichord; the soprano sings the cantus firmus over Bach's "
        "prelude (checker, run 31)"),
    "81d546ad-cba7-4848-83a8-24ab4499fa1a": ({"performers": [{"name": "Capricornus Consort Basel", "role": "ensemble"}, {"name": "Péter Barczi", "role": "violin"}],
                                              "performance_practice": "historical"},
        "Ich bin vergnügt (cantatas 51, 82, 84): BWV 709 played as an instrumental piece by the period group (as BWV 655 in run 20)"),
    "873c2a03-a30a-423e-a9d7-035d59286d90": ({"performance_practice": "historical"},
        "Capella Fidicinia (Leipzig Musikinstrumenten-Museum) plays historical instruments; organ mode does not run the PERIOD_ENSEMBLE check"),
    "7af9b80c-e1fa-47f4-90a2-7d931072bfad": ({"performance_practice": "historical"},
        "Capella Fidicinia (Leipzig Musikinstrumenten-Museum) plays historical instruments; organ mode does not run the PERIOD_ENSEMBLE check"),
    "d500e7c2-6216-43a0-b491-1114a529e7bd": ({"performance_practice": "historical"},
        "Les Basses Réunies (Bruno Cocset) is a period-instrument group; organ mode does not run the PERIOD_ENSEMBLE check"),
})
OVERRIDE_BY_SNAPSHOT.setdefault("chorale-partitas", {}).update({
    "c2a05313-3f21-47f5-bcb2-9d2b2ae0b9fa": ({"performers": [{"name": "Benjamin Alard", "role": "organ"}], "instrument": "organ", "arrangement": False},
        "Alard's Complete Works for Keyboard 5: the booklet lists BWV 768 under the Blumenroeder organ of the Temple du Foyer de l'Âme, "
        "Paris; the harpsichord credit is the album's (checker, run 31)"),
    "ea70e330-3054-4dfd-8215-221925d6c406": ({"instrument": "ensemble", "arrangement": True},
        "Three or One: BWV 767 arranged for violin, cello and piano (Orazbayeva, Railton, Thomas); the piano is one of three"),
    "73da66b9-eef7-45db-b4d0-5584917581f9": ({"performers": [{"name": "Gerhard Gnann", "role": "organ"}], "place": "Église Saint-Jean-Baptiste de Saessolsheim"},
        "Rilling's A Book of Chorale-Settings: the organ preludes are Gnann's, at Saessolsheim; the Gächinger Kantorei, the Bach-Collegium "
        "and Rilling belong to the sung chorales (as in runs 19-21)"),
    "98454f8e-78ed-40dd-a63f-c00e07a34646": ({"performers": [{"name": "Benjamin Alard", "role": "claviorganum"}], "arrangement": False},
        "Alard's Complete Works for Keyboard 2: BWV 766 is Alard's alone; the claviorganum (harpsichord and organ in one) is a historical "
        "keyboard, native to a manualiter partita; Sämann sings elsewhere on the album"),
    "933855c9-75db-4d67-9dbc-fac5bf291561": ({"arrangement": False},
        "the claviorganum (harpsichord and organ in one) is a historical keyboard, native to a manualiter partita"),
    "aa68a8e3-706a-4e94-a327-3d5a30619a36": ({"instrument": "ensemble", "arrangement": True},
        "BWV 768 arranged for trumpet and organ (Gräber and de Pastel) on the budget box 1000 Meisterwerke"),
})

# Run 32 (Other Chorale Preludes for organ, BWV 714-765, 1085, 1128). Two of these works are in Bach's
# keyboard notebooks, so on a Clavier with Bach's text unchanged they are the work itself (as BWV 691 in run 31).
CLAVIER_NATIVE_BY_SNAPSHOT["organ-chorale-preludes"] = (
    {"728", "753"},
    "BWV 728 is in the 1722 Notebook for Anna Magdalena Bach and BWV 753 (a fragment) in the Clavier-Büchlein for "
    "Wilhelm Friedemann Bach (Wikipedia and IMSLP contents of both notebooks)")
EXCLUDE_BY_SNAPSHOT.setdefault("organ-chorale-preludes", {}).update({
    "9961063c-c245-417a-a2f5-00378f6b58c0": "Masters of the German Baroque (Ricercar Consort, 1990): an 18-minute vocal work for four "
        "soloists and strings, reissued on a Buxtehude volume of Deutsche Barock Kantaten; Buxtehude's 'Erbarm dich mein', not BWV 721 (checker, run 32)",
    "6752ea75-019d-4c9a-bb74-eaa3a6e6f7b5": "Une cantate imaginaire (Orfeo 55, Stutzmann): the track is the Sinfonia of cantata BWV 4, "
        "'Christ lag in Todes Banden', not the organ prelude BWV 718 (checker, run 32)",
    "aebcdbee-ad84-4605-8913-a4bd888b7db6": "Rilling's A Book of Chorale-Settings, vol. 85: the sung chorale 'Nun ruhet alle Wälder' "
        "BWV 392; BWV 756 is not among Gnann's organ preludes in the series (bach-cantatas.com; checker, run 32)",
    "9c36823f-71b7-4990-88cb-7d43e12e8c9e": "Morgenlicht (Rundfunkchor Berlin, 2012): Isaac's hymn 'Nun ruhen alle Wälder' sung in "
        "Bach's harmonisation, not the organ prelude BWV 756 (checker, run 32)",
    "86adb565-0fef-4741-a612-5e97c2772ffa": "the King's College choir sings the hymns on Best Hymns 100 (1967); the carol 'In dulci "
        "jubilo', not Bach's organ prelude BWV 729 (as in runs 19 and 31)",
    "eb2eb983-267f-4db4-be72-930f2bb80461": "Die Macht der Musik (Harnoncourt sampler, Teldec 1993): the Bach track is the opening "
        "chorus of cantata BWV 1, 'Wie schön leuchtet der Morgenstern' (1:31), not the organ prelude BWV 739 (track list; run 32)",
    "5fa2b0ac-9b7f-4e03-8777-1eb0ba84da25": "Blessed Morn (Choir of Holy Cross, Crediton): only the choir is credited on a Christmas "
        "carol album, so the track is the sung carol 'In dulci jubilo' or an organ voluntary by an uncredited organist; neither can "
        "be filed as BWV 729 (run 32, decided with Gonçalo)",
})
JOIN_BY_SNAPSHOT.setdefault("organ-chorale-preludes", {}).update({
    "51fe7a19-1ab1-4756-9554-a3d849e0a37b": ("dbee1c33-168e-4bde-a536-95467bfb998a", "Rilling's A Book of Chorale-Settings (Hänssler): "
        "the organ preludes on every volume are Gerhard Gnann's, recorded 1998-99; this volume's row credits the album (as in runs 19-21, 31)"),
    "d0e0381d-5354-4e2e-9f56-fd8b34b2915b": ("dbee1c33-168e-4bde-a536-95467bfb998a", "Rilling's A Book of Chorale-Settings (Hänssler): "
        "the organ preludes on every volume are Gerhard Gnann's, recorded 1998-99; this volume's row credits the album (as in runs 19-21, 31)"),
})
OVERRIDE_BY_SNAPSHOT.setdefault("organ-chorale-preludes", {}).update({
    "d329cd8a-b898-4481-8b40-85d4f843d2fc": ({"performers": [{"name": "Benjamin Alard", "role": "organ"}, {"name": "Gerlinde Sämann", "role": "soprano"}],
                                              "instrument": "organ", "arrangement": False},
        "Alard's Complete Works for Keyboard 1: the chorales are Alard's, on the Silbermann organ of Sainte-Aurélie; the soprano sings "
        "the chorale melody; the harpsichord credit is the album's (as in runs 15 and 31)"),
    "133b870f-a9ab-4ffd-9c32-99435a67d7fd": ({"performance_practice": "historical"},
        "Phantasm is a viol consort; organ mode does not run the PERIOD_ENSEMBLE check"),
    "ea02f00e-8c47-4340-ac58-e629bdb16fdc": ({"performance_practice": "historical"},
        "D!ssonanti plays period strings and winds (checker, run 31)"),
    "dbee1c33-168e-4bde-a536-95467bfb998a": ({"performers": [{"name": "Gerhard Gnann", "role": "organ"}], "place": "Église Saint-Jean-Baptiste de Saessolsheim"},
        "Rilling's A Book of Chorale-Settings: the organ preludes are Gnann's, at Saessolsheim; the Bach-Collegium, the Gächinger Kantorei "
        "and Rilling belong to the sung chorales (as in runs 19-21, 31)"),
    "cd70a0d6-5c4a-4b1d-a568-82f2e77e21ba": ({"performers": [{"name": "Arno Schönstedt", "role": "organ"}]},
        "Bach 333: BWV 729 between Winschermann's Christmas chorales is Schönstedt's organ prelude, the row's only instrument credit; "
        "the Westfälische Kantorei, the Deutsche Bachsolisten and Winschermann belong to the sung chorales (run 32, decided with Gonçalo)"),
    "85b79644-8b36-4529-9397-a5b103f50e99": ({"arrangement": True},
        "Tord Gustavsen Trio, Seeing (ECM 2024): a jazz trio's version of the chorale, kept as an arrangement under the organ "
        "prelude as the album's 'Christ lag in Todesbanden' is under BWV 625 (run 32, decided with Gonçalo)"),
    "a6693c6c-fe69-495d-94dc-e3d1983bfe5e": ({"performance_practice": "historical"},
        "The Royal Wind Music is a consort of Renaissance recorders (checker, run 32)"),
    "b05e0952-a507-4621-bbde-565af6cc4595": ({"performers": [{"name": "Ludwig Güttler", "role": "trumpet"}], "arrangement": True},
        "Ludwig Güttler is a trumpeter; his chorales on Kuschelrock Christmas are for trumpet and organ (with Friedrich Kircheis), "
        "an arrangement as Balsom's Schübler chorales (checker, run 32)"),
    "30d7941c-3d03-41df-8c0e-812ec55d4eac": ({"arrangement": True},
        "Music for Brass & Organ: BWV 739 played by the Thompson Brass Ensemble with Barbara Bruns, organ (checker, run 32)"),
    "49ecbf5d-af13-40fb-b8c4-fde68f75ec1a": ({"performers": [{"name": "Benjamin Alard", "role": "organ"}]},
        "Erbarme dich (Alpha, A Nocte Temporis): BWV 721 is Alard's organ solo on the Silbermann organ; the tenor, flute and cello "
        "belong to the arias (as BWV 680 in run 21; checker, run 32)"),
})

# Place names misspelt in MusicBrainz, corrected in every snapshot (run 33).
PLACE_FIXES = {
    "Maria Himmelfarht": "Mariä Himmelfahrt",
    "Kirche Maria Himmelfarht": "Kirche Mariä Himmelfahrt",
}

# Run 33 (Neumeister Chorales, BWV 1090-1120; Eight Short Preludes and Fugues, BWV 553-560).
JOIN_BY_SNAPSHOT.setdefault("neumeister", {}).update({
    "196d2e9b-0d43-4a15-9b2a-02887a00635e": ("3f7629dc-91e4-4ff5-92f8-4815fc1e77a5", "Rilling's A Book of Chorale-Settings (Hänssler): "
        "the organ preludes on every volume are Gerhard Gnann's, recorded 1998-99; this volume's row credits the album (as in runs 19-21, 31, 32)"),
    "e6bdcff9-85d2-4a4a-9aef-09ca1a9d70ad": ("3f7629dc-91e4-4ff5-92f8-4815fc1e77a5", "Rilling's A Book of Chorale-Settings (Hänssler): "
        "the organ preludes on every volume are Gerhard Gnann's, recorded 1998-99; this volume's row credits the album (as in runs 19-21, 31, 32)"),
    "84cc1b9f-3662-4d14-9f08-370fcced843b": ("08433030-d188-4379-8bc4-33442c07a1b1", "Alard's Complete Works for Keyboard 1 (The Young Heir): "
        "the chorales played without the soprano (BWV 1092, 1098) belong to the same Sainte-Aurélie sessions; the collector split the album by credit"),
    "bd5b9ae2-eaf3-4a7b-905f-b88cc72096f0": ("e66d8013-d84e-4b63-abb3-653038933b06", "Koopman's organ chorales on Geistliche Lieder "
        "(Michaëlskerk, 2023): one organ session; the undated row is the same album (as in run 17)"),
})
EXCLUDE_BY_SNAPSHOT.setdefault("neumeister", {}).update({
    "011b5f1b-3a08-44fa-8e87-6aa9b52ede87": "Feike Asma died in December 1984, before the Neumeister chorales were published (1985); "
        "'Alle Menschen müssen sterben' on Speelt Bach & Händel is almost certainly the Orgelbüchlein prelude BWV 643, beside the "
        "album's BWV 622 and 639 (checker, run 33)",
    "d7f853cb-70e3-47ea-8aa4-71c341710c92": "Heller Tag (Lex Mihi Ars, 2006): a medieval and folk group with no instrument credit; the "
        "title track is the hymn 'Christ, der du bist der helle Tag' sung, not the organ prelude BWV 1120 (checker, run 33)",
    "53909a97-f342-4d3f-89a9-0af0e0062bd8": "Bouchard's Complete Organ Works, Vol. 11 (Dorian) is Pachelbel's: the track is Pachelbel's "
        "'Christe, der du bist Tag und Licht', the version transmitted under his name, not BWV 1096 (Sono Luminus track list; checker, run 33)",
    "1fa91570-dff6-4901-9719-905a87bc39ba": "Stella's Complete Keyboard Music (Brilliant) is Pachelbel's; BWV 1096 is the only Bach link "
        "on it, so the track is Pachelbel's version of 'Christe, der du bist Tag und Licht' (checker, run 33)",
})
OVERRIDE_BY_SNAPSHOT.setdefault("neumeister", {}).update({
    "06e125aa-e2e5-4033-9b8d-223d34749ed6": ({"years": [1986]},
        "Hurford's Neumeister chorales were recorded at the Augustinerkirche, Vienna, in June 1986; 1974 is the start of the box's "
        "range, and the chorales were only found in 1984-85 (checker, run 33)"),
    "a9e56f06-6ece-4238-9791-65afff9fcbf0": ({"instrument": "voices-and-instruments", "performance_practice": "historical", "years": [2009]},
        "PraeBACHtorius (Huelgas Ensemble, live at Saintes Cathedral, 12 July 2009): the chorale prelude sung and played by the period "
        "group, an arrangement filed like the album's other Bach tracks (checker, run 33)"),
    "3f7629dc-91e4-4ff5-92f8-4815fc1e77a5": ({"performers": [{"name": "Gerhard Gnann", "role": "organ"}], "place": "Église Saint-Jean-Baptiste de Saessolsheim"},
        "Rilling's A Book of Chorale-Settings: the organ preludes are Gnann's, at Saessolsheim; the Bach-Collegium, the Gächinger Kantorei "
        "and Rilling belong to the sung chorales (as in runs 19-21, 31, 32)"),
    "08433030-d188-4379-8bc4-33442c07a1b1": ({"performers": [{"name": "Benjamin Alard", "role": "organ"}, {"name": "Gerlinde Sämann", "role": "soprano"}],
                                              "instrument": "organ", "arrangement": False},
        "Alard's Complete Works for Keyboard 1: the chorales are Alard's, on the Silbermann organ of Sainte-Aurélie; the soprano sings "
        "the chorale melody (as in runs 15, 31 and 32)"),
    "e66d8013-d84e-4b63-abb3-653038933b06": ({"performers": [{"name": "Ton Koopman", "role": "organ"}]},
        "Koopman's organ solos on Geistliche Lieder (Michaëlskerk, 2023); Klaus Mertens sings only the songs (as in runs 17, 21 and 31)"),
})
OVERRIDE_BY_SNAPSHOT.setdefault("eight-short-preludes", {}).update({
    "6c286a7d-22d6-4290-a2cb-5e2ae08f910f": ({"years": [1995, 1996]},
        "Preston's DG Preludes and Fugues at St John's Smith Square: the sessions ran from December 1995 to January 1996 (checker, run 33)"),
})

# Run 34: the checker's findings on the four-part chorales.
EXCLUDE_BY_SNAPSHOT.setdefault("four-part-chorales", {}).update({
    "434fa5f3-5d34-4fb2-a0dd-73adfec6de44": "Albert Schweitzer, der Organist: a solo organist on an organ album: the organ chorale prelude on the same hymn, not the four-part chorale (checker, run 34)",
    "46ba7f1b-7896-4f4a-8e67-c1240c745fa6": "Albert Schweitzer, der Organist: a solo organist on an organ album: the organ chorale prelude on the same hymn, not the four-part chorale (checker, run 34)",
    "7f294dc1-cb7b-45e2-a119-63976483b71e": "Albert Schweitzer, der Organist: a solo organist on an organ album: the organ chorale prelude on the same hymn, not the four-part chorale (checker, run 34)",
    "ad5b2a9f-e7e4-4963-9a66-2d755501bf2a": "Albert Schweitzer, der Organist: a solo organist on an organ album: the organ chorale prelude on the same hymn, not the four-part chorale (checker, run 34)",
    "bca10245-acb7-4303-9cea-a7756997df7c": "Albert Schweitzer, der Organist: a solo organist on an organ album: the organ chorale prelude on the same hymn, not the four-part chorale (checker, run 34)",
    "c56e947a-1ef6-44f4-ae5d-34f897f7c969": "Albert Schweitzer, der Organist: a solo organist on an organ album: the organ chorale prelude on the same hymn, not the four-part chorale (checker, run 34)",
    "ce8874a8-f13d-4f4b-afaa-101cba32731c": "Albert Schweitzer, der Organist: a solo organist on an organ album: the organ chorale prelude on the same hymn, not the four-part chorale (checker, run 34)",
    "ddf6c01c-d1b3-48b2-ba88-0f7bc34d4451": "Albert Schweitzer, der Organist: a solo organist on an organ album: the organ chorale prelude on the same hymn, not the four-part chorale (checker, run 34)",
    "e59d9834-20e3-45d4-a07c-aa7e36c538f0": "Albert Schweitzer, der Organist: a solo organist on an organ album: the organ chorale prelude on the same hymn, not the four-part chorale (checker, run 34)",
    "37fbb306-f9eb-4f85-b171-0a682964eed8": "Douglas E. Bush's Orgelbüchlein (BWV 601, 608, 622, 624, 630, 633): a solo organist on an organ album: the organ chorale prelude on the same hymn, not the four-part chorale (checker, run 34)",
    "51cee281-27e0-40e3-b754-2d5e284691be": "Douglas E. Bush's Orgelbüchlein (BWV 601, 608, 622, 624, 630, 633): a solo organist on an organ album: the organ chorale prelude on the same hymn, not the four-part chorale (checker, run 34)",
    "b5c3db8c-5661-47ce-b492-ffeb2f8c853d": "Douglas E. Bush's Orgelbüchlein (BWV 601, 608, 622, 624, 630, 633): a solo organist on an organ album: the organ chorale prelude on the same hymn, not the four-part chorale (checker, run 34)",
    "da118ca0-0aee-4a0b-8358-246bf9e46ab1": "Douglas E. Bush's Orgelbüchlein (BWV 601, 608, 622, 624, 630, 633): a solo organist on an organ album: the organ chorale prelude on the same hymn, not the four-part chorale (checker, run 34)",
    "da2dc30d-c462-4aff-8ec2-47d3a07fe1b6": "Douglas E. Bush's Orgelbüchlein (BWV 601, 608, 622, 624, 630, 633): a solo organist on an organ album: the organ chorale prelude on the same hymn, not the four-part chorale (checker, run 34)",
    "e07d4b09-2ce4-4200-8479-b12890e7d0e2": "Douglas E. Bush's Orgelbüchlein (BWV 601, 608, 622, 624, 630, 633): a solo organist on an organ album: the organ chorale prelude on the same hymn, not the four-part chorale (checker, run 34)",
    "ce7a2c69-3d30-419c-9ad0-fd0b1da30a2c": "Anthony Newman's 24 Organ Preludes and Fugues: a solo organist on an organ album: the organ chorale prelude on the same hymn, not the four-part chorale (checker, run 34)",
    "081613b9-42df-4f01-8084-92b490689582": "Egbert Schoenmaker alone on the organ: a solo organist on an organ album: the organ chorale prelude on the same hymn, not the four-part chorale (checker, run 34)",
    "fd7c8327-b921-4d7b-aa9f-488731767b8a": "Egbert Schoenmaker alone on the organ: a solo organist on an organ album: the organ chorale prelude on the same hymn, not the four-part chorale (checker, run 34)",
    "55e2ed9c-9d3c-48ec-955d-0bb33d88e200": "Felix Friedrich's Complete Works for Organ: a solo organist on an organ album: the organ chorale prelude on the same hymn, not the four-part chorale (checker, run 34)",
    "4cf2d0fe-079a-41bb-af60-91c189eb576d": "Felix Friedrich's Complete Works for Organ: a solo organist on an organ album: the organ chorale prelude on the same hymn, not the four-part chorale (checker, run 34)",
    "d7e883f0-6f38-4074-922d-e027c6fc4d8d": "Gerhard Weinberger alone on the organ: 'Wo Gott der Herr' is almost certainly BWV 1128; a solo organist on an organ album: the organ chorale prelude on the same hymn, not the four-part chorale (checker, run 34)",
    "19ec4b67-bdd8-4479-959c-8e9f100a4652": "Ute Gremmel-Geuchen alone on the organ (probably BWV 614): a solo organist on an organ album: the organ chorale prelude on the same hymn, not the four-part chorale (checker, run 34)",
    "d8b365a3-e3cc-43e6-bbca-108802b3c704": "Hans Fagius alone on the organ: a solo organist on an organ album: the organ chorale prelude on the same hymn, not the four-part chorale (checker, run 34)",
    "99430841-6a97-4f91-8583-151c1db2d532": "Virgil Fox's Heavy Organ (the 'harp' credit is a MusicBrainz error): a solo organist on an organ album: the organ chorale prelude on the same hymn, not the four-part chorale (checker, run 34)",
    "09244908-c632-40e9-9228-de6d04375798": "Gardiner's The Four Orchestral Suites: no chorale on that release; a mislink to BWV 299 (checker, run 34)",
})
OVERRIDE_BY_SNAPSHOT.setdefault("four-part-chorales", {}).update({
    "03da3cb5-2abb-47ca-ada5-12daab5e8517": ({'performance_practice': 'unknown'}, "Nicol Matt's Brilliant chorales: the Freiburger Barockorchester credit is the album's (as runs 25, 29, 30) (checker, run 34)"),
    "03b160a8-7c1a-4ab7-96aa-075e80c3c9f2": ({'performance_practice': 'unknown'}, "Nicol Matt's Brilliant chorales: the Freiburger Barockorchester credit is the album's (as runs 25, 29, 30) (checker, run 34)"),
    "418fc6e7-279d-4b1d-8776-b5df5ae202c0": ({'arrangement': True}, "Lautten Compagney's Redemption: only strings are credited, the chorale played as on the album's other Bach tracks, filed as arrangements (checker, run 34)"),
    "6e7735b9-00ce-4573-9ca5-222be9f71a90": ({'instrument': 'piano', 'arrangement': True}, 'Claudio Colombo is a pianist (his other files on this album are piano): the chorale played on the piano (checker, run 34)'),
})

# Run 34, the open items of the draft (decided 8 Dec 2026).
JOIN_RELEASES_BY_SNAPSHOT["four-part-chorales"] = [
    ({"e3f1cdc2-5a58-45a2-8635-b50a3273c128", "1e2c0d7a-a7da-4107-8c4d-4b6d7c4bcc1b", "580e4c91-b566-4561-bd83-17c0fbe096cf",
      "999bf1c3-c2d4-4793-a7ff-73c68cf45c72", "5ab4003b-9903-49ed-88a3-dc12868c962a", "4536b511-6892-402e-93b6-b02e01f53b69",
      "7afb1c73-6af3-477d-9288-71141e41ed3e", "000a4136-9a98-43ae-b681-230cd7a399fa", "3af49ff0-f192-48e8-9e05-d0813124dfbb",
      "420d6ced-5ee9-4cc8-aec9-e0133542886c"},
     "09ea34e1-64ba-425c-a2c9-81691bd1d543",
     "Rilling's A Book of Chorale-Settings (Hänssler, Edition Bachakademie, 1998-99): one set issued in eight volumes, the lead credit "
     "alternating between choir and orchestra; Edition Bachakademie and An Introduction to the Complete Works reissue chorales of it"),
    ({"50a2f1ea-d3be-3ca8-8260-76052e32b911", "daa11635-9acc-417d-aaa3-11cdfa41271e", "b57cae67-4ebc-455b-bc30-46f57e91b6e1"},
     "00148fb3-866b-4c4a-91c9-beb059780878",
     "the Rundfunkchor Berlin and Gritton's chorales for Bach 2000 (Teldec, 1999): an undated track of the same edition, the "
     "Introduction sampler and Jauchzet, frohlocket (credited to Gritton alone, two chorales of the set) hold the same recordings"),
    ({"b21ae842-3f5d-487e-8db8-ac408434c872"}, "109b0e1f-ce2a-49d2-a88f-e69791b8eff0",
     "the Rodolfus Choir's chorales on BBC Music Vol. 14 No. 4, A Bach Christmas (Eton College, 2005): one disc; the undated rows are its other tracks"),
    ({"c3b1d921-8855-4c7a-9154-ea5badb209fe"}, "03da3cb5-2abb-47ca-ada5-12daab5e8517",
     "Nicol Matt's chorales for Brilliant's Bach Edition (1999): Vol. 23 and Vol. 17 hold disjoint chorales of one recorded set"),
    ({"d996abaa-ce14-45c7-944a-9c62adee19fe"}, "017ac3be-d85a-42f2-b6ec-8d7c5212e2db",
     "the Kölner Akademie's Bach 333 chorales (Deutschlandfunk Kammermusiksaal, 2018): the complete edition's undated rows hold the "
     "chorales not on 4-Part Chorales Vol. 2, one recorded set"),
]
EXCLUDE_BY_SNAPSHOT["four-part-chorales"].update({
    "a87206b4-2517-4590-b354-eead8be7030c": "E. Power Biggs alone on the organ (The Biggs Bach Book): a solo organist on an organ album: "
        "'Ein feste Burg' is the organ chorale prelude (probably BWV 720), not the four-part chorale BWV 302 (checker, run 34)",
    "101d391b-68a9-4254-bb55-59b84dfb1df3": "Janine Johnson alone on the harpsichord (Works for Harpsichord): the chorale prelude on "
        "'Gott der Vater wohn uns bei' (probably BWV 748), not the four-part chorale BWV 317 (checker, run 34)",
    "53b43244-8086-493a-be30-693147c46d38": "Hans-Joachim Trappe credited alone on the organ (Musik für Orgel und Trompete): a solo organ "
        "track, the organ chorale prelude on the same hymn (probably Orgelbüchlein), not the four-part chorale (checker, run 34)",
    "b87606e5-5bac-47bd-a758-c09eddeffeec": "Hans-Joachim Trappe credited alone on the organ (Musik für Orgel und Trompete): a solo organ "
        "track, the organ chorale prelude on the same hymn (probably Orgelbüchlein), not the four-part chorale (checker, run 34)",
    "aacea4f5-b44a-45a9-a025-eac974e4d79d": "Elizabeth Anderson alone on the harpsichord on Merry Christmas: a keyboard 'In dulci jubilo' "
        "(a chorale prelude such as BWV 729 or 751), not the four-part chorale the Ormond College Choir sings (checker, run 34)",
})
_DULCI = ({"notes": "'In dulci jubilo' on a Christmas album: MusicBrainz links it to BWV 368, but it may be the Pearsall or Praetorius "
                    "setting; the snapshot has no track titles to check."},
          "kept as MusicBrainz links it, with a note asking for a check (run 34)")
OVERRIDE_BY_SNAPSHOT["four-part-chorales"].update({
    **{rep: _DULCI for rep in ("1dca49d5-ef7a-4f7d-9286-aab3c4b5502c", "e7472d5b-27a9-4b54-92d0-cb719002587b",
                               "f0aad988-b36b-4a04-9509-8bcfcff7abb4", "61cb054f-2a1b-42ce-a542-839d811b67c3",
                               "df592288-07cd-4f27-8428-82205919bd0a", "6453983b-1db4-457b-8d24-9f02c32bf7bf",
                               "333e6078-6a62-4be3-8378-0dc9d1092274")},
    "109b0e1f-ce2a-49d2-a88f-e69791b8eff0": ({"performers": [{"name": "Rodolfus Choir", "role": "choir"}, {"name": "Ralph Allwood", "role": "conductor"},
                                                             {"name": "David Goode", "role": "organ"}]},
        "Allwood conducts the Rodolfus Choir; David Goode is the organist (role credit on the disc) (checker, run 34)"),
    "77ad6614-e965-40f8-bec3-2820855f0939": ({"performance_practice": "historical", "released": 1994, "years": []},
        "Tragicomedia (Stubbs, Lawrence-King) is a period group; its Notenbüchlein selection (Teldec 4509-91183-2, St Andrew's Toddington) "
        "was first released in 1994, so MusicBrainz's 1999 cannot be the recording year (checker, run 34)"),
    "03e51e2f-d2c0-4f5c-ac1c-63eb6b2261c4": ({"performance_practice": "historical"},
        "Bach Collegium Japan's singers and players with Suzuki (The Vocal Works, 2024): a period group, as its other files (checker, run 34)"),
    "00de614f-b28f-4953-b131-01a0e7ab07b9": ({"performance_practice": "historical"},
        "Daniels, van der Velden (gamba), van Delft (harpsichord) and Jacobs (theorbo) at Huis Bartolotti: period players (checker, run 34)"),
    "09ea34e1-64ba-425c-a2c9-81691bd1d543": ({"notes": None, "performers": [
            {"name": "Gächinger Kantorei Stuttgart", "role": "choir"}, {"name": "Bach‐Collegium Stuttgart", "role": "orchestra"},
            {"name": "Helmuth Rilling", "role": "conductor"}, {"name": "Gerhard Gnann", "role": "organ"},
            {"name": "Sibylla Rubens", "role": "soprano"}, {"name": "Stella Doufexis", "role": "soprano"},
            {"name": "Ingeborg Danz", "role": "alto"}, {"name": "Christoph Prégardien", "role": "tenor"},
            {"name": "James Taylor", "role": "tenor"}, {"name": "Michael Behringer", "role": "harpsichord"},
            {"name": "Michael Groß", "role": "cello"}, {"name": "Albert Michael Locher", "role": "double bass"}]},
        "Rilling's A Book of Chorale-Settings joined from its volumes: the complete set, not a selection; 'Michael Gross' and "
        "'Michael Groß' are one cellist (run 34)"),
    "16cbfd14-b03d-40c9-9e7e-62420e5fb172": ({"performance_practice": "historical"},
        "the Young Bach Fellows are the Netherlands Bach Society's young period ensemble (checker, run 34)"),
})

# Run 35: the Schemelli Songbook and the Songs, Arias and Quodlibet.
_RILLING_BOOK = ({"e3f1cdc2-5a58-45a2-8635-b50a3273c128", "1e2c0d7a-a7da-4107-8c4d-4b6d7c4bcc1b", "580e4c91-b566-4561-bd83-17c0fbe096cf",
                  "999bf1c3-c2d4-4793-a7ff-73c68cf45c72", "5ab4003b-9903-49ed-88a3-dc12868c962a", "4536b511-6892-402e-93b6-b02e01f53b69",
                  "7afb1c73-6af3-477d-9288-71141e41ed3e", "000a4136-9a98-43ae-b681-230cd7a399fa", "3af49ff0-f192-48e8-9e05-d0813124dfbb",
                  "420d6ced-5ee9-4cc8-aec9-e0133542886c"},
                 "12239b72-8e61-494d-b346-5f6d1672f4a1",
                 "Rilling's A Book of Chorale-Settings (Hänssler, 1998-99), as for the four-part chorales in run 34: its Schemelli songs, "
                 "sung by the choir or by one to three soloists with continuo, are one set issued in eight volumes. Listed twice: the second "
                 "pass takes the rows credited only to soloists who joined in the first")
JOIN_RELEASES_BY_SNAPSHOT["schemelli"] = [
    _RILLING_BOOK, _RILLING_BOOK,
    ({"daa11635-9acc-417d-aaa3-11cdfa41271e"}, "a8f81cea-5db8-4f82-965b-12bc2d81397c",
     "Mertens, Prégardien and Koopman's Schemelli songs for Bach 2000 (Teldec, 1999): the Introduction sampler holds a song of the set (as in run 34)"),
    ({"7f25a4bc-3777-42de-8988-36881a9cb693", "1a9b9696-08d2-449e-9665-67d005c02b60"}, "72fc3588-2504-4e00-8a70-f7c1975ec4ea",
     "Schreier and Karl Richter's 20 Sacred Songs from Schemelli's Songbook (Archiv, 1978): Toccata und Fuge and A Universal Musician reissue songs of it"),
    ({"e38af179-ebff-4191-91a3-bce9fe198501", "9d71567b-a9c6-4150-bfc2-3add9c10ba76"}, "476cb803-b220-47ad-bc04-b727db3a1542",
     "Schreier, Koopman and ter Linden's Schemelli songs (Philips, 1991): the box's undated tracks and The #1 Bach Album hold songs of the same set"),
    ({"b47b8ea1-1233-46ee-96e6-9481e7620bfa"}, "a12f850b-dfa9-4014-98e9-e51f0ba8fe8b",
     "Bach Collegium Japan's Schemelli songs in The Vocal Works (Kobe Shoin chapel, 2022): one set, the singers alternating and one track undated"),
]
JOIN_RELEASES_BY_SNAPSHOT["songs-arias"] = [
    ({"606eac8c-a53d-464a-b767-21e5aead27e0"}, "8bef6e83-61ac-41a0-8ad0-16e8679f1b87",
     "Tragicomedia's Notenbüchlein (Teldec, 1991): Das Alte Werk reissues a song of the same recording"),
    ({"444dfbaa-ca88-4787-8310-bc624f24cdce"}, "07ab2a34-959e-414b-883d-2a791f5bed54",
     "Rubens and Behringer's Clavier-Büchlein für Anna Magdalena Bach, 1725 (1999): one disc; its undated rows, Behringer's "
     "keyboard settings of 'Gib dich zufrieden' among them, are other tracks of it"),
]
OVERRIDE_BY_SNAPSHOT.setdefault("schemelli", {}).update({
    "fb9e5c41-9528-4f96-bcbf-a8483801d951": ({"performance_practice": "historical"},
        "L'Arpeggiata (Christina Pluhar) is a period ensemble (checker, run 35)"),
    "12239b72-8e61-494d-b346-5f6d1672f4a1": ({"performers": [
            {"name": "Gächinger Kantorei Stuttgart", "role": "choir"}, {"name": "Bach‐Collegium Stuttgart", "role": "orchestra"},
            {"name": "Helmuth Rilling", "role": "conductor"}, {"name": "Sibylla Rubens", "role": "soprano"},
            {"name": "Stella Doufexis", "role": "soprano"}, {"name": "Ingeborg Danz", "role": "alto"},
            {"name": "Christoph Prégardien", "role": "tenor"}, {"name": "James Taylor", "role": "tenor"},
            {"name": "Andreas Schmidt", "role": "bass"}, {"name": "Michael Behringer", "role": "harpsichord"},
            {"name": "Gerhard Gnann", "role": "organ"}, {"name": "Michael Groß", "role": "cello"},
            {"name": "Albert Michael Locher", "role": "double bass"}]},
        "Rilling's A Book of Chorale-Settings joined from its volumes (as in run 34); 'Michael Gross' and 'Michael Groß' are one cellist"),
    "a12f850b-dfa9-4014-98e9-e51f0ba8fe8b": ({"performance_practice": "historical"},
        "Bach Collegium Japan's singers and continuo with Suzuki (The Vocal Works): a period group, as its other files (as in run 34)"),
    "5cd78ac5-fec1-4dee-9b2d-59b502b8f046": ({"performers": [{"name": "Bach-Chor Siegen", "role": "choir"}, {"name": "Ulrich Stötzel", "role": "conductor"}]},
        "the artist credit names Paul Gerhardt, the hymn's poet; the release title and the track credits name the Bach-Chor Siegen and Ulrich Stötzel"),
})
OVERRIDE_BY_SNAPSHOT.setdefault("songs-arias", {}).update({
    "4620d459-8446-41e6-aaeb-5b718e973d95": ({"arrangement": True},
        "The Priests' Harmony: a crossover group with orchestra (Sally Herbert), an orchestral arrangement (checker, run 35)"),
    "ec8ada5b-4166-407d-b786-f03f2c79620a": ({"performance_practice": "historical"},
        "Bach Collegium Japan's Aki Matsui with Suzuki and Yamamoto (The Vocal Works): period players, as its other files (as in run 34)"),
    "8bef6e83-61ac-41a0-8ad0-16e8679f1b87": ({"performance_practice": "historical"},
        "Tragicomedia (Stubbs, Lawrence-King, Headley) is a period group (as in run 34)"),
})

# Run 35: the checker's findings, settled at Gonçalo's request (9 Dec 2026).
EXCLUDE_BY_SNAPSHOT.setdefault("four-part-chorales", {}).update({
    "0153b8a2-f3a5-4262-a4c0-397d4334ef92": "Georg Jelden (tenor) and Heinz Schnauffer (organ), Bach Edition Vol. 2: the Schemelli songs 'Ich bin ja, Herr, in deiner Macht' (BWV 464) and 'Seelenbräutigam' (BWV 496), which MusicBrainz links to the four-part chorales BWV 345 and 361; filed in georg-jelden-1974-2 (checker, run 35)",
    "1f17d060-dd0d-4b05-8a9c-dd0fde2b9e72": "Georg Jelden (tenor) and Heinz Schnauffer (organ), Bach Edition Vol. 2: Schemelli songs linked to the four-part chorales; filed in georg-jelden-1974-2 (checker, run 35)",
})
EXCLUDE_BY_SNAPSHOT.setdefault("church-cantatas-3", {}).update({
    "4f3e459d-56bd-48a1-afb6-a90492212650": "Jochen Kowalski's Christmas album: 'Ich freue mich in dir' is the Schemelli song BWV 465, not the opening chorus of cantata BWV 133; filed in philharmonic-art-ensemble-undated-2 (checker, run 35)",
})
EXCLUDE_BY_SNAPSHOT.setdefault("schemelli", {}).update({
    "44aa6bec-7855-4e7e-9ad1-3ee6901faa04": "BWV 501: Rilling's A Book of Chorale-Settings: the only recording MusicBrainz links to this song is already filed under a four-part chorale (gachinger-kantorei-stuttgart-1998-2) or Gnann's organ partita (gerhard-gnann-1999-4); a recording is filed once (checker, run 35)",
    "8ab52e68-7a13-49d7-b073-4775bd0fdbb7": "BWV 447: Rilling's A Book of Chorale-Settings: the only recording MusicBrainz links to this song is already filed under a four-part chorale (gachinger-kantorei-stuttgart-1998-2) or Gnann's organ partita (gerhard-gnann-1999-4); a recording is filed once (checker, run 35)",
    "b7775757-507c-4c6a-8ebe-6d7b07f8686a": "BWV 453: Rilling's A Book of Chorale-Settings: the only recording MusicBrainz links to this song is already filed under a four-part chorale (gachinger-kantorei-stuttgart-1998-2) or Gnann's organ partita (gerhard-gnann-1999-4); a recording is filed once (checker, run 35)",
    "77b335f0-53d0-45ad-8c8c-a312da96ebca": "BWV 461: Rilling's A Book of Chorale-Settings: the only recording MusicBrainz links to this song is already filed under a four-part chorale (gachinger-kantorei-stuttgart-1998-2) or Gnann's organ partita (gerhard-gnann-1999-4); a recording is filed once (checker, run 35)",
    "bf18e73c-690e-4b1d-b697-4af88480485d": "BWV 470: Rilling's A Book of Chorale-Settings: the only recording MusicBrainz links to this song is already filed under a four-part chorale (gachinger-kantorei-stuttgart-1998-2) or Gnann's organ partita (gerhard-gnann-1999-4); a recording is filed once (checker, run 35)",
    "a279b4e7-bbf1-47e9-851f-81d4d8219016": "BWV 473: Rilling's A Book of Chorale-Settings: the only recording MusicBrainz links to this song is already filed under a four-part chorale (gachinger-kantorei-stuttgart-1998-2) or Gnann's organ partita (gerhard-gnann-1999-4); a recording is filed once (checker, run 35)",
    "a0104a90-7e94-493c-956b-f5f658f8974c": "BWV 488: Rilling's A Book of Chorale-Settings: the only recording MusicBrainz links to this song is already filed under a four-part chorale (gachinger-kantorei-stuttgart-1998-2) or Gnann's organ partita (gerhard-gnann-1999-4); a recording is filed once (checker, run 35)",
    "7482818a-14e1-4938-9714-29eaefaacdcb": "BWV 495: Rilling's A Book of Chorale-Settings: the only recording MusicBrainz links to this song is already filed under a four-part chorale (gachinger-kantorei-stuttgart-1998-2) or Gnann's organ partita (gerhard-gnann-1999-4); a recording is filed once (checker, run 35)",
    "2c9c2bed-42c0-4bbe-be1c-e74947fe2cdf": "BWV 496: Rilling's A Book of Chorale-Settings: the only recording MusicBrainz links to this song is already filed under a four-part chorale (gachinger-kantorei-stuttgart-1998-2) or Gnann's organ partita (gerhard-gnann-1999-4); a recording is filed once (checker, run 35)",
    "b55b0eaa-2389-407e-9855-465267a59eb4": "BWV 506: Rilling's A Book of Chorale-Settings: the only recording MusicBrainz links to this song is already filed under a four-part chorale (gachinger-kantorei-stuttgart-1998-2) or Gnann's organ partita (gerhard-gnann-1999-4); a recording is filed once (checker, run 35)",
    "87473c7f-fe67-4c29-9919-feb9621aa16c": "BWV 499: Rilling's A Book of Chorale-Settings: the only recording MusicBrainz links to this song is already filed under a four-part chorale (gachinger-kantorei-stuttgart-1998-2) or Gnann's organ partita (gerhard-gnann-1999-4); a recording is filed once (checker, run 35)",
    "ef5eeffc-e585-46d2-99ff-2f6d3e6b6c88": "Ameling's Notenbüchlein (Telefunken, 1966): 'Dir, dir, Jehova' in the Notebook is BWV 299, and this recording is already filed under it (elly-ameling-1966) (checker, run 35)",
    "57dd94b6-896f-4c1d-8cba-4838bf9086b3": "BCJ's Vocal Works: the only recording MusicBrainz links to BWV 479 here is already filed under the four-part chorales (aki-matsui-2022-2); a recording is filed once (checker, run 35)",
})
JOIN_BY_SNAPSHOT.setdefault("schemelli", {}).update({
    "2b19f5ed-0bf3-462b-9a8f-e7074c214701": ("f3f70dde-f6d7-4702-b684-6ac5f398a033", "Stutzmann and Orfeo 55's 'Vergiss mein nicht' (2012): Une cantate imaginaire and Bach 333 hold the same recording (checker, run 35)"),
    "3b9b512c-57a6-417f-ac78-d599e406fda2": ("a8f81cea-5db8-4f82-965b-12bc2d81397c", "Classic FM: Music for Our Time reissues a song of Mertens and Koopman's Bach 2000 set (checker, run 35)"),
})
JOIN_BY_SNAPSHOT["schemelli"]["c42fc585-be20-4451-8d5f-1ae1253dc09b"] = ("7a57c56e-0bee-4705-8ef0-a294aaaf1f9b",
    "BACH 333 Schemelli Gesangbuch reissues a song of Rössel-Majdan, Harand and Holetschek's set in the Bach 333 box (checker, run 35)")
JOIN_BY_SNAPSHOT.setdefault("songs-arias", {}).update({
    **{x: ("14e0b469-f46c-4220-92a3-d3258f428c1b", "Capella Fidicinia Leipzig with Grüß: Kammermusik 4, Eine Hausmusik bei Bach and Christmas Music hold one Eterna set of the Notebook songs (Schreier, Burkhardt; Bernstein, Pank, Beyer) (checker, run 35)")
       for x in ("b215ffe5-1668-43d5-bd02-101f28a9a1a2", "70adfea2-7a22-4ddb-afd0-31649108899e", "fb2a5247-416e-424f-b797-69c681463d20", "ccdae5d8-972e-4159-899f-066cb222313c")},
    **{x: ("91fdfa00-434a-47b0-af31-34be3661978f", "Kiri Te Kanawa's 'Bist du bei mir' with the ECO, Barry Rose and Bowers-Broadbent: the #1 Bach Album and Baroque for Brides To Be reissue it (checker, run 35)")
       for x in ("340c7464-7eba-4bde-8592-620dc4f4acd1", "bd14aed7-39da-4cae-8f3d-1a92895face6")},
    "2cc69a6a-531c-48e5-a6a0-f42c3edb5a94": ("7ea12e7b-c36b-4f55-a370-5af18c44685a", "Emily Gray's 'Bist du bei mir': the Classical Brit Awards compilation reissues her 2002 recording (checker, run 35)"),
    "a1e082f2-3a01-4fad-84c7-8f49af08d260": ("4a19693b-2403-4caa-9c66-afc53c1ee301", "Guilleaume and Neumeyer's 'Bist du bei mir': the compilation reissues their Notebook songs; the 'piano' credit is the compilation's (checker, run 35)"),
})
OVERRIDE_BY_SNAPSHOT["schemelli"].update({
    "0c6881cc-6e18-4036-8cbd-8be15869cd8a": ({"movements": ['439:0', '440:0', '441:0', '442:0', '443:0', '444:0', '445:0', '446:0', '447:0', '448:0', '449:0', '450:0', '451:0', '452:0', '453:0', '455:0', '456:0', '457:0', '458:0', '459:0', '460:0', '461:0', '462:0', '463:0', '464:0', '465:0', '466:0', '467:0', '468:0', '469:0', '470:0', '471:0', '472:0', '474:0', '475:0', '476:0', '477:0', '478:0', '479:0', '480:0', '481:0', '482:0', '483:0', '484:0', '485:0', '486:0', '487:0', '488:0', '489:0', '491:0', '492:0', '493:0', '494:0', '495:0', '496:0', '498:0', '499:0', '500:0', '501:0', '502:0', '503:0', '505:0', '506:0', '507:0']},
        "Jelden's Schemelli songs: 'Ich bin ja, Herr, in deiner Macht' is linked in MusicBrainz to the four-part chorale BWV 345 (excluded there), so BWV 464 is added (checker, run 35)"),
    "f3f70dde-f6d7-4702-b684-6ac5f398a033": ({"performance_practice": "historical", "performers": [{"name": "Nathalie Stutzmann", "role": "contralto"},
            {"name": "Orfeo 55", "role": "orchestra"}, {"name": "Michele Pasotti", "role": "lute"}]},
        "Stutzmann sings and directs Orfeo 55, a period group; Pasotti is its lutenist (checker, run 35)"),
    "a8f81cea-5db8-4f82-965b-12bc2d81397c": ({"performance_practice": "historical"}, "Koopman with Jaap ter Linden (baroque cello): period continuo (checker, run 35)"),
    "476cb803-b220-47ad-bc04-b727db3a1542": ({"performance_practice": "historical"}, "Koopman with Jaap ter Linden (baroque cello): period continuo (checker, run 35)"),
    "9083bdb0-adb8-4539-bce2-3072d53e13c7": ({"notes": "Fennell's wind band: probably one of Alfred Reed's band transcriptions (of BWV 478 or 487); MusicBrainz links BWV 505. Kept as linked, with this note asking for a check."},
        "the track may be another song (checker, run 35)"),
    "0e07e866-bcf0-46ab-b62e-c53415ddb2f3": ({"notes": "MusicBrainz gives no roles: Rainer van Husen probably sings, with Konrad Hünteler (flute) and Kurt-Ludwig Forg (keyboard). Filed as an arrangement for the added flute."},
        "no credits; the flute is not in the songs' scoring (checker, run 35)"),
    "cbc3b8d6-65c9-4297-8819-94d3284c24fd": ({"arrangement": False}, "Hagegård with Öhrwall on the organ: the piano credit is the album's (checker, run 35)"),
    "9633f025-8686-4586-8883-51df606f87c3": ({"performers": [{"name": "Taverner Choir", "role": "choir"}, {"name": "Taverner Players", "role": "orchestra"},
            {"name": "Andrew Parrott", "role": "conductor"}]}, "the umbrella credit repeats the choir and players (checker, run 35)"),
    "4f99b883-7f6b-4919-8657-1430800d881e": ({"notes": "A choir's 'Ich steh an deiner Krippen hier': possibly the Christmas Oratorio chorale (BWV 248, no. 59) rather than the Schemelli song BWV 469; kept as MusicBrainz links it, with this note asking for a check."}, "choir on a Christmas album (checker, run 35)"),
    "a8490e10-0d33-49e8-bef8-ab71eec7cdce": ({"notes": "On a Notebook for Anna Magdalena Bach album: probably the 1725 Notebook's 'Dir, dir, Jehova, will ich singen', BWV 299; MusicBrainz links the Schemelli song BWV 452. Kept as MusicBrainz links it, with this note asking for a check."}, "Notebook album (checker, run 35)"),
    "94520382-cbe2-4a86-865e-3b887d7ba9f7": ({"notes": "On a Notebook for Anna Magdalena Bach album: probably the 1725 Notebook's 'Dir, dir, Jehova, will ich singen', BWV 299; MusicBrainz links the Schemelli song BWV 452. Kept as MusicBrainz links it, with this note asking for a check."}, "Notebook album (checker, run 35)"),
    "fc8b324a-4f7b-47fa-9144-2762f1285ef5": ({"notes": "On a Notebook for Anna Magdalena Bach album: probably the 1725 Notebook's 'Dir, dir, Jehova, will ich singen', BWV 299; MusicBrainz links the Schemelli song BWV 452. Kept as MusicBrainz links it, with this note asking for a check."}, "Notebook album (checker, run 35)"),
    "7b182424-f30c-4b9b-9658-617eea6dc45d": ({"notes": "On a Notebook for Anna Magdalena Bach album: probably the 1725 Notebook's 'Dir, dir, Jehova, will ich singen', BWV 299; MusicBrainz links the Schemelli song BWV 452. Kept as MusicBrainz links it, with this note asking for a check."}, "Notebook album (checker, run 35)"),
    "c31ba021-379e-4a29-8960-43530d6ec561": ({"notes": "On a Notebook for Anna Magdalena Bach album: probably the 1725 Notebook's 'Dir, dir, Jehova, will ich singen', BWV 299; MusicBrainz links the Schemelli song BWV 452. Kept as MusicBrainz links it, with this note asking for a check."}, "Notebook album (checker, run 35)"),
    "f80ee938-e0f6-4892-acd5-24131e20bcac": ({"notes": "On a Notebook for Anna Magdalena Bach album: probably the 1725 Notebook's 'Dir, dir, Jehova, will ich singen', BWV 299; MusicBrainz links the Schemelli song BWV 452. Kept as MusicBrainz links it, with this note asking for a check."}, "Notebook album (checker, run 35)"),
    "2be0ee18-1fe7-41b3-a7bf-e1928f1510b4": ({"performers": [{"name": "Calmus Ensemble Leipzig", "role": "choir"}], "notes": "A choir's 'Dir, dir, Jehova, will ich singen': possibly the four-part setting BWV 299; MusicBrainz links the Schemelli song BWV 452. Kept as MusicBrainz links it, with this note asking for a check."}, "choir (checker, run 35)"),
    "9385a4ee-0b3c-42cc-b145-6fd909be49c8": ({"notes": "A choir's 'Dir, dir, Jehova, will ich singen': possibly the four-part setting BWV 299; MusicBrainz links the Schemelli song BWV 452. Kept as MusicBrainz links it, with this note asking for a check."}, "choir (checker, run 35)"),
    "4f7acb1e-5e6c-4b2d-94c1-2df0c6a45db3": ({"notes": "A choir's 'Dir, dir, Jehova, will ich singen': possibly the four-part setting BWV 299; MusicBrainz links the Schemelli song BWV 452. Kept as MusicBrainz links it, with this note asking for a check."}, "choir (checker, run 35)"),
    "fd7839af-955d-4916-b8b1-a3f5e0571e1d": ({"notes": "A choir's 'Ich steh an deiner Krippen hier': possibly the Christmas Oratorio chorale (BWV 248, no. 59) rather than the Schemelli song BWV 469; kept as MusicBrainz links it, with this note asking for a check."}, "choir on a Christmas album (checker, run 35)"),
    "2096b20e-e4cb-4f63-9f0c-5d826f84fa92": ({"notes": "A choir's 'Ich steh an deiner Krippen hier': possibly the Christmas Oratorio chorale (BWV 248, no. 59) rather than the Schemelli song BWV 469; kept as MusicBrainz links it, with this note asking for a check."}, "choir on a Christmas album (checker, run 35)"),
    "92ecab76-3c11-4ee8-be74-03a8ae599bf9": ({"notes": "A choir's 'Ich steh an deiner Krippen hier': possibly the Christmas Oratorio chorale (BWV 248, no. 59) rather than the Schemelli song BWV 469; kept as MusicBrainz links it, with this note asking for a check."}, "choir on a Christmas album (checker, run 35)"),
    "8e045b1e-e72b-48b2-a824-797f94d29a3b": ({"notes": "A choir's 'Ich steh an deiner Krippen hier': possibly the Christmas Oratorio chorale (BWV 248, no. 59) rather than the Schemelli song BWV 469; kept as MusicBrainz links it, with this note asking for a check."}, "choir on a Christmas album (checker, run 35)"),
    "54b5041a-def5-4669-85ce-a04833201777": ({"notes": "A choir's 'Ich steh an deiner Krippen hier': possibly the Christmas Oratorio chorale (BWV 248, no. 59) rather than the Schemelli song BWV 469; kept as MusicBrainz links it, with this note asking for a check."}, "choir on a Christmas album (checker, run 35)"),
})
OVERRIDE_BY_SNAPSHOT["songs-arias"].update({
    "14e0b469-f46c-4220-92a3-d3258f428c1b": ({"performers": [{"name": "Capella Fidicinia Leipzig", "role": "ensemble"}, {"name": "Hans Grüß", "role": "conductor"},
            {"name": "Peter Schreier", "role": "tenor"}, {"name": "Gisela Burkhardt", "role": "soprano"}, {"name": "Werner Marschall", "role": "alto"},
            {"name": "Ekkehard Wagner", "role": "tenor"}, {"name": "Günther Schmidt", "role": "bass"}, {"name": "Walter Heinz Bernstein", "role": "harpsichord"},
            {"name": "Siegfried Pank", "role": "viola da gamba"}, {"name": "Achim Beyer", "role": "violone"}]},
        "Capella Fidicinia's Notebook set joined from its three releases; 'Grüss' and 'Grüß' are one conductor (checker, run 35)"),
    "91fdfa00-434a-47b0-af31-34be3661978f": ({"performers": [{"name": "Kiri Te Kanawa", "role": "soprano"}, {"name": "English Chamber Orchestra", "role": "orchestra"},
            {"name": "Barry Rose", "role": "conductor"}, {"name": "Christopher Bowers-Broadbent", "role": "organ"}]},
        "Te Kanawa's 'Bist du bei mir' joined from three releases (checker, run 35)"),
    "4a19693b-2403-4caa-9c66-afc53c1ee301": ({"arrangement": False}, "Guilleaume with Neumeyer on the harpsichord (checker, run 35)"),
    "11e39772-beaa-47c5-9acd-6519ea903043": ({"performance_practice": "historical", "performers": [{"name": "Lorraine Hunt", "role": "soprano"},
            {"name": "David Bowles", "role": "cello"}, {"name": "Nicholas McGegan", "role": "harpsichord"}]},
        "McGegan's Notebook (1990): period players; roles from the track credits (checker, run 35)"),
    "fb6ecb2c-b596-47b8-bd66-3ba06205f7fc": ({"performers": [{"name": "Plácido Domingo", "role": "tenor"}, {"name": "Sissel", "role": "voice"},
            {"name": "Orchestra Sinfonica di Milano Giuseppe Verdi", "role": "orchestra"}, {"name": "Marcello Viotti", "role": "conductor"}]},
        "Domingo's Sacred Songs: the performers in the track credits (checker, run 35)"),
    "a272c40c-44a6-4235-8ebf-d307ad620030": ({"performers": [{"name": "Academy of Ancient Music", "role": "orchestra"}, {"name": "Emma Kirkby", "role": "soprano"},
            {"name": "Christopher Hogwood", "role": "conductor"}]}, "Hogwood directs (checker, run 35)"),
    "eb33987c-19c7-46fe-8c69-c1d6914249a8": ({"performers": [{"name": "Alison Balsom", "role": "trumpet"}, {"name": "Mark Caudle", "role": "viola da gamba"},
            {"name": "Alastair Ross", "role": "chamber organ"}]}, "the credit spells Alastair Ross (checker, run 35)"),
    "a78235bb-9b89-4738-b017-d93804698712": ({"notes": "MusicBrainz gives no roles: Rainer van Husen probably sings, with Konrad Hünteler (flute) and Kurt-Ludwig Forg (keyboard). Filed as an arrangement for the added flute."},
        "no credits; the flute is not in the song's scoring (checker, run 35)"),
})

def _dumper():
    class D(yaml.SafeDumper):
        pass
    D.add_representer(Flow, lambda d, v: d.represent_sequence("tag:yaml.org,2002:seq", v, flow_style=True))
    D.add_representer(FlowDict, lambda d, v: d.represent_mapping("tag:yaml.org,2002:map", v.items(), flow_style=True))
    D.add_representer(type(None), lambda d, _: d.represent_scalar("tag:yaml.org,2002:null", "null"))
    return D


def norm(name: str) -> str:
    s = re.sub(r"[‐-―'’]", " ", name.split(",")[0])
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode().lower()
    s = re.sub(r"[^a-z ]+", " ", s)
    s = " ".join(s.split())
    return ALIASES.get(s, s)


def slug_for(rec: dict) -> str:
    """Full performer name as a slug; falls back to the MusicBrainz artist ID for non-Latin names, including
    ones that mix in a few Latin look-alike letters (Cyrillic with Latin e and o), which would slug to junk."""
    name = rec["performers"][0]["name"]
    s = norm(name).replace(" ", "-")
    if any(ch.isalpha() and "LATIN" not in unicodedata.name(ch, "") for ch in name):
        s = ""
    if not s:
        artist = (rec.get("musicbrainz") or {}).get("artist", "")
        s = f"artist-{artist[:8]}" if artist else "unknown"
    return s


def year(s) -> int | None:
    return int(str(s)[:4]) if s else None


def movement_names() -> dict[str, list[str]]:
    return {w["bwv"]: w["movements"] for _, w in load("works")}


PAIRED = re.compile(r"^(?:[IVXL]+\.\s*)?(\w+?)t? II(?: - .*da capo| ou .*)?$")


def second_dance(first: str, second: str) -> bool:
    """Whether `second` is the second of a pair of dances whose first is `first`: "Menuet II" after "Menuet I",
    "VII. Bourrée II - Bourrée I da capo" after "VI. Bourrée I", "Passepied II …" after "Passepied I en Rondeau".
    A second dance that stands on its own ("Courante II avec deux Doubles") does not match."""
    if second.endswith(" II") and first == second[:-1]:
        return True
    m = PAIRED.match(second)
    return bool(m) and re.match(rf"^(?:[IVXL]+\.\s*)?{re.escape(m.group(1))}t? I\b", first) is not None


def expand(c: dict, bwvs: list[str], moves: dict[str, list[str]]) -> dict:
    """Snapshot rows are compact; turn one into the shape the importer works with.

    Row keys: n performer names, a artist MBIDs, y recording years, m one bitmask
    per work in snapshot order (bit i = movement i present), f first release year,
    l live, t artist types (Person, Orchestra …) in the order of a,
    ins instruments credited, roles {performer: instrument}, pl places
    recorded at, r [release MBID, title], rep representative recording MBID.
    """
    # Masks were built with JavaScript bitwise operators, which are signed 32-bit:
    # a work with 32 movements all present comes out as -1. Undo that.
    masks = [int(x) % 2**32 if int(x) < 0 else int(x) for x in c["m"].split(",")]
    mv = []
    for bwv, mask in zip(bwvs, masks):
        if mask >> len(moves[bwv]):
            raise SystemExit(f"Row {c['rep']}: BWV {bwv} has more movements in MusicBrainz than in data/works/{bwv}.yaml")
        names = moves[bwv]
        have = {i for i in range(len(names)) if mask >> i & 1}
        # Paired dances (Menuet I / Menuet II) are often one track in MusicBrainz,
        # linked only to the first: count the second as recorded too.
        have |= {i for i in range(1, len(names)) if i - 1 in have and second_dance(names[i - 1], names[i])}
        # Movements that rarely get a track of their own: the two-chord Adagio of Brandenburg
        # No. 3 is usually joined to a neighbouring track. Count it when both outer movements are there.
        for i, needs in IMPLIED.get(bwv, {}).items():
            if all(n in have for n in needs):
                have.add(i)
        mv += [f"{bwv}:{i}" for i in sorted(have)]
    return {
        "names": c["n"], "ids": c["a"], "types": c.get("t") or [],
        "years": [y for y in c["y"] if int(y) >= 1888], "mv": mv,  # MusicBrainz date typos (1107 for 1991)
        "firstRelease": c.get("f"), "live": bool(c.get("l")),
        "ins": c.get("ins") or [], "roles": c.get("roles") or {},
        "places": [PLACE_FIXES.get(x, x) for x in c.get("pl") or []],
        "releases": [{"id": c["r"][0], "title": c["r"][1]}] if c.get("r") else [],
        "repId": c["rep"], "recIds": [c["rep"]],
    }


def keyboard_soloist(c: dict, native: set[str]) -> dict:
    """Keyboard works: an orchestra and conductor credited with a pianist or harpsichordist (an encore at a
    concerto concert) file the recording under the keyboard player alone."""
    types = c.get("t") or []
    roles = c.get("roles") or {}
    if not any(t in GROUP_TYPES for t in types):
        return c
    keep = [i for i, n in enumerate(c["n"]) if INSTRUMENTS.get((roles.get(n) or "").lower()) in native
            and i < len(types) and types[i] == "Person"]
    if len(keep) != 1:
        return c
    i = keep[0]
    return {**c, "n": [c["n"][i]], "a": [c["a"][i]], "t": [types[i]], "roles": {c["n"][i]: roles[c["n"][i]]},
            "ins": [x for x in c.get("ins") or [] if x.lower() not in NOT_INSTRUMENTS] or c.get("ins")}


def instrument_of(perf: dict, native: set[str]) -> tuple[str, list[str], dict]:
    """Main instrument, other instruments credited, and per-performer roles.

    The main instrument is the first credited one the music was written for;
    failing that, the first credited instrument of any kind.
    """
    roles = {k: v.lower() for k, v in perf["roles"].items()}
    credits = [i for i in perf["ins"] if i.lower() not in NOT_INSTRUMENTS]
    if not credits:
        return "unknown", [], roles
    mapped = [(i, INSTRUMENTS.get(i.lower(), "other")) for i in credits]
    main = next((m for _, m in mapped if m in native), None)
    if main is None and len({m for _, m in mapped}) >= 3:
        return "ensemble", [], roles  # a string trio or similar group arrangement
    main = main or mapped[0][1]
    main_label = next(i for i, m in mapped if m == main)
    others = [i for i, m in mapped if i != main_label and m != main]
    return main, others, roles


def in_scoring(instrument: str, scoring: str) -> bool:
    """Whether a credited instrument is one the work is written for (scoring text of data/works/)."""
    i, sc = instrument.lower(), scoring.lower()
    # Continuo keyboards count; plain "strings" does not, so a violinist or cellist alone on a suite (the Air
    # with piano) is a transcription, while the violinist named in a violin concerto's scoring is a soloist.
    if re.search(r"harpsichord|organ|cembalo", i) and "continuo" in sc:
        return True
    word = re.sub(r"^(baroque|natural|piccolo|transverse|french) ", "", i).split(" ")[0].rstrip("s")
    return bool(word) and word in sc


def ensemble_of(perf: dict, scoring: str = "") -> tuple[str, str, bool, list[str]]:
    """For an ensemble work: instrument, performance practice, arrangement, instruments to mention."""
    roles = {v.lower() for v in perf["roles"].values()}
    ins = [i.lower() for i in perf["ins"]]
    names = " ".join(perf["names"])
    group = (any(t in GROUP_TYPES for t in perf["types"]) or roles & {"conductor", "orchestra"}
             or len(perf["names"]) >= 3 or len(set(ins)) >= 3 or bool(GROUP_NAME.search(names)))
    arranged = [i for i in perf["ins"] if ARRANGED.search(i)]
    if scoring and group:
        played = {m.split(":")[0] for m in perf["mv"]}
        if len(played) == 1:  # with several works, the album's credits may belong to the other one
            own = SCORINGS.get(next(iter(played)), "")
            arranged += [i for i in perf["ins"] if OBBLIGATO.search(i) and not in_scoring(i, own)]
    played = {m.split(":")[0] for m in perf["mv"]}
    keyboard_solo = bool(played) and all(KEYBOARD_SOLO.match(SCORINGS.get(b, "")) for b in played)
    kb_credit = any(INSTRUMENTS.get(i) in KEYBOARD for i in ins)
    single = len(played) == 1 or all(SCORINGS.get(b, "").lower().startswith("harpsichord") for b in played)
    if keyboard_solo and group and not kb_credit and single:
        # A keyboard concerto with a violin, oboe or other melody soloist and no keyboard credited: one of the
        # reconstructions for the lost original instrument (BWV 1052R, 1056R, 1060R …).
        arranged += [i for i in perf["ins"] if RECONSTRUCTED_SOLO.search(i) and i not in arranged
                     and not any(in_scoring(i, SCORINGS.get(b, "")) for b in played)]
    if keyboard_solo and "organ" in {INSTRUMENTS.get(i) for i in ins} and not {INSTRUMENTS.get(i) for i in ins} & {"harpsichord", "piano", "fortepiano"}:
        arranged += [i for i in perf["ins"] if INSTRUMENTS.get(i.lower()) == "organ" and i not in arranged]  # organ for harpsichord
    release = " ".join(r["title"] for r in perf["releases"])
    if (arranged or ARRANGED_NAMES.search(names) or "Choir" in perf["types"] or ARRANGED_RELEASES.search(release)
            or (scoring and ARRANGED_GROUP_NAMES.search(perf["names"][0]))):
        main = "ensemble" if group else (INSTRUMENTS.get(ins[0], "other") if ins else "unknown")
        return main, "unknown", True, arranged
    if group:
        period = (any(PERIOD_INSTRUMENT.search(i) for i in ins) or bool(PERIOD_ENSEMBLE.search(names))
                  or bool(PERIOD_RELEASE.search(release))) \
            and not MODERN_ENSEMBLE.search(perf["names"][0])
        credited = {INSTRUMENTS.get(i) for i in ins}
        modern = keyboard_solo and "piano" in credited and not credited & HISTORICAL  # a piano soloist (plan note)
        return "ensemble", "historical" if period else "modern" if modern else "unknown", False, []
    if ins:
        main = INSTRUMENTS.get(ins[0], "other")
        if keyboard_solo and all(INSTRUMENTS.get(i) in set(KEYBOARD) - {"organ"} for i in ins):
            # Keyboard concertos: a harpsichordist or pianist credited alone is the soloist of a concerto
            # performance whose orchestra is not credited, except a pianist in a slow middle movement alone
            # (the Largo of BWV 1056 and others circulate as solo piano pieces).
            only_middle = all(m.split(":")[1] == "1" for m in perf["mv"])
            if main == "piano" and only_middle:
                return main, "unknown", True, []
            release_period = main != "piano" and bool(PERIOD_RELEASE.search(release))
            return "ensemble", "modern" if main == "piano" else "historical" if release_period else "unknown", False, []
        if scoring:
            # One or two players with credits: soloists named on a compilation when every instrument credited
            # is in the work's scoring (a trumpeter in Brandenburg No. 2); otherwise a transcription.
            if all(in_scoring(i, scoring) for i in ins) and not all(INSTRUMENTS.get(i) in KEYBOARD for i in ins):
                return "ensemble", "unknown", False, []
            return main, "unknown", True, []
        bwvs = {m.split(":")[0] for m in perf["mv"]}
        if main in KEYBOARD and bwvs - {"1050"}:
            return main, "unknown", True, []
        return "ensemble", "unknown", False, []
    return "unknown", "unknown", False, []


def works_block(perf: dict, bwvs: list[str], moves: dict[str, list[str]]) -> list:
    out = []
    have = set(perf["mv"])
    for bwv in bwvs:
        idx = [i for i in range(len(moves[bwv])) if f"{bwv}:{i}" in have]
        if not idx:
            continue
        if len(idx) == len(moves[bwv]):
            out.append(FlowDict(bwv=bwv, complete=True))
        else:
            out.append(FlowDict(bwv=bwv, complete=False, movements=Flow(moves[bwv][i] for i in idx)))
    return out


# Vocal works (run 22): a compilation linked in MusicBrainz to the whole work ("Laudate Dominum: famous arias and
# choruses") holds a selection, not the complete work, but which movements is not known. A release whose title
# names no large vocal work is such a compilation: the file keeps the whole work and says so in the notes.
VOCAL_RELEASE = re.compile(r"magnificat|messe|\bmass\b|missa|passion|oratori|bwv\s*\d|motet|\bmasses\b|sacred music in latin|"
                           r"kantat|cantat|\bcomplete\b|bach edition|bach 333", re.I)
SELECTION_NOTE = "Linked to the whole work in MusicBrainz on a compilation: probably a selection of movements."


# A release that names the work but calls itself highlights (run 23: "Johannes Passion: Highlights", "Johannes-Passion,
# Cross Section") is a selection too.
HIGHLIGHTS_RELEASE = re.compile(r"highlights?|cross[- ]section|querschnitt|ausz[üu]ge|excerpts?|extraits", re.I)


def vocal_selection(perf: dict, works: list, moves: dict[str, list[str]] | None = None) -> bool:
    # A single-movement work (BWV 118, the Sanctus settings) linked whole is the whole work (run 25).
    works = [w for w in works if moves is None or len(moves.get(w["bwv"], [])) != 1]
    return bool(perf["releases"]) and any(w["complete"] for w in works) \
        and (not any(VOCAL_RELEASE.search(r["title"]) for r in perf["releases"])
             or all(HIGHLIGHTS_RELEASE.search(r["title"]) for r in perf["releases"]))


# Versions of one work that can share a snapshot: later version -> earlier version.
VERSIONS = {"243": "243a"}


def mb_links(perf: dict) -> list[dict]:
    links = [{"platform": "musicbrainz", "kind": "release",
              "url": f"https://musicbrainz.org/release/{r['id']}", "title": r["title"]} for r in perf["releases"]]
    if not links:
        links.append({"platform": "musicbrainz", "kind": "page",
                      "url": f"https://musicbrainz.org/recording/{perf['repId']}", "title": None})
    return links


def help_items(rec: dict, same_performer: int) -> list[str]:
    items = []
    if not rec["recorded"]["years"]:
        items.append("Recording year")
        if same_performer > 1:
            items.append("Check whether this is the same performance as another entry by this performer")
    if not rec["recorded"]["place"]:
        items.append("Recording place")
    if rec["instrument"] == "unknown":
        items.append("Instrument (MusicBrainz has no instrument credit)")
    if not any(l["platform"] != "musicbrainz" for l in rec["links"]):
        items.append("Streaming links (Spotify, Apple Music, YouTube …)")
    return items


TYPE_ROLE = {"Orchestra": "orchestra", "Choir": "choir", "Group": "ensemble"}


def is_group(perf: dict) -> bool:
    roles = {v.lower() for v in perf["roles"].values()}
    ins = {i.lower() for i in perf["ins"]}
    return bool(any(t in GROUP_TYPES for t in perf["types"]) or roles & {"conductor", "orchestra"}
                or len(perf["names"]) >= 3 or len(ins) >= 3)


def period_group(perf: dict) -> bool:
    # Run 23: the ensemble can be credited only in the track relationships (roles), not the artist credit.
    return (any(PERIOD_INSTRUMENT.search(i.lower()) for i in perf["ins"])
            or bool(PERIOD_ENSEMBLE.search(" ".join(perf["names"])))
            or bool(PERIOD_ENSEMBLE.search(" ".join(perf["roles"])))) and not MODERN_ENSEMBLE.search(perf["names"][0])


def arranged_credits(perf: dict) -> list[str]:
    return [i for i in perf["ins"] if ARRANGED.search(i)]


# Vocal works (run 27): roles that are voices or performing groups. A performance with none of them, only
# instrumental soloists (an organist's or pianist's Sinfonia of BWV 29, an oboist's Sinfonia of BWV 12, organ with
# trumpets and timpani), plays a transcription. A piano anywhere is one too: no Bach vocal work has a piano.
VOCAL_ROLES = re.compile(r"soprano|alto|tenor|bass(?!oon)|baritone|counter|treble|voice|vocal|choir|chorus|"
                         r"orchestra|ensemble|conductor", re.I)
VOCAL_PIANO = re.compile(r"(?<!forte)piano(?!forte)", re.I)
# Vocal works (run 27): release titles that name a transcription or a crossover work built on the music.
VOCAL_ARRANGED_RELEASES = re.compile(r"transkription|transcription|p.rt .ber bach|apocalypse live", re.I)


def vocal_of(perf: dict) -> tuple[str, str, bool, list[str]]:
    """Vocal works: choir, orchestra and soloists are all native; only jazz, pop and the like are arrangements."""
    arranged = arranged_credits(perf)
    titles = " ".join(r["title"] for r in perf["releases"])
    roles = [v for v in perf["roles"].values()]
    no_voices = (bool(roles) and not any(VOCAL_ROLES.search(v) for v in roles)
                 and not any(t in GROUP_TYPES for t in perf["types"]))
    piano = [v for v in roles + perf["ins"] if VOCAL_PIANO.search(v)]
    # Release titles too (run 22): trumpet excerpt lessons and film-song albums take single arias.
    if SONG_MODE[0] and not any(t == "Choir" for t in perf["types"]) and not any(SINGING_ROLES.search(v) for v in roles) \
            and (not roles and not perf["ins"] or set(perf["types"]) & {"Orchestra"} or "orchestra" in [r.lower() for r in roles]):
        no_voices = True  # run 35: see SONG_SNAPSHOTS
    if SONG_MODE[0] and (set(perf["types"]) & {"Orchestra"} or "orchestra" in [r.lower() for r in roles]) \
            and not period_group(perf) and not SONG_CONTINUO_GROUPS.search(" ".join(perf["names"])):
        no_voices = True  # run 35: a modern orchestra accompanying a song plays an orchestration (Te Kanawa, Domingo, Kowalski)
    if arranged or piano or no_voices or ARRANGED_NAMES.search(" ".join(perf["names"])) \
            or ARRANGED_RELEASES.search(titles) or VOCAL_ARRANGED_RELEASES.search(titles):
        arranged = arranged + [c for c in piano if c not in arranged]
        return "voices-and-instruments", "unknown", True, arranged
    return "voices-and-instruments", "historical" if period_group(perf) else "unknown", False, []


def chamber_of(perf: dict, lead: list[str]) -> tuple[str, str, bool, list[str]]:
    """Chamber works: `lead` is the solo part's instrument family, the written instrument first.

    Another orchestral instrument on the solo part (cello for gamba, recorder for flute) is filed as that
    instrument, not as an arrangement; keyboard and other continuo credits alone don't name the solo part.
    """
    arranged = arranged_credits(perf)
    mapped = [INSTRUMENTS.get(i.lower(), "other") for i in perf["ins"] if i.lower() not in NOT_INSTRUMENTS]
    if len(perf["names"]) == 1 and mapped and all(m in CONTINUO and m not in lead for m in mapped):
        # One player credited only with a keyboard or continuo instrument (a pianist's Siciliano, a gambist's
        # flute Partita): the solo part is played on it, arranged.
        return mapped[0], "unknown", True, []
    if not arranged and any(m in lead for m in mapped):
        arranged = [i for i in perf["ins"] if CHAMBER_ARRANGED.search(i)]
    if arranged or ARRANGED_NAMES.search(" ".join(perf["names"])):
        # The solo part on its own instrument with an arranged accompaniment (violin with guitar continuo) is
        # filed under the solo instrument.
        played = next((m for m in mapped if m in lead), None)
        return (played or ("ensemble" if is_group(perf) else INSTRUMENTS.get(arranged[0].lower(), "other")
                           if arranged else "unknown"), "unknown", True, arranged)
    if lead == ["ensemble"]:
        names = perf["names"]
        if any(TRAVERSO_PLAYERS.search(n) or CHAMBER_PERIOD_PLAYERS.search(n) for n in names) or period_group(perf):
            return "ensemble", "historical", False, []
        main = "ensemble"
    else:
        main = next((m for m in mapped if m in lead), None) \
            or next((m for m in mapped if m not in CONTINUO and m != "other"), None) \
            or ("other" if any(CHAMBER_OTHER_SOLO.search(i) for i in perf["ins"]) else None) \
            or (lead[0] if perf["ins"] or len(perf["names"]) > 1 else "unknown")
    if main not in lead and main not in ("unknown", "ensemble"):
        # Any instrument outside the solo part's family (a flute or recorder in a violin sonata, a violoncello
        # piccolo, a harp): an arrangement.
        return main, "unknown", True, [i for i in perf["ins"]
                                       if INSTRUMENTS.get(i.lower(), "other") not in {*lead, *CONTINUO}]
    if main == "flute" and TRAVERSO_PLAYERS.search(" ".join(perf["names"])):
        main = "traverso"
    # Another instrument of the solo part's family than the written one (cello or viola for the gamba) is
    # filed as itself with practice modern, unless a period instrument or group says otherwise (plan note).
    substitute = main in lead[1:] and main not in HISTORICAL_LEAD
    practice = ("historical" if main in HISTORICAL_LEAD or period_group(perf)
                else "modern" if "piano" in mapped or substitute else "unknown")
    return main, practice, False, []


def name_key(name: str) -> str:
    """A name as compared across credits (run 22): "Sir John Eliot Gardiner" is "John Eliot Gardiner", King’s is
    King's, "St. Martin" is "St Martin", and the Unicode hyphen MusicBrainz uses (Bach‐Collegium) is a hyphen."""
    s = name.lower().replace("’", "'").replace("‐", "-").replace("‑", "-")
    s = re.sub(r"^(sir|dame|lord|dr\.?|prof\.?)\s+", "", s)
    s = re.sub(r"\bst\.", "st", s)
    return " ".join(s.split())


def from_perf(perf: dict, bwvs: list[str], moves: dict[str, list[str]], native: set[str], same_performer: int,
              mode: str = "classic", lead: list[str] | None = None, scoring: str | None = None) -> dict:
    ensemble_work = mode in ("ensemble", "vocal", "chamber") or (mode == "open" and is_group(perf))
    if ensemble_work:
        instrument, practice, arranged, mention = (
            vocal_of(perf) if mode == "vocal" else chamber_of(perf, lead or []) if mode == "chamber"
            else ensemble_of(perf, scoring or ""))
        others, roles = [], {k: v.lower() for k, v in perf["roles"].items()}
    else:
        instrument, others, roles = instrument_of(perf, native)
        if mode == "organ" and instrument == "unknown" and len(perf["names"]) == 1 \
                and not (set(perf.get("types") or []) & GROUP_TYPES or GROUP_NAME.search(perf["names"][0])) \
                and not (ARRANGED_NAMES.search(perf["names"][0])
                         or ARRANGED_RELEASES.search(" ".join(r["title"] for r in perf["releases"]))):
            # A lone performer of an organ work, with no instrument credit, is an organist, unless the name or the
            # release is a crossover one (Loussier, Bachbusters, a remix album): that stays "unknown", arranged.
            instrument = "organ"
        if mode == "open":
            others = [i for i in others if ARRANGED.search(i)]
            played = {INSTRUMENTS.get(i.lower()) for i in perf["ins"]} & native
            if len(perf["names"]) >= 2 and len(played) >= 2:
                instrument = "ensemble"  # a duo of different instruments (flute and keyboard in the trio sonata)
    solo = len(perf["names"]) == 1
    performers = []
    types = perf.get("types") or []
    # A credit in another script than the role list (정경화 credited, "Kyung-Wha Chung" in the roles): when one name
    # and one role are left unmatched, they belong together.
    by_key = {name_key(k): v for k, v in roles.items()}
    lost = [n for n in perf["names"] if not (roles.get(n.lower()) or roles.get(n) or by_key.get(name_key(n)))]
    spare = [k for k in roles if name_key(k) not in {name_key(n) for n in perf["names"]}]
    for i, name in enumerate(perf["names"]):
        role = roles.get(name.lower()) or roles.get(name) or by_key.get(name_key(name))
        if role in NOT_INSTRUMENTS:
            role = None  # "solo": the instrument is named below
        if not role and len(lost) == 1 and len(spare) == 1:
            role = roles[spare[0]]
        if not role and i < len(types) and types[i] in TYPE_ROLE:
            role = TYPE_ROLE[types[i]]
        if not role:
            role = instrument.replace("-", " ") if solo and instrument not in ("unknown", "other", "ensemble") else "performer"
        if any(name_key(p["name"]) == name_key(name) for p in performers):
            continue  # the same performer credited twice under two spellings (King's and King’s College)
        performers.append({"name": name, "role": role})
    # One person credited in two scripts when both names have their own role (run 29): keep the Latin name, with
    # the more specific role.
    performers = same_person(performers)
    if mode == "vocal":
        # The choir, orchestra and conductor of a vocal work credited only in the relationships (King's College
        # Choir on Ledger's 1976 recording) are performers too.
        for k in spare:
            if roles[k] in ("choir", "orchestra", "conductor") and not any(name_key(p["name"]) == name_key(k) for p in performers):
                performers.append({"name": k, "role": roles[k]})
        # Run 30: the conductor credited only in the relationships, in another script (鈴木雅明), is added here,
        # after the first same_person pass, so the pass runs again.
        performers = same_person(performers)
    rec = {
        "id": "",
        "performers": performers,
        "instrument": instrument,
        "performance_practice": "historical" if instrument in HISTORICAL else "modern" if instrument in MODERN else "unknown",
        "arrangement": instrument not in native | {"unknown"} or bool(others),
        "recorded": {"years": Flow(sorted(perf["years"])), "place": "; ".join(dict.fromkeys(perf["places"])) or None},
        # A first release before the recording year is a wrong date on one side: leave the release year open.
        "released": None if perf["years"] and (year(perf.get("firstRelease")) or 9999) < min(perf["years"])
        else year(perf.get("firstRelease")),
        "original_label": None,
        "works": works_block(perf, bwvs, moves),
        "links": mb_links(perf),
        "status": "draft",
        "musicbrainz": {**({"artist": perf["ids"][0]} if perf["ids"][0] else {}), "recordings": Flow(sorted(set(perf["recIds"])))},
        "help_wanted": [],
        "notes": "Live recording." if perf.get("live") else None,
    }
    if ensemble_work:
        rec["performance_practice"] = practice
        rec["arrangement"] = arranged
        others = mention
        if mode == "chamber" and lead == ["ensemble"] and not arranged:
            # Checked against the scoring of the works the row plays when it plays only one: on a mixed row the
            # credits are the album's, so a violin for BWV 1038 says nothing about BWV 1039.
            played = {m.split(":")[0] for m in perf["mv"]}
            scoring = SCORINGS.get(next(iter(played)), "").lower() if len(played) == 1 else None
            foreign = [] if scoring is None else [
                i for i in perf["ins"] if INSTRUMENTS.get(i.lower()) in TRIO_MELODY
                and TRIO_MELODY[INSTRUMENTS[i.lower()]] not in scoring]
            if foreign:
                rec["performance_practice"], rec["arrangement"], others = "unknown", True, foreign
        if mode == "open" and not arranged and (any(OPEN_ARRANGED.search(i) for i in perf["ins"])
                                                 or OPEN_ARRANGED_NAMES.search(" ".join(perf["names"]))):
            rec["performance_practice"], rec["arrangement"] = "unknown", True
            others = [i for i in perf["ins"] if OPEN_ARRANGED.search(i)]
    elif mode == "open":
        rec["arrangement"] = instrument == "other" and bool(arranged_credits(perf)) \
            or bool(ARRANGED_NAMES.search(" ".join(perf["names"])))
        lead_arranged = [i for i in perf["ins"] if OPEN_ARRANGED.search(i)]
        if lead_arranged and not rec["arrangement"]:  # a recorder with harpsichord, as in the group rule above
            rec["instrument"] = INSTRUMENTS.get(lead_arranged[0].lower(), "other")
            rec["performance_practice"], rec["arrangement"] = "unknown", True
            others = [i for i in perf["ins"] if i != lead_arranged[0]]
    elif mode == "keyboard":
        # A solo keyboard work played by an orchestra or group with no keyboard credited, by a crossover name, or
        # on a soundtrack, relaxation or lesson album is an arrangement (Hooked on Classics, coffee-time albums).
        release = " ".join(r["title"] for r in perf["releases"])
        # Another keyboard credited alongside (often from another track of the album) is not an arrangement.
        rec["arrangement"] = instrument not in native | {"unknown"} or any(
            INSTRUMENTS.get(i.lower()) not in native for i in others)
        group_only = (any(t in GROUP_TYPES for t in types) or bool(GROUP_NAME.search(perf["names"][0]))) \
            and instrument not in native
        if group_only and instrument != "unknown":
            rec["instrument"], rec["performance_practice"] = "ensemble", "unknown"  # a string orchestra arrangement
        if instrument == "unknown" and len(perf["names"]) == 1:
            named = KEYBOARD_RELEASE.search(release)  # "Partitas pour clavecin", "Bach Piano Music"
            if named:
                rec["instrument"] = INSTRUMENTS.get(kw := (named.group(1) or named.group(2)).lower()) or INSTRUMENTS_EXTRA[kw]
                rec["performance_practice"] = "historical" if rec["instrument"] in HISTORICAL else "modern"
        if group_only or ARRANGED_NAMES.search(" ".join(perf["names"])) or ARRANGED_RELEASES.search(release):
            rec["arrangement"] = True
        melody = [i for i in others if INSTRUMENTS.get(i.lower()) not in (None, *KEYBOARD)]
        if melody:  # a cello or violin with the keyboard: a transcription led by the melody instrument
            rec["instrument"], rec["performance_practice"] = INSTRUMENTS[melody[0].lower()], "unknown"
            others = [i for i in others if i != melody[0]] + [i for i in perf["ins"] if INSTRUMENTS.get(i.lower()) == instrument]
    elif mode == "organ":
        # Organ works (plan note): an orchestra, band or other group with no organ credited plays an orchestration
        # (Karajan's BWV 546, a brass band's Dorian Toccata); crossover names and release words as for keyboard.
        release = " ".join(r["title"] for r in perf["releases"])
        group_only = (bool(set(types) & GROUP_TYPES) or bool(roles_set := {v.lower() for v in perf["roles"].values()}) and
                      bool(roles_set & {"conductor", "orchestra"}) or bool(GROUP_NAME.search(perf["names"][0]))) \
            and instrument != "organ"
        if group_only:
            rec["instrument"], rec["performance_practice"], rec["arrangement"] = "ensemble", "unknown", True
        # Only off the organ: an organist on a sampler is still the organ work ("suzuki" in the release words
        # means the violin method, not Masaaki Suzuki's organ albums).
        if instrument != "organ" and (ARRANGED_NAMES.search(" ".join(perf["names"])) or ARRANGED_RELEASES.search(release)):
            rec["arrangement"] = True
    elif mode == "lute":
        names = " ".join(perf["names"])
        release = " ".join(r["title"] for r in perf["releases"])
        # The first performer's own credit names the instrument (an album crediting organ and harpsichord players too).
        own = INSTRUMENTS.get((roles.get(perf["names"][0].lower()) or roles.get(perf["names"][0]) or "").lower())
        if own in native:
            instrument = own
        family = next((i for i in perf["ins"] if LUTE_FAMILY.search(i)), None)
        if instrument == "other" and family:
            instrument = "lute"
            rec["notes"] = ((rec["notes"] or "") + f" Played on {family}.").strip()
            if solo:
                performers[0]["role"] = family
        if instrument == "unknown" and solo and GUITAR_RELEASE.search(release) and not LUTE_RELEASE.search(release):
            instrument = "guitar"
        rec["instrument"] = instrument
        others = [i for i in perf["ins"] if INSTRUMENTS.get(i.lower()) not in native | set(KEYBOARD)
                  and not LUTE_FAMILY.search(i) and i.lower() not in NOT_INSTRUMENTS]
        rec["arrangement"] = instrument not in native | {"unknown"} or bool(others) \
            or bool(ARRANGED_NAMES.search(re.sub(r"guitar|gitarr", "", names, flags=re.I))) \
            or bool(LUTE_ARRANGED_NAMES.search(names)) or bool(ARRANGED_RELEASES.search(release)) \
            or len(perf["names"]) >= 2  # a guitar duo, or a lute with recorder: these are solo works
        rec["performance_practice"] = ("modern" if instrument == "guitar"  # decided 28 Oct 2026: guitar is native
                                       else "historical" if instrument in HISTORICAL | {"lute"}
                                       else "modern" if instrument in MODERN else "unknown")
    if rec["arrangement"]:
        rec["arranger"] = None
        if instrument == "other" and perf["ins"]:
            rec["notes"] = ((rec["notes"] or "") + f" Played on {', '.join(perf['ins'][:3])}.").strip()
        elif others:
            rec["notes"] = ((rec["notes"] or "") + f" With {', '.join(others[:3])}.").strip()
    if mode == "vocal" and vocal_selection(perf, rec["works"], moves):
        rec["notes"] = ((rec["notes"] or "") + " " + SELECTION_NOTE).strip()
    rec["help_wanted"] = help_items(rec, same_performer)
    return rec


def same_person(performers: list) -> list:
    """Drop the second credit of one person named in two scripts (SAME_PERSON), keeping the more specific role,
    and the later credits of one group named in two ways (GROUP_ALIASES): the first one credited stays, so no
    file changes its name."""
    out = [dict(p) for p in performers]
    for alias, canon in SAME_PERSON.items():
        a = next((p for p in out if p["name"] == alias), None)
        c = next((p for p in out if name_key(p["name"]) == name_key(canon)), None)
        if a and c:
            if c["role"] == "performer":
                c["role"] = a["role"]
            out.remove(a)
    for names in GROUP_ALIASES:
        keys = {name_key(n) for n in names}
        hits = [p for p in out if name_key(p["name"]) in keys]
        for p in hits[1:]:
            if hits[0]["role"] == "performer":
                hits[0]["role"] = p["role"]
            out.remove(p)
    return out


def merge(old: dict, new: dict, sibling: bool = False) -> dict:
    """Fill gaps in an existing file from MusicBrainz without overwriting anything."""
    out = dict(old)
    if old.get("performers"):
        out["performers"] = same_person(old["performers"])  # run 29: Suzuki in Latin and Japanese script
    out["recorded"] = dict(old.get("recorded") or {})
    years = out["recorded"].get("years") or new["recorded"]["years"]
    out["recorded"]["years"] = Flow(years)
    if not out["recorded"].get("place"):
        out["recorded"]["place"] = new["recorded"]["place"]
    if out.get("released") is None:
        out["released"] = new["released"]
    if out.get("instrument") in (None, "unknown") and new["instrument"] != "unknown":
        out["instrument"] = new["instrument"]
        if out.get("performance_practice") in (None, "unknown"):
            out["performance_practice"] = new["performance_practice"]
    out["works"] = [FlowDict(w, **({"movements": Flow(w["movements"])} if "movements" in w else {})) for w in old["works"]]
    # Works the file does not list yet are added when the file is one of this snapshot's (run 26: BWV 210,
    # collected a day after the other secular cantatas, on discs already filed); the works it lists are left
    # as they are, and a file of another collection that a recording matched keeps its works.
    have = {w["bwv"] for w in old["works"]}
    if have & SNAPSHOT_BWVS or sibling:  # run 30: or a file of another part of the same collection (main())
        out["works"] += [w for w in new["works"] if w["bwv"] not in have]
    elif dropped := [w["bwv"] for w in new["works"] if w["bwv"] not in have]:
        # Run 29: a row whose recording is filed under another collection loses these works; say so.
        print(f"warning: {old.get('id')} (another collection) matched a row of BWV {', '.join(dropped)}; "
              "those works are not added (see SHARED_RECORDING_BY_SNAPSHOT)")
    urls = {l["url"] for l in old["links"]}
    out["links"] = list(old["links"]) + [l for l in new["links"] if l["url"] not in urls]
    mb = dict(old.get("musicbrainz") or {})
    if "artist" in new["musicbrainz"]:
        mb.setdefault("artist", new["musicbrainz"]["artist"])
    mb["recordings"] = Flow(sorted(set(mb.get("recordings", [])) | set(new["musicbrainz"]["recordings"])))
    out["musicbrainz"] = mb
    answered = []
    if out["recorded"]["years"]:
        answered += ["recording year", "recording dates", "recording and release year", "same performance"]
    if out["recorded"].get("place"):
        answered += ["place"]
    if out.get("instrument") not in (None, "unknown"):
        answered += ["instrument (musicbrainz"]
    out["help_wanted"] = [h for h in old.get("help_wanted") or [] if not any(a in h.lower() for a in answered)]
    return out


def order(rec: dict) -> dict:
    keys = ["id", "performers", "instrument", "performance_practice", "arrangement", "arranger", "recorded",
            "released", "original_label", "works", "links", "status", "help_wanted", "notes", "musicbrainz"]
    return {k: rec[k] for k in keys if k in rec}


def solo_player(p: dict, lead: list[str]) -> str | None:
    """Artist ID of the player credited with the solo part's instrument (or of a lone performer)."""
    for name, aid in zip(p["names"], p["ids"]):
        role = (p["roles"].get(name) or p["roles"].get(name.lower()) or "").lower()
        if INSTRUMENTS.get(role) in lead:
            return aid
    return p["ids"][0] if len(p["ids"]) == 1 else None


def by_conductor(group: list[dict]) -> list[list[dict]]:
    """Rows of one release and years that credit different conductors are different performances (run 23:
    Scherchen's and Seymour's Passions on one compilation). Rows naming no conductor stay with the others only
    when a single conductor is credited."""
    conds = [{n for n, r in p["roles"].items() if r == "conductor"} for p in group]
    sets: list[set] = []
    for c in conds:
        if not c:
            continue
        hit = [s for s in sets if s & c]
        merged = set(c).union(*hit)
        sets = [s for s in sets if not s & c] + [merged]
    if len(sets) <= 1:
        return [group]
    subs = [[p for p, c in zip(group, conds) if c and c & s] for s in sets]
    return subs + [[p] for p, c in zip(group, conds) if not c]


def join_by_release(perfs: list[dict], lead: list[str] | None = None) -> list[dict]:
    """Fold rows on the same earliest release with the same recording years into one performance; with `lead`,
    only rows with the same solo player, who then leads the performer list."""
    groups: dict[tuple, list[dict]] = {}
    for p in perfs:
        key = (p["releases"][0]["id"], tuple(sorted(p["years"]))) if p["releases"] and p["repId"] not in NO_JOIN \
            else (p["repId"],)
        if lead is not None:
            player = solo_player(p, lead) if p["releases"] else None
            key = key + (player,) if player else (p["repId"],)
        groups.setdefault(key, []).append(p)
    if SONG_MODE[0]:
        # Run 35 (checker): undated song rows on one release are one performance only when they share a performer;
        # anthology boxes (Bach 333) hold songs by several singers and players recorded at different times.
        split: dict[tuple, list[dict]] = {}
        for key, g in groups.items():
            if len(key) != 2 or key[1]:
                split[key] = g
                continue
            comps: list[tuple[set, list[dict]]] = []
            for p in g:
                ids = {a for a in p["ids"] if a} or {p["names"][0]}
                hit = [c for c in comps if c[0] & ids]
                merged = (ids.union(*[c[0] for c in hit]), [q for c in hit for q in c[1]] + [p])
                comps = [c for c in comps if c not in hit] + [merged]
            for n, (_, members) in enumerate(comps):
                split[key + (n,)] = members
        groups = split
    out = []
    for group in [sub for g in groups.values() for sub in by_conductor(g)]:
        if len(group) == 1:
            out.append(group[0])
            continue
        group.sort(key=lambda p: (-len(p["mv"]), -len(p["names"])))
        a = {**group[0], "names": list(group[0]["names"]), "ids": list(group[0]["ids"]),
             "types": list(group[0]["types"]), "roles": dict(group[0]["roles"]), "ins": list(group[0]["ins"]),
             "places": list(group[0]["places"]), "recIds": list(group[0]["recIds"]), "mv": list(group[0]["mv"])}
        for b in group[1:]:
            for i, (name, aid) in enumerate(zip(b["names"], b["ids"])):
                if aid not in a["ids"]:
                    a["names"].append(name)
                    a["ids"].append(aid)
                    if len(a["types"]) == len(a["ids"]) - 1 and i < len(b["types"]):
                        a["types"].append(b["types"][i])
            a["roles"] = {**b["roles"], **a["roles"]}
            a["ins"] += [i for i in b["ins"] if i not in a["ins"]]
            a["places"] += [x for x in b["places"] if x not in a["places"]]
            a["recIds"] += b["recIds"]
            a["mv"] = sorted(set(a["mv"]) | set(b["mv"]), key=lambda m: (m.split(":")[0], int(m.split(":")[1])))
            fr = [x for x in (a["firstRelease"], b["firstRelease"]) if x]
            a["firstRelease"] = min(fr) if fr else None
            a["live"] = a["live"] or b["live"]
        # Lead with the groups, then the players heard on the most rows (the set's leader).
        seen = {aid: sum(aid in p["ids"] for p in group) for aid in a["ids"]}
        grp = lambda i: i < len(a["types"]) and a["types"][i] in GROUP_TYPES
        first = solo_player(group[0], lead) if lead is not None else None
        order_ = sorted(range(len(a["ids"])), key=lambda i: (a["ids"][i] != first, not grp(i), -seen[a["ids"][i]], i))
        a["names"] = [a["names"][i] for i in order_]
        a["ids"] = [a["ids"][i] for i in order_]
        a["types"] = [a["types"][i] for i in order_] if len(a["types"]) == len(order_) else a["types"]
        out.append(a)
    return out


def main(snapshot: str) -> int:
    data = json.loads(Path(snapshot).read_text(encoding="utf-8"))
    EXCLUDE.clear()
    EXCLUDE.update(EXCLUDE_BY_SNAPSHOT.get(Path(snapshot).stem.removeprefix("musicbrainz-"), {}))
    NO_JOIN.clear()
    NO_JOIN.update(NO_JOIN_BY_SNAPSHOT.get(Path(snapshot).stem.removeprefix("musicbrainz-"), {}))
    if isinstance(data, list):
        data = {"works": CELLO_SUITES, "native": CELLO_FAMILY, "rows": data}
    bwvs, native, rows = data["works"], set(data["native"]), data["rows"]
    # Works the collector took from the wrong MusicBrainz work (run 26: the BWV³ version 210.1, O angenehme
    # Melodei, for BWV 210, O holder Tag; 216.2, Erwählte Pleißenstadt, for BWV 216, Vergnügte Pleißenstadt) are
    # left out of the snapshot until it is collected again: their mask is dropped, and a row that plays nothing
    # else is skipped.
    drop = SKIP_WORKS_BY_SNAPSHOT.get(Path(snapshot).stem.removeprefix("musicbrainz-"), {})
    if drop:
        keep_i = [i for i, b in enumerate(bwvs) if b not in drop]
        rows = [{**c, "m": ",".join(c["m"].split(",")[i] for i in keep_i)} for c in rows]
        n0 = len(rows)
        rows = [c for c in rows if any(x != "0" for x in c["m"].split(","))]
        bwvs = [bwvs[i] for i in keep_i]
        print(f"BWV {', '.join(drop)} left out (SKIP_WORKS_BY_SNAPSHOT): {n0 - len(rows)} rows playing only them skipped")
    native |= set(NATIVE_EXTRA_BY_SNAPSHOT.get(Path(snapshot).stem.removeprefix("musicbrainz-"), ([], ""))[0])
    # Importer mode (docs/catalogue-plan.md): older snapshots have none; "ensemble" was then the native list.
    mode = MODE_BY_SNAPSHOT.get(Path(snapshot).stem.removeprefix("musicbrainz-")) or data.get("mode") \
        or ("ensemble" if "ensemble" in native else "classic")
    lead = data["native"] + [i for i in NATIVE_EXTRA_BY_SNAPSHOT.get(Path(snapshot).stem.removeprefix("musicbrainz-"),
                                                                   ([], ""))[0] if i not in data["native"]] \
        if mode == "chamber" else None
    # Scoring of the works, for telling soloists from transcriptions in orchestral works. Snapshots from the
    # browser collector (no "mode" key) keep their original rules, so re-importing them changes nothing.
    scorings = {w["bwv"]: w.get("scoring") or "" for _, w in load("works")}
    WORK_COLLECTION.clear()
    WORK_COLLECTION.update({w["bwv"]: w.get("collection") for _, w in load("works")})
    SCORINGS.clear()
    SCORINGS.update(scorings)
    scoring = " ".join(scorings.get(b, "") for b in bwvs) if data.get("mode") == "ensemble" else None
    SNAPSHOT_BWVS.clear()
    SNAPSHOT_BWVS.update(bwvs)
    SONG_MODE[0] = Path(snapshot).stem.removeprefix("musicbrainz-") in SONG_SNAPSHOTS
    moves = movement_names()
    missing = [b for b in bwvs if b not in moves]
    if missing:
        raise SystemExit(f"Add work files for BWV {', '.join(missing)} before importing")
    # A recording credited to Bach alone (no performer in the artist credit) whose relationships name exactly
    # one player is that player's (Mattax Moersch's Bach and the Lautenwerk). The artist ID is not in the
    # snapshot, so the file gets none.
    rows = [{**c, "n": list(c["roles"]), "a": [None], "t": ["Person"]}
            if not c["a"] and len(c.get("roles") or {}) == 1 else c for c in rows]
    if mode == "keyboard":
        rows = [keyboard_soloist(c, native) for c in rows]
    perfs = [expand(c, bwvs, moves) for c in rows if c["a"] and c["rep"] not in EXCLUDE and UNKNOWN_ARTIST not in c["a"]
             and NO_ARTIST not in c["a"]]
    joins = JOIN_BY_SNAPSHOT.get(Path(snapshot).stem.removeprefix("musicbrainz-"), {})
    overrides = OVERRIDE_BY_SNAPSHOT.get(Path(snapshot).stem.removeprefix("musicbrainz-"), {})
    by_rep = {p["repId"]: p for p in perfs}
    def fold(a: dict, b: dict) -> None:
        # Players heard only on the folded-in row (a cellist added for the continuo sonatas) join the set.
        for i, (name, aid) in enumerate(zip(b["names"], b["ids"])):
            if aid not in a["ids"] and (aid is not None or name not in a["names"]):  # a row with no artist id repeats the lead
                a["names"], a["ids"] = a["names"] + [name], a["ids"] + [aid]
                if len(a["types"]) == len(a["ids"]) - 1 and i < len(b["types"]):
                    a["types"] = a["types"] + [b["types"][i]]
        a["roles"] = {**b["roles"], **a["roles"]}
        a["ins"] = a["ins"] + [i for i in b["ins"] if i not in a["ins"]]
        a["mv"] = sorted(set(a["mv"]) | set(b["mv"]))
        a["years"] = sorted(set(a["years"]) | set(b["years"]))
        fr = [x for x in (a.get("firstRelease"), b.get("firstRelease")) if x]
        a["firstRelease"] = min(fr) if fr else None
        a["places"] = list(dict.fromkeys(a["places"] + b["places"]))
        a["recIds"] = a["recIds"] + b["recIds"]

    for extra, (into, _) in joins.items():
        if extra in by_rep and into in by_rep:
            b = by_rep.pop(extra)
            fold(by_rep[into], b)
            perfs.remove(b)
    # Run 34: whole releases folded into one performance (a set issued in volumes, a reissue or sampler of it):
    # every row whose earliest release is listed and that shares an artist with the target row joins it. Rows
    # are matched as objects, since a recording linked to two works is two rows with the same representative.
    release_joined = 0
    for rels, into, _ in JOIN_RELEASES_BY_SNAPSHOT.get(Path(snapshot).stem.removeprefix("musicbrainz-"), []):
        if into not in by_rep:
            continue
        a = by_rep[into]
        artists = set(a["ids"]) - {None}
        for b in [p for p in perfs if p is not a and p["releases"] and p["releases"][0]["id"] in rels
                  and artists & set(p["ids"])]:
            fold(a, b)
            perfs.remove(b)
            release_joined += 1
    # Recording ids MusicBrainz also files under a work of another collection (run 29: Koopman's BWV 140
    # choruses are represented by a Vol. 8 recording already in the BWV 83 file). They are dropped from the
    # performance's ids after the joins, so the row is not matched to that other file.
    shared = SHARED_RECORDING_BY_SNAPSHOT.get(Path(snapshot).stem.removeprefix("musicbrainz-"), {})
    for p in perfs:
        if any(r in shared for r in p["recIds"]):
            p["recIds"] = [r for r in p["recIds"] if r not in shared] or p["recIds"]
    if Path(snapshot).stem.removeprefix("musicbrainz-") in JOIN_BY_PLAYER_RELEASE:
        perfs = join_by_release(perfs, lead or [])
    if Path(snapshot).stem.removeprefix("musicbrainz-") in JOIN_BY_RELEASE:
        perfs = join_by_release(perfs)
    if Path(snapshot).stem.removeprefix("musicbrainz-") in JOIN_BY_RELEASE | JOIN_BY_PLAYER_RELEASE.keys():
        for p in perfs:  # players credited only with their instrument (the album credits, not the track's)
            # Names compared with name_key (run 28): "Sir John Eliot Gardiner" in the credit is the roles'
            # "John Eliot Gardiner", so Gardiner's soloists are no longer dropped.
            named = {name_key(n) for n in p["names"]}
            role_keys = {name_key(k) for k in p["roles"]}
            unmatched = [n for i, n in enumerate(p["names"]) if name_key(n) not in role_keys
                         and not (i < len(p["types"]) and p["types"][i] in GROUP_TYPES)]
            if not unmatched:
                p["names"] = p["names"] + [k for k in p["roles"] if name_key(k) not in named
                                           and p["roles"][k].lower() not in ("conductor", "orchestra")]
    # Two versions of one work in a snapshot (the Magnificat BWV 243 and its E-flat original 243a): MusicBrainz
    # links some tracks of a recording to the other version (a D major set's "Vom Himmel hoch" to 243a's). A
    # performance is one version: it is filed under the version most of its tracks are linked to, and on a tie
    # under the earlier one (the letter), as a set that plays the Christmas interpolations.
    for perf in perfs:
        for later, early in VERSIONS.items():
            n_late = sum(m.split(":")[0] == later for m in perf["mv"])
            n_early = sum(m.split(":")[0] == early for m in perf["mv"])
            if n_late and n_early:
                keep = later if n_late > n_early else early
                perf["mv"] = [m for m in perf["mv"] if m.split(":")[0] not in (later, early) or m.split(":")[0] == keep]
    existing = {p: r for p, r in load("recordings")}
    by_mbid = {m: p for p, r in existing.items() for m in (r.get("musicbrainz") or {}).get("recordings", [])}
    mbid_files: dict[str, list] = {}  # run 35: every file holding a recording id (a shared id is in two)
    for p, r in existing.items():
        for m in (r.get("musicbrainz") or {}).get("recordings", []):
            mbid_files.setdefault(m, []).append(p)

    per_performer: dict[str, int] = {}
    for perf in perfs:
        per_performer[norm(perf["names"][0])] = per_performer.get(norm(perf["names"][0]), 0) + 1

    used_paths: set[Path] = set()
    results = []
    for perf in perfs:
        main_name = norm(perf["names"][0])
        # Organ-chapter works for manuals alone that name no organ (the four Duets BWV 802–805 in Clavier-Übung
        # III, scored "keyboard" in data/works/): any Clavier is native, as for the keyboard works.
        played = {m.split(":")[0] for m in perf["mv"]}
        manualiter = CLAVIER_NATIVE_BY_SNAPSHOT.get(Path(snapshot).stem.removeprefix("musicbrainz-"), (set(), ""))[0]
        own_native = native | set(KEYBOARD) if mode == "organ" and played and all(
            SCORINGS.get(b, "").lower().startswith("keyboard") or b in manualiter for b in played) else native
        new = from_perf(perf, bwvs, moves, own_native, per_performer[main_name], mode, lead, scoring)
        key = perf["repId"] if perf["repId"] in overrides or Path(snapshot).stem.removeprefix("musicbrainz-") not in JOIN_BY_RELEASE \
            else next((r for r in perf["recIds"] if r in overrides), perf["repId"])  # a joined set: any of its rows
        if key in overrides:
            fix = overrides[key][0]
            if "performers" in fix:
                new["performers"] = [dict(p) for p in fix["performers"]]
            if "instrument" in fix:
                new["instrument"] = fix["instrument"]
                new["performance_practice"] = ("historical" if fix["instrument"] in HISTORICAL
                                               else "modern" if fix["instrument"] in MODERN | {"viola"} else "unknown")
                if len(new["performers"]) == 1 and "performers" not in fix:
                    new["performers"][0]["role"] = fix["instrument"]
            if "performance_practice" in fix:
                new["performance_practice"] = fix["performance_practice"]
            if "movements" in fix:  # the movements the recording actually plays, as "<bwv>:<index>"
                new["works"] = works_block({**perf, "mv": fix["movements"]}, bwvs, moves)
            if "released" in fix:
                new["released"] = fix["released"]
            if "notes" in fix:
                new["notes"] = fix["notes"]
            if "place" in fix:
                new["recorded"]["place"] = fix["place"]
            if "years" in fix:
                new["recorded"]["years"] = Flow(fix["years"])
            if "arrangement" in fix:
                new["arrangement"] = fix["arrangement"]
                if not fix["arrangement"]:
                    new.pop("arranger", None)
            new["help_wanted"] = help_items(new, per_performer[main_name])
        # Run 34: a shared recording id never matches the file of the other collection, even when it is the
        # performance's only id (it is kept in the new file's ids).
        # Run 35: it still matches a file of this snapshot's works, so a row whose only id is shared finds its own
        # file on a second import instead of writing a copy (elly-ameling-1966-2).
        target = next((by_mbid[m] for m in perf["recIds"] if m in by_mbid and m not in shared), None) or next(
            (p for m in perf["recIds"] if m in shared for p in mbid_files.get(m, [])
             if {w["bwv"] for w in existing[p]["works"]} & set(bwvs)), None)
        # Run 36: years set by an override hold for matching hand-made files too (BCJ's 2015 Tilge, Höchster must not
        # take the hand-made file of their 2005 Alles mit Gott).
        perf_years = overrides[key][0].get("years", perf["years"]) if key in overrides else perf["years"]
        if target is None:
            for path, r in existing.items():
                if path in used_paths or r.get("musicbrainz") or norm(r["performers"][0]["name"]) != main_name:
                    continue
                if not {w["bwv"] for w in r["works"]} & set(bwvs):
                    continue
                ys = (r.get("recorded") or {}).get("years") or []
                rel = r.get("released")
                if ys and perf_years and set(ys) & set(perf_years):
                    target = path
                elif not ys and rel and perf_years and abs(min(perf_years) - rel) <= 1:
                    target = path
                elif not ys and not rel and per_performer[main_name] == 1:
                    target = path
                if target:
                    break
        # Run 30: a collection imported in parts (the Church Cantatas) has discs with cantatas of two parts. A row
        # that matches no file goes into a file of another part of the same collection with the same release, the
        # same recording years and the same lead performer, as join_by_release() does within one part.
        sibling = False
        if target is None and perf["releases"] and Path(snapshot).stem.removeprefix("musicbrainz-") in JOIN_BY_RELEASE:
            colls = {WORK_COLLECTION.get(b) for b in bwvs}
            url = f"https://musicbrainz.org/release/{perf['releases'][0]['id']}"
            for path, r in existing.items():
                works = {w["bwv"] for w in r["works"]}
                if (path in used_paths or not r.get("musicbrainz") or not works or works & set(bwvs)
                        or {WORK_COLLECTION.get(b) for b in works} != colls
                        or url not in {l["url"] for l in r["links"]}
                        or sorted((r.get("recorded") or {}).get("years") or []) != sorted(perf["years"])
                        or norm(r["performers"][0]["name"]) != main_name):
                    continue
                target, sibling = path, True
                break
        if target is not None:
            merged_rec = merge(existing[target], new, sibling)
            # Run 30: what an override sets also holds for a file already on disk (merge() fills gaps only), so a
            # fix for a file of an earlier run takes effect when its snapshot is imported again.
            if key in overrides:
                fix = overrides[key][0]
                for k in ("performers", "performance_practice", "arrangement", "notes", "released"):
                    if k in fix:
                        merged_rec[k] = [dict(p) for p in fix[k]] if k == "performers" else fix[k]
                for k in ("years", "place"):
                    if k in fix:
                        merged_rec["recorded"] = {**merged_rec["recorded"], k: Flow(fix[k]) if k == "years" else fix[k]}
            results.append((target, merged_rec))
            used_paths.add(target)
        else:
            results.append((None, new))

    # File names: <performer>-<year>, then -2, -3 … for clashes. Names already on disk are never
    # reused, including those from other snapshots, and a matched file keeps its name when it still fits.
    untouched = [p for p in existing if p not in used_paths]
    occupied = {p.stem for p in untouched}
    stems = []
    for target, rec in results:
        ys = rec["recorded"]["years"]
        stems.append(f"{slug_for(rec)}-{min(ys)}" if ys else f"{slug_for(rec)}-undated")
    ids: list[str | None] = [None] * len(results)
    for i, ((target, rec), stem) in enumerate(zip(results, stems)):
        if target is not None and target.stem not in occupied and re.fullmatch(re.escape(stem) + r"(-\d+)?", target.stem):
            ids[i] = target.stem
            occupied.add(target.stem)
    for i, stem in enumerate(stems):
        if ids[i] is None:
            n = 1
            while (stem if n == 1 else f"{stem}-{n}") in occupied:
                n += 1
            ids[i] = stem if n == 1 else f"{stem}-{n}"
            occupied.add(ids[i])
    out_dir = DATA / "recordings"
    for (target, rec), rid in zip(results, ids):
        rec["id"] = rid
        path = out_dir / f"{rec['id']}.yaml"
        if target is not None and target != path:
            target.unlink()
        with path.open("w", encoding="utf-8") as fh:
            yaml.dump(order(rec), fh, Dumper=_dumper(), allow_unicode=True, sort_keys=False, width=110)

    merged = sum(1 for t, _ in results if t is not None)
    unmatched = [p.name for p in untouched if {w["bwv"] for w in existing[p]["works"]} & set(bwvs)
                 and not existing[p].get("musicbrainz")]
    joined = sum(1 for e, (i, _) in joins.items() if e in {c["rep"] for c in rows}) + release_joined
    print(f"{len(rows) - len(perfs) - joined} rows skipped (see EXCLUDE), {joined} joined, {merged} existing files updated, "
          f"{len(results) - merged} new files; hand-made files for these works not matched: {unmatched}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
