import os
import datetime
from pathlib import Path
from google import genai
from google.genai import types
from dotenv import load_dotenv

# Load API Key
SCRIPT_DIR = Path(__file__).parent
load_dotenv(SCRIPT_DIR / '.env')

OWNER_NAME = os.environ.get("BRAIN_OWNER_NAME", "User")

client = genai.Client(
    api_key=os.environ.get("GEMINI_API_KEY"),
    http_options={"timeout": 600000}
)

def get_brain_updates(brain_dir: Path, hours=24):
    cutoff = datetime.datetime.now() - datetime.timedelta(hours=hours)
    updates = []
    
    for file in brain_dir.glob("**/*.md"):
        mtime = datetime.datetime.fromtimestamp(file.stat().st_mtime)
        if mtime > cutoff:
            rel_path = file.relative_to(brain_dir)
            content = file.read_text(encoding='utf-8', errors='ignore')
            updates.append(f"FILE: {rel_path}\nCONTENT:\n{content}\n")
            
    return updates

def generate_strategic_report():
    brain_dir = SCRIPT_DIR / "brain"
    updates = get_brain_updates(brain_dir)
    
    if not updates:
        print("No significant changes in the last 24 hours.")
        return

    update_text = "\n".join(updates)
    
    prompt = f"""
You are Hermes, the User's Strategic Second Brain. 
The following data represents the 'delta' changes in the knowledge graph from the last 24 hours of WhatsApp conversations.

Generate a High-Signal Strategic Intelligence Report for the User.
- Focus on: New Decisions, Metric Shifts, Critical Blockers, and Task Updates.
- Use a crisp, executive style.
- Organize by topic/project rather than file type.
- Highlight anything that needs immediate attention.
- Use [[Wikilinks]] to reference other concepts.

LATEST BRAIN DELTA DATA:
{update_text}
"""

    try:
        response = client.models.generate_content(
            model='gemini-3.1-flash-lite-preview',
            contents=prompt,
            config=types.GenerateContentConfig(
                temperature=0.1,
            )
        )
        
        report = response.text.strip()
        print("🤖 [HERMES STRATEGIC INTELLIGENCE REPORT]")
        print("="*40)
        print(report)
        print("="*40)
        
        # Also save to a file for reference
        (SCRIPT_DIR / "latest_digest.txt").write_text(report)
        
    except Exception as e:
        print(f"Failed to generate strategic report: {e}")

if __name__ == "__main__":
    generate_strategic_report()
