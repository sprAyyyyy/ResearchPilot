# Can a runner go farther without feeling less tired?

**A worked example from ResearchPilot · Full-text Deep Review**

> 在成年人的跑步或骑行耐力测试中，听自己喜欢的音乐与不听音乐相比，能否降低主观用力程度（RPE）并改善运动表现？请区分固定强度、递增负荷和计时赛。

This question was entered in the Windows workbench for a single live demonstration.
The form was set to Medicine and Life Sciences with an exercise physiology focus.
The user can replace the question, subject and optional PDF in a new run.

## What the comparison revealed

A six-minute self-paced run and a progressively harder treadmill test measure
different outcomes. In a six-minute experiment with 20 young men, participants
listening to preferred music covered about 10% more distance. Their ratings of
perceived exertion did not differ significantly. In a separate incremental running
experiment, researchers reported no significant overall effect of preferred music
on physiological and perceptual responses. These studies illustrate why a
performance change and a change in perceived effort should be evaluated separately.

| Review reference | Material available to the agent | How to check it |
| --- | --- | --- |
| 1 · Incremental test | 16-page PDF provided through the upload control | [Rasteiro et al., PLOS ONE](https://doi.org/10.1371/journal.pone.0237310), physical page 7, opening of the Discussion |
| 2 · Six-minute run | Licensed text retrieved by the agent | [Sports 8, 61](https://doi.org/10.3390/sports8050061), Discussion, extracted paragraph 21 |
| 19 · Cycling | Licensed text retrieved by the agent | [PLOS ONE](https://doi.org/10.1371/journal.pone.0349067), Ratings of perceived exertion, extracted paragraph 42 |
| 21 · Self-selected running speed | Licensed text retrieved by the agent | [Frontiers in Sports and Active Living](https://doi.org/10.3389/fspor.2025.1586484), Running speed and exercise intensity, extracted paragraph 28 |

The latter two comparisons provide context. The interventions and comparators vary.
They do not all directly test preferred music against silence. Paragraph indices
describe one extraction and can change if a source is updated.

## Trace the data

| Stage | Observed in this run |
| --- | --- |
| Discovery | 7 live searches retrieved 383 records, including overlaps |
| Deduplication | 307 distinct records retained after filtering. The PDF matched an online article by title and DOI |
| Relevance screening | 17 direct, 32 related, 40 background and 218 excluded |
| Synthesis | 36 papers reached the writer, of which 32 supplied abstracts only |
| Text analysis | 60,510 extracted PDF characters and 90,490 open article characters were processed in three batches |
| References | 25 cited papers, including the four page or section references above and 21 abstract references |
| Verification | The checker reopened the supplied PDF and retrieved the online records again. All 25 saved quotations matched in text and location |
| Coverage gaps | Two online body requests failed or produced an identifier mismatch, two were cut off by the budget and 28 lacked a confirmed eligible source |

The report is marked **partial**. The service was unable to retrieve every paper.
All three open texts used here came through NCBI BioC. The evidence selector saw
the extracted text of four papers. The writer received selected passages plus
abstracts. Images were not interpreted. The checker verifies provenance, not the
validity of a study, its interpretation or the completeness of the search.

## Reproduce the workflow

1. [Launch the workbench](../../../live_review/README.md). Start with the question above
   or enter another question. Select the discipline and leave Full-text Deep Review on.
2. Download the [open-access article PDF from PLOS](https://journals.plos.org/plosone/article/file?id=10.1371/journal.pone.0237310&type=printable).
   The article is by Rasteiro and colleagues (2020), distributed under
   [CC BY](https://creativecommons.org/licenses/by/4.0/). No PDF is stored here.
3. Choose the PDF in the workbench. Check its title and confirm you may process its
   text online. Optionally enable English. Start the review and inspect the search log.
4. Open the reading record, compare evidence levels and click a reference.
   For this run the first quotation was visually checked against physical page 7.
   Re-running may change ordering, eligible articles, provider availability and output.
5. Download the JSON file locally and use the [independent checker](../../../live_review/README.md#audit-a-local-export).
   Never commit the input or the original export.

This public case study contains selected observations. It excludes raw prompts
from other runs, login information, uploaded files and full reports.
