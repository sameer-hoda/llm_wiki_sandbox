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

# Ensure all ontology folders exist
FOLDERS = ['concept', 'project', 'person', 'org', 'event', 'task', 'decision', 'metric', 'resource', 'question']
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

    # Expanded query to include media types, URLs, and filenames
    base_query = f"""
    SELECT
        m.id, m.chat_jid, m.content, m.timestamp, m.is_from_me,
        m.media_type, m.filename, m.url,
        COALESCE(c.full_name, c.push_name, c.first_name, c.business_name, SUBSTR(ms.sender_jid, 1, INSTR(ms.sender_jid, '@') - 1)) as sender_name,
        ch.name as chat_name
    FROM messages m
    LEFT JOIN chats ch ON m.chat_jid = ch.jid
    LEFT JOIN whatsapp_db.whatsmeow_message_secrets ms ON m.id = ms.message_id AND m.chat_jid = ms.chat_jid
    LEFT JOIN whatsapp_db.whatsmeow_contacts c ON ms.sender_jid = c.their_jid
    LEFT JOIN whatsapp_db.whatsmeow_chat_settings cs ON m.chat_jid = cs.chat_jid
    WHERE (m.content IS NOT NULL AND m.content != '')
       OR (m.media_type IS NOT NULL)
      AND m.chat_jid != 'status@broadcast'
      AND (m.chat_jid LIKE '%@g.us' OR m.chat_jid LIKE '%@s.whatsapp.net')
      AND (cs.archived IS NULL OR cs.archived = 0)
    """

    params = ()
    if since_timestamp:
        base_query += " AND m.timestamp > ?"
        params = (since_timestamp,)
    else:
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
        
        # Build enriched content
        content_parts = []
        if row['content']:
            content_parts.append(row['content'].strip())
        if row['media_type']:
            media_info = f"[Shared {row['media_type']}"
            if row['filename']: media_info += f": {row['filename']}"
            if row['url']: media_info += f" | {row['url']}"
            media_info += "]"
            content_parts.append(media_info)
            
        content = " ".join(content_parts)
        if not content.strip():
            continue
            
        messages.append(f"[{time_str}] (Chat: {chat}) (ID: {row['id']}) {sender}: {content}")

    conn.close()
    return messages, max_timestamp

def chunk_messages(messages, chunk_size=800, overlap=100):
    """Yield successive chunks with overlap."""
    step = chunk_size - overlap
    if step <= 0: step = chunk_size
    
    for i in range(0, len(messages), step):
        yield messages[i:i + chunk_size]

def extract_entities_from_chunk(chunk):
    text_chunk = "\n".join(chunk)
    system_instruction = "You are a Strategic Knowledge Graph ingestion engine. You extract rich entities and link them using [[Wikilinks]]."
    prompt = f"""
Analyze the following batch of messages. Your goal is to map unstructured conversations into a strategic knowledge graph.
Extract the most notable entities. You MUST use [[Wikilinks]] within the 'compiled_truth' when referencing other extracted entities to build connections.

Categories to extract:
- "concept": High-level themes or strategies.
- "project": Bodies of work, initiatives.
- "person": Key individuals mentioned.
- "org": Internal teams or external companies.
- "event": Specific meetings or milestones.
- "task": Explicit action items or to-dos assigned.
- "decision": Pivotal approvals or pivots.
- "metric": Hard data points, KPIs, or targets.
- "resource": Shared links, documents, or media.
- "question": Blockers or unresolved queries.

You MUST respond with a valid JSON array of dictionaries.
Each object must have exactly:
- "type": must be one of ["concept", "project", "person", "org", "event", "task", "decision", "metric", "resource", "question"]
- "name": Formal recognizable name (e.g. "CRED MTU Growth", "Bio-Auth Scaling").
- "status": Optional string ("Active", "Completed", "Paused", "Pending").
- "compiled_truth": A synthesized summary, context, or definition. MUST contain [[Wikilinks]] to other entities where applicable. Do not append timeline facts here.
- "timeline_entry": The exact fact, update, or direct quote, along with its timestamp, source chat, and Message ID.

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
        
        raw_text = response.text.strip()
        if raw_text.startswith("```"):
            lines = raw_text.splitlines()
            if lines[0].startswith("```"): lines = lines[1:]
            if lines[-1].startswith("```"): lines = lines[:-1]
            raw_text = "\n".join(lines).strip()
            
        data = json.loads(raw_text)
        return data if isinstance(data, list) else []
    except Exception as e:
        console.print(f"[red]Extraction error on chunk: {e}[/red]")
        return []

def smart_merge_truth(existing_truth, new_timeline_entry):
    """Uses LLM to intelligently update the compiled truth based on new facts."""
    prompt = f"""
You are a Knowledge Graph Reducer. 
You are given an existing 'Compiled Truth' about an entity, and a 'New Fact'.
Your task is to merge the new fact into the existing truth.
- If the new fact updates or contradicts the old truth, update the narrative.
- If it's a new detail, integrate it smoothly.
- Maintain existing [[Wikilinks]] and add new ones if relevant.
- Keep it concise. Return ONLY the new compiled truth string.

Existing Truth:
{existing_truth}

