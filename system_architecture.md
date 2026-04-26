# System Architecture Plan

This document outlines the architecture for the WhatsApp Brain and Hermes Agent system across two EC2 instances.

## 1. Source EC2 Instance
- **Status:** Operational and working perfectly. No modifications required.
- **Role:** Acts as the primary source of truth. It runs the WhatsApp bridge and maintains the active, up-to-date WhatsApp databases.

## 2. Target EC2 Instance
- **Status:** To be configured.
- **Role:** Hosts the Brain Generation Logic and the Hermes Agent.

### Core Workflow on Target Instance:
1. **Daily Sync:** Once a day, it triggers a sync with the Source EC2 instance to fetch the latest WhatsApp database updates.
2. **Brain Generation:** 
   - Runs the brain logic (from the `brain` folder) using the freshly synced DBs.
   - Extracts and updates the latest contacts across all entities and all "second brain" item files.
3. **Hermes Agent Execution:** 
   - Runs the Hermes agent on top of the newly generated brain data.
   - Hermes analyzes the data to figure out what's happening and determines the latest developments from the last 24 hours.
4. **User Communication:** 
   - Hermes proactively communicates with the user regarding all significant pending tasks and recent developments.
5. **Future Work:**
   - Multiple applications will be built on top of the Hermes Agent once this base foundation is properly established.
