# Day 6 offline synthetic demonstration

These screenshots were captured in Chromium from the running Streamlit and
FastAPI application on loopback. The question is the public fixture prompt.
The browser downloaded both sample exports from the completed run. The
assessment is scripted and the references are synthetic.

| Screenshot | What it shows |
|---|---|
| [Research interface](interface.png) | Fixed fixture notice, prompt, and filters |
| [Complete report](complete.png) | Findings and scripted assessment |
| [Partial report](partial.png) | Missing objective and limited coverage |
| [Evidence view](complete-evidence.png) | Exact evidence excerpts and source provenance |
| [Input error](invalid-request.png) | Validation feedback for whitespace input |
| [Swagger UI](swagger.png) | OpenAPI 3.1 rendered with local assets |

[Markdown example](example.md) · [JSON example](example.json)

The run ID in the Markdown is from the captured local process. Run results
expire when evicted from the in-memory repository or when the process restarts.