New Fact:
{new_timeline_entry}
"""
    try:
        response = client.models.generate_content(
            model='gemini-3.1-flash-lite-preview',
            contents=prompt,
            config=types.GenerateContentConfig(
                temperature=0.2,
            )
        )
        return response.text.strip()
    except:
        return existing_truth

def safe_filename(name):
    valid = "".join(c for c in name.lower() if c.isalnum() or c in (' ', '-', '_')).strip()
    return valid.replace(' ', '_')

def get_active_senders(min_messages=30):
    """Query DB for all real human senders above a message threshold."""
    conn = sqlite3.connect(MESSAGES_DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute(f"ATTACH DATABASE '{WHATSAPP_DB_PATH}' AS whatsapp_db")
    cur = conn.cursor()

    cur.execute("""
        SELECT
            COALESCE(c.full_name, c.push_name, c.first_name, c.business_name,
                     SUBSTR(ms.sender_jid, 1, INSTR(ms.sender_jid, '@') - 1)) as sender_name,
            ms.sender_jid,
            COUNT(*) as msg_count
        FROM messages m
        LEFT JOIN whatsapp_db.whatsmeow_message_secrets ms
            ON m.id = ms.message_id AND m.chat_jid = ms.chat_jid
        LEFT JOIN whatsapp_db.whatsmeow_contacts c ON ms.sender_jid = c.their_jid
        WHERE m.is_from_me = 0
          AND m.content IS NOT NULL AND m.content != ''
          AND ms.sender_jid IS NOT NULL
          AND ms.sender_jid NOT LIKE '%@g.us'
        GROUP BY ms.sender_jid
        HAVING msg_count >= ? AND LENGTH(sender_name) > 2
        ORDER BY msg_count DESC
    """, (min_messages,))

    senders = [dict(r) for r in cur.fetchall()]
    conn.close()
    return senders

def get_sample_messages_for_sender(sender_jid, limit=40):
    """Fetch a sample of messages (across different chats) for a given sender."""
    conn = sqlite3.connect(MESSAGES_DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute(f"ATTACH DATABASE '{WHATSAPP_DB_PATH}' AS whatsapp_db")
    cur = conn.cursor()

    cur.execute("""
        SELECT m.content, m.timestamp, ch.name as chat_name, m.chat_jid
        FROM messages m
        LEFT JOIN chats ch ON m.chat_jid = ch.jid
        LEFT JOIN whatsapp_db.whatsmeow_message_secrets ms
            ON m.id = ms.message_id AND m.chat_jid = ms.chat_jid
        WHERE ms.sender_jid = ?
          AND m.content IS NOT NULL AND m.content != ''
        ORDER BY RANDOM()
        LIMIT ?
    """, (sender_jid, limit))

    rows = cur.fetchall()
    conn.close()
    return rows

def generate_person_profile(sender_name, sender_jid, msg_count, sample_messages):
    """Use LLM to generate a rich person profile from message samples."""
    sample_text = "\n".join(
        f"[{r['timestamp'][:16]}] (Chat: {r['chat_name'] or r['chat_jid'].split('@')[0]}): {r['content'].strip()}"
        for r in sample_messages
    )
    prompt = f"""
You are building a Strategic Knowledge Graph. Generate a person profile node for:

Name: {sender_name}
Total messages in 14-day window: {msg_count}
Sample of their messages:
{sample_text}

Based on ONLY the evidence above, write a concise 'compiled_truth' (2-4 sentences) covering:
- Their likely role or relationship
- Key topics they discuss or drive
- Communication style or patterns
- Links to other entities using [[Wikilinks]] where applicable

Also write a single 'timeline_entry' summarizing their most notable recent contribution.

Respond with a valid JSON object (not array):
{{
  "compiled_truth": "...",
  "timeline_entry": "..."
}}
"""
    try:
        response = client.models.generate_content(
            model='gemini-3.1-flash-lite-preview',
            contents=prompt,
            config=types.GenerateContentConfig(
                temperature=0.2,
                response_mime_type="application/json"
            )
        )
        raw = response.text.strip()
        if raw.startswith("```"):
            lines = raw.splitlines()
            if lines[0].startswith("```"): lines = lines[1:]
            if lines[-1].startswith("```"): lines = lines[:-1]
            raw = "\n".join(lines).strip()
        return json.loads(raw)
    except Exception as e:
        console.print(f"[red]Profile generation error for {sender_name}: {e}[/red]")
        return None

def bootstrap_persons(min_messages=30):
    """Dedicated pass to bootstrap person nodes from DB sender statistics."""
    console.print("[bold cyan]GBrain Person Bootstrap started[/bold cyan]")
    console.print(f"Querying senders with >= {min_messages} messages...")

    senders = get_active_senders(min_messages=min_messages)
    console.print(f"Found [bold]{len(senders)}[/bold] active senders to profile.")

    persons_dir = os.path.join(BRAIN_DIR, "persons")
    os.makedirs(persons_dir, exist_ok=True)

    with Progress(
        SpinnerColumn(),
        TextColumn("[progress.description]{task.description}"),
        BarColumn(),
        TaskProgressColumn(),
        console=console
    ) as progress:
        task = progress.add_task("[cyan]Profiling persons...", total=len(senders))

        for i, sender in enumerate(senders):
            name = sender['sender_name']
            jid = sender['sender_jid']
            count = sender['msg_count']

            progress.update(task, description=f"[cyan]Profiling: [bold]{name}[/bold] ({count} msgs)")

            if i > 0 and i % 5 == 0:
                time.sleep(2)  # Rate limit courtesy pause

            samples = get_sample_messages_for_sender(jid, limit=40)
            if not samples:
                progress.advance(task)
                continue

            profile = generate_person_profile(name, jid, count, samples)
            if not profile:
                progress.advance(task)
                continue

            truth = profile.get('compiled_truth', '')
            timeline = profile.get('timeline_entry', '')

            filename = safe_filename(name) + ".md"
            filepath = os.path.join(persons_dir, filename)

            if os.path.exists(filepath):
                with open(filepath, 'r', encoding='utf-8') as f:
                    content = f.read()
                parts = content.split('---')
                if len(parts) >= 4:
                    frontmatter = parts[1]
                    existing_truth = parts[2].strip()
                    existing_timeline = "---".join(parts[3:]).strip()
                    updated_truth = smart_merge_truth(existing_truth, truth)
                else:
                    frontmatter = f"\ntype: person\ntitle: {name}\nmsg_count: {count}\n"
                    updated_truth = truth
                    existing_timeline = ""
                new_content = f"---{frontmatter}---\n{updated_truth}\n---\n{existing_timeline}\n- {timeline}\n"
            else:
                new_content = (
                    f"---\ntype: person\ntitle: {name}\nmsg_count: {count}\n---\n"
                    f"{truth}\n---\n- {timeline}\n"
                )

            with open(filepath, 'w', encoding='utf-8') as f:
                f.write(new_content)

            progress.advance(task)

    console.print(f"[bold green]✅ Person Bootstrap Complete! {len(senders)} person nodes written to brain/persons/[/bold green]")

def get_group_chats(min_messages=30):
    """Return all active group chats above message threshold."""
    conn = sqlite3.connect(MESSAGES_DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute(f"ATTACH DATABASE '{WHATSAPP_DB_PATH}' AS whatsapp_db")
    cur = conn.cursor()
    cur.execute("""
        SELECT ch.jid, ch.name as chat_name, COUNT(*) as msg_count
        FROM messages m
        JOIN chats ch ON m.chat_jid = ch.jid
        WHERE m.chat_jid LIKE '%@g.us'
          AND ch.name IS NOT NULL AND ch.name != ''
          AND (m.content IS NOT NULL AND m.content != '')
        GROUP BY ch.jid
        HAVING msg_count >= ?
        ORDER BY msg_count DESC
    """, (min_messages,))
    chats = [dict(r) for r in cur.fetchall()]
    conn.close()
    return chats

def get_sample_messages_for_chat(chat_jid, limit=60):
    """Fetch a sample of messages from a group chat."""
    conn = sqlite3.connect(MESSAGES_DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute(f"ATTACH DATABASE '{WHATSAPP_DB_PATH}' AS whatsapp_db")
    cur = conn.cursor()
    cur.execute("""
        SELECT m.content, m.timestamp, m.is_from_me,
               COALESCE(c.full_name, c.push_name, c.first_name,
                        SUBSTR(ms.sender_jid, 1, INSTR(ms.sender_jid, '@') - 1)) as sender_name
        FROM messages m
        LEFT JOIN whatsapp_db.whatsmeow_message_secrets ms
            ON m.id = ms.message_id AND m.chat_jid = ms.chat_jid
        LEFT JOIN whatsapp_db.whatsmeow_contacts c ON ms.sender_jid = c.their_jid
        WHERE m.chat_jid = ? AND m.content IS NOT NULL AND m.content != ''
        ORDER BY m.timestamp DESC
        LIMIT ?
    """, (chat_jid, limit))
    rows = cur.fetchall()
    conn.close()
    return rows

def generate_project_profile(chat_name, msg_count, sample_messages):
    """Use LLM to generate a project node from group chat messages."""
    sample_text = "\n".join(
        f"[{r['timestamp'][:16]}] {OWNER_NAME if r['is_from_me'] else (r['sender_name'] or 'Unknown')}: {r['content'].strip()}"
        for r in reversed(list(sample_messages)[:60])
    )
    prompt = f"""
