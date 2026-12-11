# Company knowledge graph

Open **Knowledge** in the Corparius console. The dialogue and the graph sit side by side on wide screens. On a small screen, use **Graph** and **Back to the question** to move between them. Drag the graph to rotate it and use the floating zoom buttons, or focus the canvas to use the arrow keys, the wheel and **+** or **−**. Select an inline citation to highlight its node and evidence path. Open **Sources** and expand **Read passage** for the excerpt and relationship path.

When working from a source checkout, build the Svelte console with `npm ci --prefix web` and `npm run build --prefix web`, then run `python start.py` from the checkout.

## Try it with the example company

1. Select the example company and open **Knowledge**.
2. Open **Find a node**, filter by **Document**, and select **support-triage**. Inspect its link to **delivery-checklist**.
3. Ask **What is the escalation threshold?** with model generation disabled. The result includes the threshold and the checklist. The checklist has no query terms. Its evidence path shows the explicit link from the triage note.
4. To add your own knowledge, place text documents in the company's documents folder. Add a link such as `[[delivery-checklist]]`. Use a relative path from the documents folder to disambiguate duplicate file names. Reload the graph after editing.

## Architecture

```mermaid
flowchart LR
    files["Company documents and wiki links"] --> build["Typed graph builder"]
    ops["Agents, tasks, memory and workflow runs"] --> build
    build --> index["SQLite snapshot by company and revision"]
    index --> view["Interactive 3D view"]
    index --> find["BM25 anchors and bounded graph traversal"]
    find --> evidence["Passages, source locations and paths"]
    evidence --> view
    evidence --> model["Optional model synthesis with citation IDs"]
    model --> view
```

Documents, agents, tasks, memory, process versions, process steps and runs have typed nodes. Edges record explicit references, assignment, execution, remembered facts, agent delegation to specialists within workflows, and step order. The company root groups the graph for navigation. Retrieval follows explicit relationship edges in both directions and skips company membership edges.

The query starts with BM25 text ranking. Up to three distinct entities anchor a traversal of up to two hops. The response includes up to eight evidence passages and their paths. Document ingestion takes up to 48 readable files, 24,000 characters per file and 12 sections per document. Source paths and section locations accompany document evidence. Workflow and task evidence refers to its originating local record.

The materialized graph lives in Corparius's existing SQLite storage. It is keyed by company and rebuilt when the fingerprint of the selected inputs changes. The active company determines which local documents, work records and memory are indexed. Workflow definitions come from the shared catalogue. The evidence endpoint applies the console's existing access rules.

Search works locally without a model. **Generate with the configured model** sends the question and selected evidence to that model's provider. The synthesis accepts citation IDs only from this search. Evidence remains available if generation fails. An ID check establishes that a citation refers to a supplied passage. It does not independently verify every statement in the synthesis.

## Talk to your data

The **Talk to your data** panel keeps the latest ten turns for the active company in the console session. By default, a follow-up can use the immediately previous question as a retrieval signal. Toggle that context off when changing subject or start a new conversation. Every turn retrieves fresh passages from the active company's current snapshot. With generation disabled, the panel reads a cited source excerpt.

The voice tools are optional local programs. Install the [Pocket TTS CLI](https://github.com/kyutai-labs/pocket-tts) and [whisper.cpp](https://github.com/ggml-org/whisper.cpp) on the machine running Corparius. Put `pocket-tts` and `whisper-cli` on its PATH or set `CORP_POCKET_TTS_PATH` and `CORP_WHISPER_PATH` to the absolute paths of the executables. Set `CORP_WHISPER_MODEL` to the absolute path of a multilingual Whisper model file, such as `ggml-base-q5_1.bin`. Restart the console server after setting these variables. The supported Pocket TTS CLI accepts `generate --text -` and the French and English language presets. Its first use may download public model weights.

1. Select **Dictate**, approve microphone access in the browser, speak for up to 15 seconds and stop. A compatible browser on localhost or HTTPS is required. Review the transcript in the question field before submitting it.
2. Select **Listen to the answer** to generate audio for the latest answer or source excerpt. Playback starts where the browser allows it. The player also provides manual playback. Pocket TTS uses the built-in Estelle voice for French and Alba for English.
3. Select an inline citation or open **Sources** to inspect another cited node in the graph.

The recording is sent to the Corparius server for local transcription. Whisper and Pocket TTS use temporary files that are removed after the request. The console keeps the conversation in memory. The company documents and rebuildable SQLite index persist independently. The voice tools run separately from the distributable Corparius binary.

## API

- `GET /api/v1/knowledge?company=example` returns the revision, display nodes and typed links.
- `POST /api/v1/knowledge` accepts `{"company":"example","question":"What is the escalation threshold?","generate":false,"lang":"en"}` and returns evidence with its source locations, citation IDs and relationship paths. The response status indicates evidence only, insufficient evidence, a generated answer or unavailable generation.
- The graph response includes `voice.speech` and `voice.dictation` capability flags. A search may include `previous_question` for context. `POST /api/v1/knowledge/speech` accepts `company`, `lang` and `text`, and returns a WAV. `POST /api/v1/knowledge/dictation` accepts `company`, `lang` and `recording` as base64 mono PCM16 WAV at 16 kHz, and returns a transcript.

For comparison, [GraphRAG local search](https://microsoft.github.io/graphrag/query/local_search/) also combines graph context with source passages. Corparius builds its graph from explicit links and typed operational records. [Jarvis](https://github.com/ericdjavid/jarvis) provided examples of durable local memory and a 3D presentation.
