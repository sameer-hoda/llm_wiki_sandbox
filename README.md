# llm_wiki_sandbox

A Strategic Knowledge Graph engine that transforms unstructured WhatsApp conversations into a structured, queryable markdown-based brain. Built with Python, SQLite, and Google's Gemini API.

## What It Does

This project ingests raw WhatsApp chat exports, uses LLMs to extract strategic entities (projects, people, decisions, metrics, tasks, questions), and writes them into a cross-linked markdown knowledge graph using `[[Wikilinks]]`.

### Core Components

- **GBrain CLI (`gbrain_cli.py`, `gbrain_cli_v2.py`)**: Ingestion engines that process WhatsApp databases and generate markdown nodes.
- **Hermes Agent (`hermes_agent.py`)**: Daily strategic digest generator that reads recent brain updates and produces an executive intelligence report.
- **Brain Ontology**: Organized into `concepts/`, `projects/`, `persons/`, `orgs/`, `events/`, `tasks/`, `decisions/`, `metrics/`, `resources/`, and `questions/`.

## Tech Stack

- Python 3.10+
- `google-genai` (Gemini API)
- `rich` (CLI progress bars and styling)
- `python-dotenv` (environment configuration)
- SQLite (WhatsApp database storage)

## Quick Start

1. Clone the repo:
   ```bash
   git clone <repo-url>.git
   cd llm_wiki_sandbox
   ```

2. Create your environment file:
   ```bash
   cp .env.example .env
   # Edit .env and add your GEMINI_API_KEY
   ```

3. Install dependencies:
   ```bash
   pip install -r requirements.txt
   ```

4. Place your WhatsApp databases (`messages.db` and `whatsapp.db`) in the project root.

5. Run the bootstrap:
   ```bash
   python gbrain_cli_v2.py --bootstrap
   ```

6. Run specific passes:
   ```bash
   python gbrain_cli_v2.py --all
   ```

7. Generate the daily Hermes report:
   ```bash
   python hermes_agent.py
   ```

## Architecture

See [plan.md](plan.md) and [system_architecture.md](system_architecture.md) for detailed design documentation.

## Security Note

- **Never commit `.env` or real databases to Git.**
- The `brain/` folder contains derived data from private conversations — keep it out of version control.
- Use `.env.example` as a template for required environment variables.

## License

MIT
