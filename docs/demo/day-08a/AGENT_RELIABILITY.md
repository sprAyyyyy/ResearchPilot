# Day 8A offline retrieval reliability

## Motivation and boundary

Experiment B's retained diagnostic reported nine candidates, four eligible
papers and a model-initiated retrieval at tool ordinal six. Three requested
IDs were canonical and at least one was outside the eligible set. The host
recorded `unindexed_or_unselected_id` on `paper_ids` and rejected the entire
call before retrieval. The strict experimental graph returned
`provider_error`, and the service locked the run. Accounting was resolved.
This chain does not establish a provider outage or the reason for the
model's choice. The raw arguments and offending ID were not retained.
The production epoch remains blocked and B's actual billing remains
independently unreconciled.

## Integration and budget

`run_research` accepts two private offline experiment values, `dynamic`
and `recover_once`. Both require the evidence-first graph, a synthetic
abstract store, fictional search and retrieval tools, and the endpoint's
actual HTTPX MockTransport. No CLI, environment or application-service
switch exists. The default ModelProvider contract and epoch gates continue
to apply to ordinary execution.

Before each experimental investigator request, the graph supplies the latest
host `RetrievalEligibility` to the adapter. The provider constrains a request-local
copy of the registry schema. The retrieval array uses the current eligible IDs as an
enum, caps its length by eligibility and retains the existing pattern,
uniqueness, query, k and scope constraints. An empty eligible set removes
the tool advertisement. Graph validation independently rejects stale,
unselected, quarantined and fabricated IDs before retrieval dispatch.

Recovery applies only to the existing membership diagnostic for a canonical,
otherwise valid model retrieval that requests a known candidate outside the
eligible set. The eligible set must be nonempty. Source issues and prior
failures prevent recovery. The deadline, discovery window and existing model
and tool budgets must allow another turn while retaining the two final model
calls. The allowance is consumed once when the host offers feedback. The
tool result retains its original call ID and supplies a bounded correction
object with the field, allowed IDs, count constraints and an explicit
non-dispatch indicator. The original rejected arguments are omitted from the
outbound correction history while tool-call pairing remains intact. The
model must supply its own request and the host validates the full replacement.
The original rejection and any correction each consume their ordinary
budgets. A repeated rejection or a declined correction terminates strictly.
No argument is dropped or substituted by the host.

## Matched fictional evaluation

The three arms start with the same nine fictional candidates and four
indexed records, and the same script proposes three canonical IDs including
one unselected candidate. The script deliberately ignores the enum in the
first invalid proposal. Only the recovery arm receives a correction prompt
and the script then selects two allowed IDs. The fixture contains no actual
B arguments or source evidence.

| Arm | Schema | Invalid proposals / rejections / unauthorized dispatches | Offers / scripted success | Model / logical tool attempts | Accepted evidence | Terminal status / reason | Final verification |
| --- | --- | --- | --- | --- | --- | --- | --- |
| A | Baseline static | 1 / 1 / 0 | 0 / N/A | 4 / 4 | 4 | partial / provider_error | no |
| B | Current enum | 1 / 1 / 0 | 0 / N/A | 4 / 4 | 4 | partial / provider_error | no |
| C | Current enum | 1 / 1 / 0 | 1 / 1 | 9 / 9 | 4 | partial / search_limit | yes |

Arm C abstains on unresolved objectives. The metric is restricted to this
script. The test does not measure live schema acceptance, model conformance,
latency or cost. Discovery logging, deduplication, query changes and ranking
changes are outside this phase. Day 8B can separately assess those topics
without enabling this feature in a production epoch.

Run the selected suites in a loopback-only namespace without credential
variables. Model requests use explicit MockTransport handlers and existing
MCP integration cases use fictional peers. See the implementation report for
the exact command and exclusions. The full mandatory deployment gate was
outside this task because it exercises the PDF path.

```sh
.venv/bin/ruff check .
env -u OPENAI_API_KEY -u OPENALEX_API_KEY -u RESEARCHPILOT_TEST_MINILM_CACHE \
    -u RESEARCHPILOT_TEST_ISOLATED_PDF unshare --map-current-user --net --keep-caps sh -ec '
  ip link set lo up
  ip -brief link
  ip -4 route show
  ip -6 route show
  export HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 LANGSMITH_TRACING=false
  exec .venv/bin/pytest -q -s tests/test_day08a.py tests/test_day04.py tests/test_day05.py tests/test_day07e.py tests/test_day07h.py tests/test_day07m_cli.py tests/test_day07m_epoch.py -k "not controlled_academic_mixed"
'
```

The eight controlled mixed-evidence cases in Day 4 are explicitly deselected.
PDF, PDF-worker, and other unselected modules were outside this run.

Day 8A-R1 rejects a search proposed during the retrieval correction turn
before parsing it for search history. The rejected call still consumes a
logical tool attempt and remains in the trace with `dispatched=false`.
The regression checks one prior search backend call, no additional retrieval
or evidence, no second offer and the original strict termination.
Dispatched searches retain their existing history semantics even if they fail.


Day 8A-R2 guards optional dependencies before importing the graph test
stack. The dynamic schema helper lives in the provider module. The frozen
corpus-bound tool registry remains byte-for-byte identical to Day 7.

The previous hosted push reported incomplete or duplicate vector hits in
the PDF evidence validation test. The PR run at the same head passed that
test. Both use the same runner image and locked Chroma version. The logs
do not distinguish a short result from duplicates. The test invokes the
store directly and does not enable the experimental tool schema or
recovery. The backend and PDF test are unchanged. Root cause remains
unresolved. A targeted hosted reproduction with candidate and hit counts
would require separate authorization.
