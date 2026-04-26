# Universal Project Sanitization & GitHub Publishing Guide

> Use this guide to replicate the "public / private" split across **any** project. The goal is to publish only clean source code to GitHub while keeping all secrets, credentials, and environment-specific files in a local `keys/` folder.

---

## The Pattern (What You Are Building)

For every project, you will end up with this structure:

```
my_project/
├── public/                 # Everything here gets pushed to GitHub
│   ├── src/                # Your actual source code
│   ├── .env.example        # Template with placeholder values
│   ├── .gitignore          # Blocks secrets & build artifacts
│   ├── README.md           # Public documentation
│   └── index.html          # Optional: GitHub Pages landing page
└── keys/                   # NEVER pushed to Git
    ├── private.md          # Real API keys & passwords
    └── SETUP_GUIDE.md      # Instructions for the other device
```

---

## Step-by-Step Replication

### Step 1: Analyze the Original Project

Before touching anything, understand what you have:

```bash
# List all files (including hidden)
ls -la

# Find secret files
find . -name ".env*" -o -name "*.key" -o -name "*.pem" -o -name "secrets*" -o -name "credentials*"

# Find build artifacts & dependency folders
find . -type d -name "node_modules" -o -name "venv" -o -name ".venv" -o -name "__pycache__" -o -name "dist" -o -name "build"

# Find generated outputs
find . -name "*_Analysis.md" -o -name "*.log" -o -name ".usage_stats.json"
```

**Make a list of:**
1. All source code folders/files that MUST be public.
2. All files containing real secrets that MUST stay private.
3. All generated/build artifacts that should NEVER be committed.

---

### Step 2: Create the Folders

```bash
mkdir public keys
```

---

### Step 3: Copy Clean Source Code to `public/`

Copy only the code, documentation, and config templates. Exclude secrets and artifacts.

**Generic copy command:**
```bash
# Example for a Python project
rsync -av --exclude='__pycache__' --exclude='.DS_Store' --exclude='venv' --exclude='.env' \
  src/ public/src/

# Example for a Node.js project
rsync -av --exclude='node_modules' --exclude='.env' --exclude='dist' \
  src/ public/src/
```

**If you have many scattered files at the root, copy them individually:**
```bash
cp main.py config.py requirements.txt public/
cp -r my_package/ public/
```

**Clean up accidental copies:**
```bash
find public -type d -name '__pycache__' -exec rm -rf {} + 2>/dev/null
find public -type d -name 'node_modules' -exec rm -rf {} + 2>/dev/null
find public -type d -name 'venv' -exec rm -rf {} + 2>/dev/null
find public -type f -name '.DS_Store' -delete 2>/dev/null
find public -type f -name '*.pyc' -delete 2>/dev/null
```

---

### Step 4: Create `.env.example`

In the `public/` folder, create a template with the same keys as your real `.env`, but using placeholder values.

**Example:**
```dotenv
# Copy this file to .env and fill in your real keys
API_KEY=your_api_key_here
DATABASE_URL=your_database_url_here
SECRET_KEY=your_secret_key_here
```

**Rule:** Every key that exists in your real `.env` must have a matching placeholder line in `.env.example`.

---

### Step 5: Create `.gitignore`

In the `public/` folder, create a `.gitignore` that blocks everything private or generated.

**Generic template:**
```gitignore
# Secrets
.env
.env.local
keys/
*.key
*.pem
secrets.json
credentials.json

# Build artifacts
__pycache__/
*.py[cod]
*.so
build/
dist/
*.egg-info/
node_modules/
.venv/
venv/
env/

# Generated outputs
*.log
*.tmp
.output/
coverage/

# OS & IDE
.DS_Store
Thumbs.db
.vscode/
.idea/
*.swp
```

**Customize it:** Add any project-specific generated files (e.g., `*_Analysis.md`, `.usage_stats.json`, `playwright_tmp/`).

---

### Step 6: Extract Real Secrets into `keys/private.md`

1. Open your real `.env` file (or wherever secrets live).
2. Create `keys/private.md` and paste the real values inside a code block.
3. Add a warning header at the top.

**Template for `keys/private.md`:**
```markdown
# Private Credentials — DO NOT COMMIT TO GIT

> This file contains sensitive API keys and passwords.
> Keep it in the `keys/` folder only. Never upload to GitHub.

## How to Deploy on Another Device

1. Clone the repo:
   ```bash
   git clone <your-repo-url>.git
   cd <project-folder>
   ```

2. Copy `.env.example` to `.env` and fill in the real values from this file.

## Active Credentials

```dotenv
API_KEY=sk-xxxxxxxxxxxxxxxxxxxxxxxx
DATABASE_URL=postgres://user:pass@host/db
SECRET_KEY=super_secret_value
```
```

**Security rule:** Never write anything else in this file that isn't a secret or a deployment instruction.

---

### Step 7: Write `keys/SETUP_GUIDE.md`

Create a step-by-step guide for the other device (or an LLM assistant) to set up the project.

