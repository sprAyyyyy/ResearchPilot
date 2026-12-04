"""Application execution modes and public fixture labels."""

from typing import Literal

Mode = Literal["normal", "research", "partial", "academic"]
EXAMPLE_QUESTION = "What ranks do the fictional sparse and dense setups report?"
DEMO_NOTICE = "Offline synthetic fixture demo. The submitted question is a label for the fixed fixture workflow."
ASSESSMENT_NOTICE = "Scripted judgments illustrate report mechanics. Scientific support requires independent assessment."
SNAPSHOT_NOTICE = "Source integrity was checked against the run's local snapshot. Remote freshness is not monitored."