You are building a Strategic Knowledge Graph. Generate a project/context node for this WhatsApp group chat.

Group Name: {chat_name}
Total messages in 14-day window: {msg_count}
Recent messages sample:
{sample_text}

Based ONLY on the evidence above, write:
- "compiled_truth": 2-4 sentences describing the purpose of this group, current status, key themes, and major participants. Use [[Wikilinks]] to link [[persons]], [[projects]], or [[orgs]] where relevant.
- "status": one of Active/Paused/Completed/Personal
- "timeline_entry": the single most notable recent update, decision, or milestone from this chat.

Respond with a valid JSON object:
{{"compiled_truth": "...", "status": "...", "timeline_entry": "..."}}
"""
    try:
        response = client.models.generate_content(
            model='gemini-3.1-flash-lite-preview',
            contents=prompt,
            config=types.GenerateContentConfig(temperature=0.2, response_mime_type="application/json")
        )
        raw = response.text.strip()
        if raw.startswith("```"):
            lines = raw.splitlines()
            if lines[0].startswith("```"): lines = lines[1:]
            if lines[-1].startswith("```"): lines = lines[:-1]
            raw = "\n".join(lines).strip()
        return json.loads(raw)
    except Exception as e:
        console.print(f"[red]Project profile error for '{chat_name}': {e}[/red]")
        return None

def bootstrap_projects(min_messages=30, skip_existing=True):
    """Dedicated pass: create project nodes from group chat metadata."""
    console.print("[bold cyan]GBrain Project Bootstrap started[/bold cyan]")
    chats = get_group_chats(min_messages=min_messages)
    console.print(f"Found [bold]{len(chats)}[/bold] active group chats (>= {min_messages} msgs).")

    projects_dir = os.path.join(BRAIN_DIR, "projects")
    os.makedirs(projects_dir, exist_ok=True)

    with Progress(
        SpinnerColumn(),
        TextColumn("[progress.description]{task.description}"),
        BarColumn(),
        TaskProgressColumn(),
        console=console
    ) as progress:
        task = progress.add_task("[cyan]Profiling group chats...", total=len(chats))

        written = 0
        for i, chat in enumerate(chats):
            name = chat['chat_name']
            jid = chat['jid']
            count = chat['msg_count']

            filename = safe_filename(name) + ".md"
            filepath = os.path.join(projects_dir, filename)

            if skip_existing and os.path.exists(filepath):
                progress.advance(task)
                continue

            progress.update(task, description=f"[cyan]Profiling chat: [bold]{name}[/bold] ({count} msgs)")

            if i > 0 and i % 5 == 0:
                time.sleep(2)

            samples = get_sample_messages_for_chat(jid, limit=60)
            if not samples:
                progress.advance(task)
                continue

            profile = generate_project_profile(name, count, samples)
            if not profile:
                progress.advance(task)
                continue

            truth = profile.get('compiled_truth', '')
            status = profile.get('status', '')
            timeline = profile.get('timeline_entry', '')
            status_field = f"\nstatus: {status}" if status else ""

            new_content = (
                f"---\ntype: project\ntitle: {name}\nchat_jid: {jid}\nmsg_count: {count}{status_field}\n---\n"
                f"{truth}\n---\n- {timeline}\n"
            )
            with open(filepath, 'w', encoding='utf-8') as f:
                f.write(new_content)
            written += 1
            progress.advance(task)

    console.print(f"[bold green]✅ Project Bootstrap Complete! {written} new project nodes written to brain/projects/[/bold green]")


def get_event_messages():
    """Fetch messages with explicit meeting/event/milestone language."""
    conn = sqlite3.connect(MESSAGES_DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute(f"ATTACH DATABASE '{WHATSAPP_DB_PATH}' AS whatsapp_db")
    cur = conn.cursor()
    cur.execute("""
        SELECT m.content, m.timestamp, m.is_from_me, ch.name as chat_name,
               COALESCE(c.full_name, c.push_name, c.first_name,
                        SUBSTR(ms.sender_jid, 1, INSTR(ms.sender_jid, '@') - 1)) as sender_name
        FROM messages m
        LEFT JOIN chats ch ON m.chat_jid = ch.jid
        LEFT JOIN whatsapp_db.whatsmeow_message_secrets ms
            ON m.id = ms.message_id AND m.chat_jid = ms.chat_jid
        LEFT JOIN whatsapp_db.whatsmeow_contacts c ON ms.sender_jid = c.their_jid
        WHERE m.content IS NOT NULL AND m.content != ''
          AND LENGTH(m.content) BETWEEN 20 AND 500
          AND (
            LOWER(m.content) LIKE '%meeting%' OR
            LOWER(m.content) LIKE '% sync%' OR
            LOWER(m.content) LIKE '%call at%' OR
            LOWER(m.content) LIKE '%debrief%' OR
            LOWER(m.content) LIKE '%launch%' OR
            LOWER(m.content) LIKE '%go-live%' OR
            LOWER(m.content) LIKE '%milestone%' OR
            LOWER(m.content) LIKE '%kickoff%' OR
            LOWER(m.content) LIKE '%offsite%' OR
            LOWER(m.content) LIKE '%town hall%'
          )
          AND m.chat_jid != 'status@broadcast'
        ORDER BY m.timestamp DESC
        LIMIT 500
    """)
    rows = cur.fetchall()
    conn.close()
    return rows

def bootstrap_events():
    """Dedicated pass: extract named event nodes from meeting/milestone messages."""
    console.print("[bold cyan]GBrain Event Bootstrap started[/bold cyan]")

    with console.status("[yellow]Fetching event-language messages..."):
        rows = get_event_messages()
    console.print(f"Found [bold]{len(rows)}[/bold] candidate event messages.")

    # Format into text chunks for LLM
    lines = [
        f"[{r['timestamp'][:16]}] (Chat: {r['chat_name'] or '?'}) "
        f"{'User' if r['is_from_me'] else (r['sender_name'] or 'Unknown')}: {r['content'].strip()}"
        for r in rows
    ]
    # Process in chunks of 200 messages
    event_chunks = [lines[i:i+200] for i in range(0, len(lines), 200)]

    all_events = []
    with Progress(
        SpinnerColumn(),
        TextColumn("[progress.description]{task.description}"),
        BarColumn(),
        TaskProgressColumn(),
        console=console
    ) as progress:
        task = progress.add_task("[cyan]Extracting events...", total=len(event_chunks))

        for i, chunk in enumerate(event_chunks):
            if i > 0: time.sleep(2)
            text = "\n".join(chunk)
            prompt = f"""