**Template:**
```markdown
# Setup Guide for Other Device

## Prerequisites
- Python/Node.js version X installed
- Git installed

## Step 1: Clone
```bash
git clone <repo-url>.git
cd <project-folder>
```

## Step 2: Create .env
```bash
cp .env.example .env
# Edit .env and paste real values from private.md
```

## Step 3: Install Dependencies
```bash
pip install -r requirements.txt   # Python
# OR
npm install                        # Node.js
```

## Step 4: Run
```bash
python main.py
# OR
npm start
```

## Troubleshooting
- Module not found? Ensure you are in the project root.
- Key error? Re-check .env against private.md.
```

---

### Step 8: Write `public/README.md`

Write a public README that explains what the project does without revealing internal architecture that could expose attack surfaces. Include:
- Project name and one-line description
- Tech stack badges
- High-level architecture (optional)
- Quick start (clone, install, run)
- Security note: "Never commit .env"

---

### Step 9: (Optional) Create `public/index.html`

If you want a GitHub Pages landing page, create a simple `index.html` in `public/`. It should:
- Describe the project in plain English
- Link to the GitHub repo
- List key features
- Include the quick-start command

---

### Step 10: Initialize Git, Commit, and Push

```bash
cd public
git init
git add .
git commit -m "Initial commit"
git branch -m main

# Create repo on GitHub and push
git remote add origin https://github.com/<your-username>/<repo-name>.git
git push -u origin main
```

Or using GitHub CLI:
```bash
cd public
gh repo create <your-username>/<repo-name> --public --source=. --remote=origin --push
```

---

## Sanity Checklist (Before Pushing)

Run this in the `public/` folder:

```bash
# 1. Ensure no .env exists
grep -r "sk-" . 2>/dev/null        # Should return nothing (catches API keys)
grep -r "password=" . 2>/dev/null  # Should return nothing

# 2. Ensure .env.example exists
ls .env.example

# 3. Ensure keys/ is NOT present
ls keys/ 2>/dev/null || echo "GOOD: keys/ does not exist in public/"

# 4. Ensure build artifacts are gone
find . -name "node_modules" -o -name "venv" -o -name "__pycache__" | wc -l
# Should return 0

# 5. Check repo size
du -sh .
# Should be small (a few MBs max for source code)
```

If any check fails, fix it **before** pushing.

---

## Quick Reference: Commands by Project Type

### Python Projects
```bash
rsync -av --exclude='__pycache__' --exclude='.DS_Store' --exclude='venv' --exclude='.env' \
  --exclude='*.pyc' --exclude='dist' --exclude='build' \
  <src>/ public/<src>/
```

### Node.js / JavaScript Projects
```bash
rsync -av --exclude='node_modules' --exclude='.env' --exclude='.env.local' \
  --exclude='dist' --exclude='coverage' --exclude='.next' \
  <src>/ public/<src>/
```

### Java Projects
```bash
rsync -av --exclude='target/' --exclude='.idea/' --exclude='*.iml' \
  --exclude='.env' src/ public/src/
```

### Go Projects
```bash
rsync -av --exclude='vendor/' --exclude='bin/' --exclude='.env' \
  . public/
```

### Rust Projects
```bash
rsync -av --exclude='target/' --exclude='.env' \
  src/ public/src/
cp Cargo.toml Cargo.lock public/
```

---

## Advanced: Handling Multiple Environments

If you have multiple environments (dev, staging, prod), create multiple example files:

```
public/
├── .env.example
├── .env.staging.example
└── .env.production.example
```

In `keys/private.md`, organize secrets by environment:
```markdown
## Development
```dotenv
API_KEY=dev_key_xxx
```

## Production
```dotenv
API_KEY=prod_key_xxx
```
```

---

## Final Reminders

1. **The `keys/` folder never touches Git.** Ever.
2. **`.env.example` must be exhaustive.** Every secret key needs a placeholder.
3. **Run the sanity checklist every time.** One leaked key ruins the whole exercise.
4. **Keep `private.md` encrypted at rest if possible.** Use FileVault (macOS), BitLocker (Windows), or a password manager's secure notes.
5. **Transfer `private.md` securely.** Encrypted messenger, AirDrop, or USB only. Never email it.

---

## One-Page Cheat Sheet

| Task | Command / Action |
|------|------------------|
| Create folders | `mkdir public keys` |
| Copy source | `rsync -av --exclude='...' src/ public/src/` |
| Clean artifacts | `find public -name '__pycache__' -exec rm -rf {} +` |
| Create template | `cp .env public/.env.example` + replace values with placeholders |
| Block secrets | Add `.env`, `keys/`, `*.key` to `public/.gitignore` |
| Save real keys | Paste into `keys/private.md` |
| Write setup guide | Create `keys/SETUP_GUIDE.md` |
| Push to GitHub | `cd public && git init && git add . && git commit -m "init" && gh repo create ... --push` |
| Sanity check | `grep -r "sk-" public/` should return nothing |

---

*Use this guide as a checklist. Tick each box before moving to the next project.*
