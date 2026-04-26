import os
import sqlite3
import datetime
import json
import sys
from pathlib import Path
from rich.console import Console
from rich.progress import Progress, SpinnerColumn, TextColumn, BarColumn, TaskProgressColumn
from google import genai
from google.genai import types
from dotenv import load_dotenv
import time
import argparse

console = Console()

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
# Load env from project root
load_dotenv(os.path.join(SCRIPT_DIR, '.env'))

MESSAGES_DB_PATH = os.path.join(SCRIPT_DIR, 'messages.db')
WHATSAPP_DB_PATH = os.path.join(SCRIPT_DIR, 'whatsapp.db')
BRAIN_DIR = os.path.join(SCRIPT_DIR, 'brain')
STATE_FILE = os.path.join(SCRIPT_DIR, '.sync_state')

# Configurable owner name for message attribution
OWNER_NAME = os.environ.get("BRAIN_OWNER_NAME", "User")

# Ensure brain folders exist
FOLDERS = ['concept', 'project', 'person', 'org', 'event']
for f in FOLDERS:
    os.makedirs(os.path.join(BRAIN_DIR, f"{f}s"), exist_ok=True)

# Instantiate Gemini Client
client = genai.Client(
    api_key=os.environ.get("GEMINI_API_KEY"),
    http_options={"timeout": 600000}
)

def get_message_history(since_timestamp=None):
    if not os.path.exists(MESSAGES_DB_PATH) or not os.path.exists(WHATSAPP_DB_PATH):
        console.print("[red]Database not found. Did you run sync_dbs.sh?[/red]")
        sys.exit(1)

    conn = sqlite3.connect(MESSAGES_DB_PATH)
    conn.row_factory = sqlite3.Row
    cursor = conn.cursor()
    conn.execute(f"ATTACH DATABASE '{WHATSAPP_DB_PATH}' AS whatsapp_db")

    base_query = f"""
    SELECT
        m.id, m.chat_jid, m.content, m.timestamp, m.is_from_me,
        COALESCE(c.full_name, c.push_name, c.first_name, c.business_name, SUBSTR(ms.sender_jid, 1, INSTR(ms.sender_jid, '@') - 1)) as sender_name,
        ch.name as chat_name
    FROM messages m
    LEFT JOIN chats ch ON m.chat_jid = ch.jid
    LEFT JOIN whatsapp_db.whatsmeow_message_secrets ms ON m.id = ms.message_id AND m.chat_jid = ms.chat_jid
    LEFT JOIN whatsapp_db.whatsmeow_contacts c ON ms.sender_jid = c.their_jid
    LEFT JOIN whatsapp_db.whatsmeow_chat_settings cs ON m.chat_jid = cs.chat_jid
    WHERE m.content IS NOT NULL AND m.content != ''
      AND m.chat_jid != 'status@broadcast'
      AND (m.chat_jid LIKE '%@g.us' OR m.chat_jid LIKE '%@s.whatsapp.net')
      AND (cs.archived IS NULL OR cs.archived = 0)
    """

    params = ()
    if since_timestamp:
        base_query += " AND m.timestamp > ?"
        params = (since_timestamp,)
    else:
        # Default bootstrap looks back 14 days initially to avoid too large loads for demonstration
        now = datetime.datetime.now(datetime.timezone.utc)
        start_date = now - datetime.timedelta(days=14)
        base_query += " AND m.timestamp >= ?"
        params = (start_date.isoformat(),)

    base_query += " ORDER BY m.timestamp ASC;"

    cursor.execute(base_query, params)
    rows = cursor.fetchall()
    
    messages = []
    max_timestamp = since_timestamp or ""

    for row in rows:
        try:
            dt = datetime.datetime.fromisoformat(row['timestamp'].replace(' ', 'T'))
        except ValueError:
            dt = datetime.datetime.now()
            
        time_str = dt.strftime("%Y-%m-%d %H:%M")
        raw_ts = row['timestamp']
        if raw_ts > max_timestamp:
            max_timestamp = raw_ts
            
        sender = OWNER_NAME if row['is_from_me'] else (row['sender_name'] or "Unknown")
        chat = row['chat_name'] or str(row['chat_jid']).split('@')[0]
        content = row['content'].strip()
        messages.append(f"[{time_str}] (Chat: {chat}) {sender}: {content}")

    conn.close()
    return messages, max_timestamp

def chunk_messages(messages, chunk_size=800):
    for i in range(0, len(messages), chunk_size):
        yield messages[i:i + chunk_size]

