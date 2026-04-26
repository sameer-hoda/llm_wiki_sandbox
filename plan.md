# Second Brain Architecture Plan: Strategic Knowledge Graph

This document outlines the architecture for transforming raw WhatsApp conversational data—which is naturally chronological and unstructured—into a highly structured, queryable knowledge graph. This graph is optimized for strategic oversight, capturing decisions, metrics, and tasks, alongside projects and people.

## 1. Goal
To transform raw WhatsApp conversational data into a highly structured, queryable knowledge graph. This graph is optimized for strategic oversight, capturing decisions, metrics, and tasks, alongside projects and people.

## 2. Ontology & Folder Structure
The brain categorizes extracted elements into specific types, represented by directories and typed markdown nodes:

### Core Entities (The "Who" and "What")
*   **`projects/` (`type: project`)**: Bodies of work, current status, blockers.
*   **`persons/` (`type: person`)**: Key individuals, their views, dependencies, and linked projects.
*   **`orgs/` (`type: org`)**: Internal teams or external companies.
*   **`concepts/` (`type: concept`)**: High-level recurring topics or strategic pillars.
*   **`events/` (`type: event`)**: Specific temporal occurrences, meetings, or milestone syncs.

### Strategic Context (The "Why" and "Next Steps")
*   **`tasks/` (`type: task`)**: Explicit action items and to-dos assigned in chats.
*   **`decisions/` (`type: decision`)**: Pivotal approvals, pivots, or strategic choices.
*   **`metrics/` (`type: metric`)**: Hard data points, KPIs, and targets mentioned in chats.
*   **`resources/` (`type: resource`)**: Shared links, Google Docs, filenames, and media context.
*   **`questions/` (`type: question`)**: Blockers or unresolved queries requiring follow-up.

## 3. Data Model & Markdown Structure
Each entity file uses "fat" markdown to separate current understanding from historical evidence.

*   **Frontmatter**:
    *   `type`: The entity category.
    *   `title`: Formal name of the entity.
    *   `aliases`: Alternative names or acronyms (for entity resolution).
    *   `status`: Optional status indicator (e.g., Active, Paused, Completed).
*   **Compiled Truth**: A synthesized summary explaining what this entity is, its current status, or the latest consensus based on chat evidence. **Crucially, this uses `[[Wikilinks]]` to cross-link entities.**
*   **Timeline**: An append-only log of the raw occurrences. Each entry includes:
    *   Timestamp.
    *   Chat Source / Message ID.
    *   The specific update, direct quote, or derived fact.

## 4. Signal Ingestion & Processing Pipeline
The ingestion pipeline uses a robust **Map-Reduce** architecture powered by Gemini to handle high-volume text streams.

### A. Data Extraction (SQL)
*   **Rich Metadata**: Queries extract `media_type`, `filename`, and `url` in addition to text content. This ensures shared resources are not lost.

### B. Map Phase (Entity Extraction)
*   **Overlap Chunking**: Messages are processed in chunks (e.g., 800 messages) with a 10-20% overlap to preserve context across chunk boundaries.
*   **Strategic Prompts**: Using `gemini-3.1-flash-lite-preview` or `gemini-3-flash`, the prompt instructs the model to:
    *   Extract imperatives (Tasks).
    *   Identify hard numbers (Metrics).
    *   Highlight pivots (Decisions).
    *   Use `[[Wikilinks]]` for relationships.

### C. Reduce Phase (Smart Merging)
*   Instead of blindly appending text, the system uses an LLM to intelligently merge new timeline facts into the existing "Compiled Truth".
*   **Conflict Detection**: If new information contradicts the old truth, the system updates the narrative rather than creating a disjointed list.

## 5. Ingestion Workflows (The CLI)
*   **One-Time Bootstrap (Backfill)**: Scans historical databases to bootstrap the root nodes.
*   **Continuous Sync**: Tracks a watermark to process only new messages. It dynamically updates the Compiled Truth and appends to the Timeline.
*   **CLI Design**: Sleek, utilizing rich terminal output (spinners, progress bars) to visualize knowledge extraction in real-time.

## 6. Recommended Next Steps
1.  **Deploy `gbrain_cli_v2.py`**: Implement the enhanced ingestion engine featuring the expanded ontology, overlap chunking, media metadata, and LLM-powered smart merging.
2.  **Run Bootstrap**: Execute the initial sync to populate the new folders (`tasks`, `decisions`, etc.).
3.  **Refine Entity Resolution**: Build an alias resolution system to prevent duplicate nodes.
