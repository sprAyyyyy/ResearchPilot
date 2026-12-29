# From page to citation

Read the [case study](../demo/full-text-review/README.md). Trace a paper from
`server.Handler` through `deep.attach`, `deep.read_documents` and
`literature.Record.reference`. The online fallback returned an unexpected
article identifier during one request. The host rejected the response and
kept the abstract-only label.

1. Why identify uploads by hash? The same filename can refer to different bytes.
2. Why retain physical page indices? Printed labels vary across publishers and
   unextractable pages must keep their original place.
3. What does a matching quotation establish? It ties the text to its source
   and location. A reader must still assess relevance and interpretation.

Reproduce a run with a public question and explain how a full-text budget
improves response time at the cost of missing some evidence.