def extract_entities_from_chunk(chunk):
    text_chunk = "\n".join(chunk)
    system_instruction = "You are a GBrain data ingestion engine mapping raw text to structured brain entities."
    prompt = f"""
We are building a structured Second Brain from WhatsApp conversations. 
Analyze the following batch of messages and identify the most notable concepts, projects, people, orgs, and events.

You MUST respond with a valid JSON array of dictionaries. Do not include markdown formatting or backticks around the JSON. Look only at the provided data.
Each object must have exactly:
- "type": must be one of ["concept", "project", "person", "org", "event"]
- "name": a short recognizable name (e.g. "CRED MTU Growth" or "Alice")
- "compiled_truth": a brief summary explaining what this entity is or its current status based ONLY on the evidence in the chat.
- "timeline_entry": the most valuable direct quote or derived fact along with the date and source from the chunk (e.g. "2026-04-10: User asked to review the design [CRED Design Team]").

Chat Data:
{text_chunk}
"""
    try:
        response = client.models.generate_content(
            model='gemini-3.1-flash-lite-preview',
            contents=prompt,
            config=types.GenerateContentConfig(
                system_instruction=system_instruction,
                temperature=0.1,
                response_mime_type="application/json"
            )
        )
        data = json.loads(response.text)
        return data if isinstance(data, list) else []
    except Exception as e:
        console.print(f"[red]Extraction error: {e}[/red]")
        return []

def safe_filename(name):
    valid = "".join(c for c in name.lower() if c.isalnum() or c in (' ', '-', '_')).strip()
    return valid.replace(' ', '_')

def process_and_write(entities):
    for ent in entities:
        t = ent.get('type')
        if t not in FOLDERS: continue
        
        name = ent.get('name', 'unknown')
        truth = ent.get('compiled_truth', '')
        timeline = ent.get('timeline_entry', '')
        if not name or not truth: continue
        
        filename = safe_filename(name) + ".md"
        filepath = os.path.join(BRAIN_DIR, f"{t}s", filename)
        
        if os.path.exists(filepath):
            # Update existing file: read, replace compiled truth, append timeline
            with open(filepath, 'r', encoding='utf-8') as f:
                content = f.read()
            
            parts = content.split('---')
            if len(parts) >= 4:
                # Assuming format: ---\ntype: x\ntitle: y\n---\ntruth\n---\ntimeline...
                frontmatter = parts[1]
                existing_truth = parts[2]
                existing_timeline = "---".join(parts[3:])
            else:
                frontmatter = f"\ntype: {t}\ntitle: {name}\n"
                existing_truth = content
                existing_timeline = ""

            new_content = f"---{frontmatter}---{truth}\n---{existing_timeline}\n- {timeline}\n"
            with open(filepath, 'w', encoding='utf-8') as f:
                f.write(new_content)
        else:
            # Create new file
            new_content = f"---\ntype: {t}\ntitle: {name}\n---\n{truth}\n---\n- {timeline}\n"
            with open(filepath, 'w', encoding='utf-8') as f:
                f.write(new_content)

def run_ingestion(bootstrap=False):
    action_type = "Bootstrap (Backfill)" if bootstrap else "Recurring Sync"
    console.print(f"[bold cyan]GBrain WhatsApp Ingestion Engine started: {action_type}[/bold cyan]")
    
    last_timestamp = None
    if not bootstrap and os.path.exists(STATE_FILE):
        with open(STATE_FILE, 'r') as f:
            last_timestamp = f.read().strip()
            
    with console.status("[bold yellow]Querying WhatsApp DB...[/bold yellow]"):
        messages, new_max_ts = get_message_history(since_timestamp=last_timestamp)
        
    if not messages:
        console.print("[green]No new messages found. System is fully synced.[/green]")
        return
        
    console.print(f"Loaded [bold]{len(messages)}[/bold] new message(s) from store.")
    
    chunks = list(chunk_messages(messages, chunk_size=800))
    total_chunks = len(chunks)
    
    all_entities = []
    with Progress(
        SpinnerColumn(),
        TextColumn("[progress.description]{task.description}"),
        BarColumn(),
        TaskProgressColumn(),
        console=console
    ) as progress:
        task = progress.add_task(f"[cyan]Extracting Knowledge using gemini-3.1-flash-lite...[/cyan]", total=total_chunks)
        
        for i, chunk in enumerate(chunks):
            if i > 0:
                time.sleep(3) # Small delay
                
            entities = extract_entities_from_chunk(chunk)
            if entities:
                all_entities.extend(entities)
            progress.advance(task)
            
    console.print(f"[bold magenta]Classified {len(all_entities)} structural concepts. Writing to Graph Markdown nodes...[/bold magenta]")
    process_and_write(all_entities)
    
    if new_max_ts:
        with open(STATE_FILE, 'w') as f:
            f.write(new_max_ts)
            
    console.print("[bold green]✅ Ingestion Pipeline Workflow Complete![/bold green]")

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description='GBrain WhatsApp Extractor')
    parser.add_argument('--bootstrap', action='store_true', help='Perform one-time 14-day history ingestion')
    parser.add_argument('--sync', action='store_true', help='Execute continuous delta ingestion based on state watermark')
    args = parser.parse_args()
    
    if args.bootstrap:
        run_ingestion(bootstrap=True)
    elif args.sync:
        run_ingestion(bootstrap=False)
    else:
        parser.print_help()
