# ResearchPilot report

Run ID `3f4dd909ca354ef28b3fa0a92a71adb9`

Offline synthetic fixture demo with scripted assessment.

## Question

    What ranks do the fictional sparse and dense setups report?

## Status

    complete

## Plan

    id =
    q1
    objective =
    Find the sparse fixture's reported rank.

    id =
    q2
    objective =
    Find the dense fixture's reported rank.

## Findings

    subquestion_id =
    q1
    text =
    In this fictional trial, the sparse setup ranked the target item first.
    evidence_ids =
    ["evidence:ae98957cafa4b64259d538c8f948d3452294dc61c6af9008c8b176bb7cd90ec3"]
    assessment =
    supported
    claim_id =
    claim:062b21784ca0d49528dc25c848f8bf04208595d95c35515054b7d14a724a2731

    subquestion_id =
    q2
    text =
    In this fictional trial, the dense setup ranked the target item second.
    evidence_ids =
    ["evidence:0ffd27e959f28b1a6c18e4028c6d10612021a25fdf75653300fb7f17a519ee4e"]
    assessment =
    supported
    claim_id =
    claim:de9974b9f6ac17f850cebebf07772a880b3eee7094ba76f7ad7b1743ac84afb8

## Assessment source

    scripted

## Evidence

    evidence_id =
    evidence:ae98957cafa4b64259d538c8f948d3452294dc61c6af9008c8b176bb7cd90ec3
    chunk_id =
    chunk:d7191a29f78627b35dc4d3152cc8aa7dbe5e1a513b7d2f370e4ade95fbe44752
    document_id =
    doc:c1f63ee9139733b2723070c33c112eca1f5cba349289775cd53b5ebd3f3ced56
    paper_id =
    fixture-1
    excerpt =
    In this fictional trial, the sparse setup ranked the target item first.
    source_url =
    null
    section =
    abstract
    start =
    0
    end =
    71
    content_sha256 =
    4eacb248ae109aa722daa78afeda6f3e61c2c955198f17c488c4402000e43421
    source_sha256 =
    4eacb248ae109aa722daa78afeda6f3e61c2c955198f17c488c4402000e43421
    access_level =
    synthetic
    provider =
    fixture
    corpus =
    synthetic
    doi =
    null
    retrieved_at =
    null
    license =
    null
    rank =
    1
    score =
    0.14433759450912476
    year =
    2022
    is_retracted =
    null

    evidence_id =
    evidence:0ffd27e959f28b1a6c18e4028c6d10612021a25fdf75653300fb7f17a519ee4e
    chunk_id =
    chunk:a4d1ab2ba8f62f4b8dba1f0b9b650bea27b038d2c4eb2dff85abb83a594501e0
    document_id =
    doc:866cc20cd7717ede0f0c0713f7edf93afd60b926c968e7997acb17e3d4f22f37
    paper_id =
    fixture-2
    excerpt =
    In this fictional trial, the dense setup ranked the target item second.
    source_url =
    null
    section =
    abstract
    start =
    0
    end =
    71
    content_sha256 =
    2d71ad64c2859f189d12ad0a3b64b207f17a553f5ef8abc48c06c7ecc2b2fe65
    source_sha256 =
    2d71ad64c2859f189d12ad0a3b64b207f17a553f5ef8abc48c06c7ecc2b2fe65
    access_level =
    synthetic
    provider =
    fixture
    corpus =
    synthetic
    doi =
    null
    retrieved_at =
    null
    license =
    null
    rank =
    2
    score =
    0.14433759450912476
    year =
    2024
    is_retracted =
    null

## References

    paper_id =
    fixture-1
    title =
    Synthetic benchmark for sparse retrieval
    year =
    2022
    doi =
    null
    source_url =
    null
    access_level =
    synthetic

    paper_id =
    fixture-2
    title =
    Synthetic benchmark for dense retrieval
    year =
    2024
    doi =
    null
    source_url =
    null
    access_level =
    synthetic

## Missing subquestions

None.

## Limitations

    Offline synthetic fixture demo. The submitted question is a label for the fixed fixture workflow.

    Scripted judgments illustrate report mechanics. Scientific support requires independent assessment.

    Source integrity was checked against the run's local snapshot. Remote freshness is not monitored.

    Evidence is restricted to abstracts or labeled synthetic fixtures.

    Source integrity does not establish semantic claim support.

## Search history

    query =
    retrieval
    limit =
    2
    year_from =
    1000
    year_to =
    2100

## Usage

    {"additional_search_rounds": 0, "model_calls": 3, "tool_calls": 2}

## Termination

    sufficient

## Source issues

None.