Analyze these WhatsApp messages for distinct named events (meetings, syncs, launches, offsites, milestones).
Group related messages into a single event. Do NOT create duplicates.

For each distinct event extract:
- "name": Short event name (e.g. "Bio-Auth Launch Sync", "BLR Offsite April 2026")
- "type": must be "event"
- "status": one of Upcoming/Completed/Recurring
- "compiled_truth": 1-3 sentences describing the event, participants, and outcome if known. Use [[Wikilinks]].
- "timeline_entry": the key message or outcome with date and source chat.

Respond with a valid JSON array. Only include clearly named/described events, not vague meeting mentions.

Messages:
{text}
"""
            try:
                response = client.models.generate_content(
                    model='gemini-3.1-flash-lite-preview',
                    contents=prompt,
                    config=types.GenerateContentConfig(temperature=0.1, response_mime_type="application/json")
                )
                raw = response.text.strip()
                if raw.startswith("```"):
                    lns = raw.splitlines()
                    if lns[0].startswith("```"): lns = lns[1:]
                    if lns[-1].startswith("```"): lns = lns[:-1]
                    raw = "\n".join(lns).strip()
                data = json.loads(raw)
                if isinstance(data, list):
                    all_events.extend(data)
            except Exception as e:
                console.print(f"[red]Event extraction error: {e}[/red]")
            progress.advance(task)

    console.print(f"Extracted [bold]{len(all_events)}[/bold] event nodes. Writing...")
    events_dir = os.path.join(BRAIN_DIR, "events")
    os.makedirs(events_dir, exist_ok=True)
    written = 0
    for ev in all_events:
        name = ev.get('name', '')
        truth = ev.get('compiled_truth', '')
        timeline = ev.get('timeline_entry', '')
        status = ev.get('status', '')
        if not name or not truth: continue
        filename = safe_filename(name) + ".md"
        filepath = os.path.join(events_dir, filename)
        status_field = f"\nstatus: {status}" if status else ""
        if not os.path.exists(filepath):
            new_content = f"---\ntype: event\ntitle: {name}{status_field}\n---\n{truth}\n---\n- {timeline}\n"
            with open(filepath, 'w', encoding='utf-8') as f:
                f.write(new_content)
            written += 1

    console.print(f"[bold green]✅ Event Bootstrap Complete! {written} new event nodes written to brain/events/[/bold green]")


def process_and_write(entities):
    with Progress(
        SpinnerColumn(),
        TextColumn("[progress.description]{task.description}"),
        BarColumn(),
        TaskProgressColumn(),
        console=console
    ) as progress:
        task = progress.add_task("[yellow]Merging nodes and updating 'Compiled Truth'...", total=len(entities))
        
        for ent in entities:
            t = ent.get('type')
            if t not in FOLDERS: 
                progress.advance(task)
                continue
            
            name = ent.get('name', 'unknown')
            status = ent.get('status', '')
            truth = ent.get('compiled_truth', '')
            timeline = ent.get('timeline_entry', '')
            if not name or not truth: 
                progress.advance(task)
                continue
            
            filename = safe_filename(name) + ".md"
            filepath = os.path.join(BRAIN_DIR, f"{t}s", filename)
            
            status_field = f"\nstatus: {status}" if status else ""
            
            progress.update(task, description=f"[yellow]Merging node: [bold]{name}[/bold]...")
            
            if os.path.exists(filepath):
                with open(filepath, 'r', encoding='utf-8') as f:
                    content = f.read()
                
                parts = content.split('---')
                if len(parts) >= 4:
                    frontmatter = parts[1]
                    existing_truth = parts[2].strip()
                    existing_timeline = "---".join(parts[3:]).strip()
                    
                    # Smart merge truth
                    updated_truth = smart_merge_truth(existing_truth, timeline)
                    
                else:
                    frontmatter = f"\ntype: {t}\ntitle: {name}{status_field}\n"
                    updated_truth = truth
                    existing_timeline = content

                new_content = f"---{frontmatter}---{updated_truth}\n---\n{existing_timeline}\n- {timeline}\n"
                with open(filepath, 'w', encoding='utf-8') as f:
                    f.write(new_content)
            else:
                new_content = f"---\ntype: {t}\ntitle: {name}{status_field}\n---\n{truth}\n---\n- {timeline}\n"
                with open(filepath, 'w', encoding='utf-8') as f:
                    f.write(new_content)
                    
            progress.advance(task)

def run_ingestion(bootstrap=False):
    action_type = "Bootstrap (Backfill)" if bootstrap else "Recurring Sync"
    console.print(f"[bold cyan]GBrain Strategic Graph Ingestion Engine (v2) started: {action_type}[/bold cyan]")
    
    last_timestamp = None
    if not bootstrap and os.path.exists(STATE_FILE):
        with open(STATE_FILE, 'r') as f:
            last_timestamp = f.read().strip()
            
    with console.status("[bold yellow]Querying WhatsApp DB (with metadata)...[/bold yellow]"):
        messages, new_max_ts = get_message_history(since_timestamp=last_timestamp)
        
    if not messages:
        console.print("[green]No new messages found. System is fully synced.[/green]")
        return
        
    console.print(f"Loaded [bold]{len(messages)}[/bold] new message(s) from store.")
    
    chunks = list(chunk_messages(messages, chunk_size=800, overlap=100))
    total_chunks = len(chunks)
    
    all_entities = []
    with Progress(
        SpinnerColumn(),
        TextColumn("[progress.description]{task.description}"),
        BarColumn(),
        TaskProgressColumn(),
        console=console
    ) as progress:
        task = progress.add_task(f"[cyan]Extracting Strategic Graph using gemini-3.1-flash-lite...[/cyan]", total=total_chunks)
        
        for i, chunk in enumerate(chunks):
            if i > 0:
                time.sleep(3) 
                
            entities = extract_entities_from_chunk(chunk)
            if entities:
                all_entities.extend(entities)
            progress.advance(task)
            
    console.print(f"[bold magenta]Classified {len(all_entities)} strategic nodes. Reducing and merging into Graph...[/bold magenta]")
    
    process_and_write(all_entities)
    
    if new_max_ts:
        with open(STATE_FILE, 'w') as f:
            f.write(new_max_ts)
            
    console.print("[bold green]✅ Strategic Knowledge Graph Ingestion Complete![/bold green]")


# ════════════════════════════════════════════════════════════════════
# SHARED HELPER: Generic "fetch keyword-filtered messages" SQL query
# ════════════════════════════════════════════════════════════════════

def fetch_keyword_messages(keyword_clauses, limit=600, min_len=15, max_len=600):
    """Fetch messages matching any of the keyword LIKE clauses."""
    conn = sqlite3.connect(MESSAGES_DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute(f"ATTACH DATABASE '{WHATSAPP_DB_PATH}' AS whatsapp_db")
    cur = conn.cursor()
    where = " OR ".join(keyword_clauses)
    cur.execute(f"""
        SELECT m.content, m.timestamp, m.is_from_me, ch.name as chat_name,
               COALESCE(c.full_name, c.push_name, c.first_name,
                        SUBSTR(ms.sender_jid, 1, INSTR(ms.sender_jid, '@') - 1)) as sender_name
        FROM messages m
        LEFT JOIN chats ch ON m.chat_jid = ch.jid
        LEFT JOIN whatsapp_db.whatsmeow_message_secrets ms
            ON m.id = ms.message_id AND m.chat_jid = ms.chat_jid
        LEFT JOIN whatsapp_db.whatsmeow_contacts c ON ms.sender_jid = c.their_jid
        WHERE m.content IS NOT NULL AND m.content != ''
          AND LENGTH(m.content) BETWEEN {min_len} AND {max_len}
          AND m.chat_jid != 'status@broadcast'
          AND ({where})
        ORDER BY m.timestamp DESC
        LIMIT {limit}
    """)
    rows = cur.fetchall()
    conn.close()
    return rows

def format_rows(rows):
    return [
        f"[{r['timestamp'][:16]}] (Chat: {r['chat_name'] or '?'}) "
        f"{OWNER_NAME if r['is_from_me'] else (r['sender_name'] or 'Unknown')}: {r['content'].strip()}"
        for r in rows
    ]

def write_nodes(node_type, nodes, skip_existing=True):
    """Generic writer for any node type."""
    folder = os.path.join(BRAIN_DIR, f"{node_type}s")
    os.makedirs(folder, exist_ok=True)
    written = 0
    for node in nodes:
        name = node.get('name', '').strip()
        truth = node.get('compiled_truth', '').strip()
        timeline = node.get('timeline_entry', '').strip()
        status = node.get('status', '')
        if not name or not truth:
            continue
        filename = safe_filename(name) + ".md"
        filepath = os.path.join(folder, filename)
        if skip_existing and os.path.exists(filepath):
            continue
        status_field = f"\nstatus: {status}" if status else ""
        content = f"---\ntype: {node_type}\ntitle: {name}{status_field}\n---\n{truth}\n---\n- {timeline}\n"
        with open(filepath, 'w', encoding='utf-8') as f:
            f.write(content)
        written += 1
    return written

def llm_extract_nodes(messages_lines, node_type, type_description, fields_desc, chunk_size=200):
    """Generic chunked LLM extraction returning a list of node dicts."""
    chunks = [messages_lines[i:i+chunk_size] for i in range(0, len(messages_lines), chunk_size)]
    all_nodes = []

    with Progress(SpinnerColumn(), TextColumn("[progress.description]{task.description}"),
                  BarColumn(), TaskProgressColumn(), console=console) as progress:
        task = progress.add_task(f"[cyan]Extracting {node_type} nodes...", total=len(chunks))
        for i, chunk in enumerate(chunks):
            if i > 0: time.sleep(2)
            text = "\n".join(chunk)
            prompt = f"""Analyze these WhatsApp messages and extract distinct **{node_type}** entities.

