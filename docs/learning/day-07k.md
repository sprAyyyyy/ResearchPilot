# Day 7K-A learning note

A PDF byte digest authenticates the imported artifact within the recorded
provenance. A text digest and page-local offset authenticate the exact
extracted slice. In `full_text.py` the parser emits an ordered page record.
In `documents.py` each usable page becomes a source document. In
`retrieval.py` an atomic manifest publication makes its vectors eligible.

The interrupted-upsert regression writes a new vector before simulating
failure. Inspect retrieval after the failure. The old PDF remains current
because the new revision never entered the manifest.

1. Why keep the original byte hash and the text hash? Extraction can change
   without the input bytes changing, and equal extracted text can come from
   distinct files.
2. Why scope vector queries with SQLite? The vector store can contain stale
   or incompletely published entries, so its contents alone cannot define an
   eligible evidence set.
3. Why does a page citation not establish scientific priority? It verifies
   the location and identity of the passage. The passage must still support
   the particular historical claim.

Reproduce the focused tests from the handoff and explain the tradeoff between
page-local slices and preserving context that crosses a physical page break.