{type_description}

For each entity, return a JSON object with:
{fields_desc}
- "name": short, unique, human-readable name
- "compiled_truth": 1-3 sentences of synthesized context. Use [[Wikilinks]] to cross-link entities.
- "timeline_entry": the most notable specific fact, quote, or outcome with date and chat source.
- "status": (optional) current status string

Respond ONLY with a valid JSON array. Skip vague or duplicate entries. Be exhaustive but accurate.

Messages:
{text}
"""
            try:
                response = client.models.generate_content(
                    model='gemini-3.1-flash-lite-preview',
                    contents=prompt,
                    config=types.GenerateContentConfig(temperature=0.1, response_mime_type="application/json")
                )
                raw = response.text.strip()
                if raw.startswith("```"):
                    lns = raw.splitlines()
                    if lns[0].startswith("```"): lns = lns[1:]
                    if lns[-1].startswith("```"): lns = lns[:-1]
                    raw = "\n".join(lns).strip()
                data = json.loads(raw)
                if isinstance(data, list):
                    all_nodes.extend(data)
            except Exception as e:
                console.print(f"[red]Extraction error (chunk {i}): {e}[/red]")
            progress.advance(task)
    return all_nodes


# ═══════════════════════════════════════
# TASKS
# ═══════════════════════════════════════
def bootstrap_tasks():
    console.print("[bold cyan]GBrain Task Bootstrap started[/bold cyan]")
    rows = fetch_keyword_messages([
        "LOWER(m.content) LIKE '%action item%'", "LOWER(m.content) LIKE '%to do%'",
        "LOWER(m.content) LIKE '%need to%'", "LOWER(m.content) LIKE '%can you%'",
        "LOWER(m.content) LIKE '%please share%'", "LOWER(m.content) LIKE '%by eod%'",
        "LOWER(m.content) LIKE '%by tomorrow%'", "LOWER(m.content) LIKE '%follow up%'",
        "LOWER(m.content) LIKE '%asap%'", "LOWER(m.content) LIKE '%take this%'",
        "LOWER(m.content) LIKE '%own this%'", "LOWER(m.content) LIKE '%close this%'",
    ], limit=800)
    console.print(f"Found [bold]{len(rows)}[/bold] candidate task messages.")
    lines = format_rows(rows)
    nodes = llm_extract_nodes(lines, "task",
        "Extract distinct ACTION ITEMS and TO-DOs. Each task should have a clear owner, action, and deadline if mentioned.",
        '- "name": short imperative phrase (e.g. "Share Bio-Auth deck with Kunal")\n- "status": Pending/In Progress/Done'
    )
    written = write_nodes("task", nodes)
    console.print(f"[bold green]✅ Task Bootstrap Complete! {written} new task nodes written.[/bold green]")


# ═══════════════════════════════════════
# DECISIONS
# ═══════════════════════════════════════
def bootstrap_decisions():
    console.print("[bold cyan]GBrain Decision Bootstrap started[/bold cyan]")
    rows = fetch_keyword_messages([
        "LOWER(m.content) LIKE '%decided%'", "LOWER(m.content) LIKE '%going with%'",
        "LOWER(m.content) LIKE '%approved%'", "LOWER(m.content) LIKE '%locked%'",
        "LOWER(m.content) LIKE '%confirmed%'", "LOWER(m.content) LIKE '%final call%'",
        "LOWER(m.content) LIKE '%we will not%'", "LOWER(m.content) LIKE '%not moving%'",
        "LOWER(m.content) LIKE '%green light%'", "LOWER(m.content) LIKE '%sign off%'",
        "LOWER(m.content) LIKE '%pivoting%'", "LOWER(m.content) LIKE '%overruled%'",
        "LOWER(m.content) LIKE '%scratching%'", "LOWER(m.content) LIKE '%shelving%'",
    ], limit=600)
    console.print(f"Found [bold]{len(rows)}[/bold] candidate decision messages.")
    lines = format_rows(rows)
    nodes = llm_extract_nodes(lines, "decision",
        "Extract PIVOTAL DECISIONS — approvals, rejections, pivots, green lights. Each must be a clear, named decision.",
        '- "name": concise decision label (e.g. "Approved Bio-Auth GTM Plan")\n- "status": Approved/Rejected/Pending/Reversed'
    )
    written = write_nodes("decision", nodes)
    console.print(f"[bold green]✅ Decision Bootstrap Complete! {written} new decision nodes written.[/bold green]")


# ═══════════════════════════════════════
# METRICS
# ═══════════════════════════════════════
def bootstrap_metrics():
    console.print("[bold cyan]GBrain Metric Bootstrap started[/bold cyan]")
    rows = fetch_keyword_messages([
        "m.content LIKE '%MTU%'", "m.content LIKE '%DAU%'", "m.content LIKE '%GMV%'",
        "m.content LIKE '%TPV%'", "m.content LIKE '%crore%'", "m.content LIKE '%lakh%'",
        "LOWER(m.content) LIKE '%growth%'", "LOWER(m.content) LIKE '%target%'",
        "LOWER(m.content) LIKE '%baseline%'", "LOWER(m.content) LIKE '%conversion%'",
        "LOWER(m.content) LIKE '%funnel%'", "LOWER(m.content) LIKE '%retention%'",
        "LOWER(m.content) LIKE '%uplift%'", "LOWER(m.content) LIKE '%cr %'",
        "m.content LIKE '%KPI%'", "LOWER(m.content) LIKE '% bps%'",
        "LOWER(m.content) LIKE '%take rate%'", "LOWER(m.content) LIKE '%success rate%'",
    ], limit=800, max_len=400)
    console.print(f"Found [bold]{len(rows)}[/bold] candidate metric messages.")
    lines = format_rows(rows)
    nodes = llm_extract_nodes(lines, "metric",
        "Extract distinct METRICS, KPIs, and DATA POINTS. Each metric should be a named measurable with its value and context.",
        '- "name": metric name (e.g. "Bio-Auth MTU Penetration", "UPI GMV April 2026")\n- "status": On Track/Off Track/Achieved/Unknown'
    )
    written = write_nodes("metric", nodes)
    console.print(f"[bold green]✅ Metric Bootstrap Complete! {written} new metric nodes written.[/bold green]")


# ═══════════════════════════════════════
# QUESTIONS
# ═══════════════════════════════════════
def bootstrap_questions():
    console.print("[bold cyan]GBrain Question Bootstrap started[/bold cyan]")
    rows = fetch_keyword_messages([
        "m.content LIKE '%?'",
        "LOWER(m.content) LIKE 'what %'", "LOWER(m.content) LIKE 'when %'",
        "LOWER(m.content) LIKE 'how %'", "LOWER(m.content) LIKE 'why %'",
        "LOWER(m.content) LIKE 'who %'", "LOWER(m.content) LIKE 'can we%'",
        "LOWER(m.content) LIKE 'is there%'", "LOWER(m.content) LIKE 'any update%'",
        "LOWER(m.content) LIKE 'any thoughts%'", "LOWER(m.content) LIKE 'did anyone%'",
        "LOWER(m.content) LIKE 'do we have%'", "LOWER(m.content) LIKE 'still pending%'",
        "LOWER(m.content) LIKE 'blocker%'", "LOWER(m.content) LIKE 'stuck on%'",
    ], limit=600, max_len=300)
    console.print(f"Found [bold]{len(rows)}[/bold] candidate question messages.")
    lines = format_rows(rows)
    nodes = llm_extract_nodes(lines, "question",
        "Extract distinct OPEN QUESTIONS and BLOCKERS — unresolved queries that need follow-up. Skip trivial questions.",
        '- "name": a short question or blocker title (e.g. "Why is Bio-Auth SA error rate high?")\n- "status": Open/Resolved/Stale'
    )
    written = write_nodes("question", nodes)
    console.print(f"[bold green]✅ Question Bootstrap Complete! {written} new question nodes written.[/bold green]")


# ═══════════════════════════════════════
# CONCEPTS
# ═══════════════════════════════════════
def bootstrap_concepts():
    console.print("[bold cyan]GBrain Concept Bootstrap started[/bold cyan]")
    rows = fetch_keyword_messages([
        "LOWER(m.content) LIKE '%strategy%'", "LOWER(m.content) LIKE '%philosophy%'",
        "LOWER(m.content) LIKE '%framework%'", "LOWER(m.content) LIKE '%principle%'",
        "LOWER(m.content) LIKE '%hypothesis%'", "LOWER(m.content) LIKE '%approach%'",
        "LOWER(m.content) LIKE '%vision%'", "LOWER(m.content) LIKE '%north star%'",
        "LOWER(m.content) LIKE '%model%'", "LOWER(m.content) LIKE '%pattern%'",
        "LOWER(m.content) LIKE '%insight%'", "LOWER(m.content) LIKE '%thesis%'",
        "LOWER(m.content) LIKE '%mental model%'", "LOWER(m.content) LIKE '%paradigm%'",
    ], limit=600, max_len=500)
    console.print(f"Found [bold]{len(rows)}[/bold] candidate concept messages.")
    lines = format_rows(rows)
    nodes = llm_extract_nodes(lines, "concept",
        "Extract high-level STRATEGIC CONCEPTS, THEMES, and MENTAL MODELS — recurring ideas, frameworks, hypotheses that shape thinking.",
        '- "name": concept name (e.g. "Bio-Auth as CRED Moat", "Merchant Flywheel")'
    )
    written = write_nodes("concept", nodes)
    console.print(f"[bold green]✅ Concept Bootstrap Complete! {written} new concept nodes written.[/bold green]")


# ═══════════════════════════════════════
# ORGS
# ═══════════════════════════════════════
def bootstrap_orgs():
    console.print("[bold cyan]GBrain Org Bootstrap started[/bold cyan]")
    # Combine group chat names (team proxies) + messages mentioning orgs
    conn = sqlite3.connect(MESSAGES_DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute(f"ATTACH DATABASE '{WHATSAPP_DB_PATH}' AS whatsapp_db")
    cur = conn.cursor()
    # All unique group chat names = potential orgs/teams
    cur.execute("""
        SELECT DISTINCT ch.name as chat_name
        FROM chats ch
        WHERE ch.jid LIKE '%@g.us' AND ch.name IS NOT NULL AND ch.name != ''
        ORDER BY ch.name
    """)
    chat_names = [r['chat_name'] for r in cur.fetchall()]
    conn.close()

    rows = fetch_keyword_messages([
        "LOWER(m.content) LIKE '%team%'", "LOWER(m.content) LIKE '%npci%'",
        "LOWER(m.content) LIKE '%rbi%'", "LOWER(m.content) LIKE '%nbbl%'",
        "LOWER(m.content) LIKE '%mastercard%'", "LOWER(m.content) LIKE '%visa%'",
        "LOWER(m.content) LIKE '%hdfc%'", "LOWER(m.content) LIKE '%icici%'",
        "LOWER(m.content) LIKE '%axis%'", "LOWER(m.content) LIKE '%sbi%'",
        "LOWER(m.content) LIKE '%paytm%'", "LOWER(m.content) LIKE '%phonepe%'",
        "LOWER(m.content) LIKE '%gpay%'", "LOWER(m.content) LIKE '%flipkart%'",
        "LOWER(m.content) LIKE '%amazon%'", "LOWER(m.content) LIKE '%meesho%'",
        "LOWER(m.content) LIKE '%juspay%'", "LOWER(m.content) LIKE '% win %'",
    ], limit=400, max_len=400)
    console.print(f"Found [bold]{len(rows)}[/bold] candidate org messages + {len(chat_names)} group chat names.")

    # Build context: group names + message samples
    group_block = "Active Group Chats (potential internal teams/orgs):\n" + "\n".join(f"- {n}" for n in chat_names)
    lines = format_rows(rows)
    combined = [group_block] + lines

    nodes = llm_extract_nodes(combined, "org",
        "Extract distinct ORGANISATIONS and TEAMS — internal teams, external companies, banks, regulators, partners.",
        '- "name": org/team name (e.g. "NPCI", "GTM Team", "PhonePe")\n- "status": Active/Inactive/Partner/Competitor/Regulator'
    )
    written = write_nodes("org", nodes)
    console.print(f"[bold green]✅ Org Bootstrap Complete! {written} new org nodes written.[/bold green]")


# ═══════════════════════════════════════
# RESOURCES
# ═══════════════════════════════════════
def bootstrap_resources():
    console.print("[bold cyan]GBrain Resource Bootstrap started[/bold cyan]")
    rows = fetch_keyword_messages([
        "m.content LIKE '%docs.google%'", "m.content LIKE '%sheets.google%'",
        "m.content LIKE '%drive.google%'", "m.content LIKE '%figma.com%'",
        "m.content LIKE '%notion.so%'", "m.content LIKE '%miro.com%'",
        "m.content LIKE '%confluence%'", "m.content LIKE '%jira%'",
        "LOWER(m.content) LIKE '%deck%'", "LOWER(m.content) LIKE '%presentation%'",
        "LOWER(m.content) LIKE '%spreadsheet%'", "LOWER(m.content) LIKE '%.pdf%'",
        "LOWER(m.content) LIKE '%.pptx%'", "LOWER(m.content) LIKE '%.xlsx%'",
        "LOWER(m.content) LIKE '%dashboard%'", "LOWER(m.content) LIKE '%report%'",
        "LOWER(m.content) LIKE '%shared%doc%'", "LOWER(m.content) LIKE '%shared%sheet%'",
    ], limit=400, max_len=400)
    console.print(f"Found [bold]{len(rows)}[/bold] candidate resource messages.")
    lines = format_rows(rows)
    nodes = llm_extract_nodes(lines, "resource",
        "Extract distinct RESOURCES — documents, decks, sheets, dashboards, links shared in chats (NOT WhatsApp media CDN links).",
        '- "name": descriptive resource name (e.g. "Bio-Auth GTM Deck", "UPI Growth Dashboard")\n- "status": Active/Archived/Draft'
    )
    written = write_nodes("resource", nodes)
    console.print(f"[bold green]✅ Resource Bootstrap Complete! {written} new resource nodes written.[/bold green]")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description='GBrain Strategic WhatsApp Extractor v2',
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Dedicated bootstrap passes (run after --bootstrap to fill gaps):
  --persons    Profile nodes from DB sender stats
  --projects   Project nodes from group chat metadata
  --events     Event nodes from meeting/milestone messages
  --tasks      Task nodes from action-item messages
  --decisions  Decision nodes from approval/pivot messages
  --metrics    Metric nodes from KPI/number messages
  --questions  Question nodes from open/blocker messages
  --concepts   Concept nodes from strategy/framework messages
  --orgs       Org/team nodes from group names + company mentions
  --resources  Resource nodes from doc/link messages
  --all        Run ALL dedicated passes sequentially
        """
    )
    parser.add_argument('--bootstrap', action='store_true', help='One-time 14-day history ingestion')
    parser.add_argument('--sync', action='store_true', help='Delta ingestion based on state watermark')
    parser.add_argument('--persons', action='store_true')
    parser.add_argument('--projects', action='store_true')
    parser.add_argument('--events', action='store_true')
    parser.add_argument('--tasks', action='store_true')
    parser.add_argument('--decisions', action='store_true')
    parser.add_argument('--metrics', action='store_true')
    parser.add_argument('--questions', action='store_true')
    parser.add_argument('--concepts', action='store_true')
    parser.add_argument('--orgs', action='store_true')
    parser.add_argument('--resources', action='store_true')
    parser.add_argument('--all', dest='run_all', action='store_true', help='Run ALL dedicated passes sequentially')
    parser.add_argument('--min-messages', type=int, default=30, help='Min messages for --persons/--projects (default: 30)')
    args = parser.parse_args()

    if args.bootstrap:
        run_ingestion(bootstrap=True)
    elif args.sync:
        run_ingestion(bootstrap=False)
    elif args.run_all:
        console.print("[bold yellow]═══ Running ALL dedicated bootstrap passes ═══[/bold yellow]")
        bootstrap_persons(min_messages=args.min_messages)
        bootstrap_projects(min_messages=args.min_messages)
        bootstrap_events()
        bootstrap_tasks()
        bootstrap_decisions()
        bootstrap_metrics()
        bootstrap_questions()
        bootstrap_concepts()
        bootstrap_orgs()
        bootstrap_resources()
        console.print("[bold green]═══ ✅ ALL passes complete! ═══[/bold green]")
    else:
        if args.persons:    bootstrap_persons(min_messages=args.min_messages)
        if args.projects:   bootstrap_projects(min_messages=args.min_messages)
        if args.events:     bootstrap_events()
        if args.tasks:      bootstrap_tasks()
        if args.decisions:  bootstrap_decisions()
        if args.metrics:    bootstrap_metrics()
        if args.questions:  bootstrap_questions()
        if args.concepts:   bootstrap_concepts()
        if args.orgs:       bootstrap_orgs()
        if args.resources:  bootstrap_resources()
        if not any([args.persons, args.projects, args.events, args.tasks, args.decisions,
                    args.metrics, args.questions, args.concepts, args.orgs, args.resources]):
            parser.print_help()
