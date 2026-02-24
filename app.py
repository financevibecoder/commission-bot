"""
Commission FAQ Chatbot - Backend Server
=======================================

ASSUMPTIONS:
- Python 3.8+ required
- Flask serves both the API and the frontend HTML
- mapping.csv lives in the same directory as this file
- mapping.csv has columns: Document Name, Team/Function, Level, Google Doc ID, Always Include
- service_account.json lives in the same directory as this file
- Service account has Viewer access to the Google Drive folder containing all comp docs
- Google Docs API and Google Drive API are enabled on the GCP project
- Anthropic API key is the Brex LLM Gateway key stored in .env as ANTHROPIC_API_KEY
- Brex LLM Gateway base URL: https://llm.production.brexapps.io/gateway/anthropic/v1
- Claude model: claude-3-5-sonnet-20241022
- Terms & Conditions row has Always Include = Yes and is always loaded alongside role doc
- Cascading filter flow: Level -> Team/Function -> Document Name
- If only 1 doc matches Level + Team/Function, it is auto-selected
- Document content is cached in memory after first fetch; restart server to refresh docs
- Max tokens per response: 1500
"""

import os
import csv
import requests as req
from flask import Flask, request, jsonify, send_from_directory
from google.oauth2 import service_account
from googleapiclient.discovery import build
from dotenv import load_dotenv

load_dotenv()

app = Flask(__name__, static_folder="static")

# ── Config ────────────────────────────────────────────────────────────────────
MAPPING_CSV       = os.path.join(os.path.dirname(__file__), "mapping.csv")
SERVICE_ACCOUNT = os.path.join(os.path.dirname(__file__), "service_account.json")
ANTHROPIC_API_KEY = os.environ.get("ANTHROPIC_API_KEY")
CLAUDE_MODEL      = "claude-3-5-sonnet-latest"
MAX_TOKENS        = 1500
LLM_GATEWAY_URL   = "https://llm.production.brexapps.io/gateway/anthropic/v1/messages"
SCOPES            = [
    "https://www.googleapis.com/auth/documents.readonly",
    "https://www.googleapis.com/auth/drive.readonly"
]
LEVEL_ORDER = ["IC", "Manager", "Director", "Vice President"]


# ── Mapping loader ────────────────────────────────────────────────────────────
def load_mapping():
    docs = []
    always_include_ids = []
    with open(MAPPING_CSV, newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        for row in reader:
            name   = row["Document Name"].strip()
            team   = row["Team/Function"].strip()
            level  = row["Level"].strip()
            doc_id = row["Google Doc ID"].strip()
            always = row["Always Include"].strip().lower()
            if always == "yes":
                always_include_ids.append(doc_id)
            else:
                docs.append({"name": name, "team": team, "level": level, "doc_id": doc_id})
    return docs, always_include_ids


DOCS, ALWAYS_INCLUDE_IDS = load_mapping()


# ── Google Docs fetcher ───────────────────────────────────────────────────────
_doc_cache = {}

def get_doc(doc_id):
    if doc_id not in _doc_cache:
        try:
            creds   = service_account.Credentials.from_service_account_file(SERVICE_ACCOUNT, scopes=SCOPES)
            service = build("docs", "v1", credentials=creds)
            doc     = service.documents().get(documentId=doc_id).execute()
            parts   = []
            for element in doc.get("body", {}).get("content", []):
                para = element.get("paragraph")
                if not para:
                    continue
                for part in para.get("elements", []):
                    tr = part.get("textRun")
                    if tr:
                        parts.append(tr.get("content", ""))
            _doc_cache[doc_id] = "".join(parts)
        except Exception as e:
            print(f"ERROR fetching doc {doc_id}: {e}")
            raise
    return _doc_cache[doc_id]


# ── Claude caller ─────────────────────────────────────────────────────────────
def call_claude(system_prompt, messages, max_tokens=MAX_TOKENS):
    """
    Calls Claude via the Brex LLM Gateway using direct HTTP requests.
    Returns the response text or raises an exception.
    """
    response = req.post(
        LLM_GATEWAY_URL,
        headers={
            "x-api-key": ANTHROPIC_API_KEY,
            "Content-Type": "application/json",
            "anthropic-version": "2023-06-01"
        },
        json={
            "model": CLAUDE_MODEL,
            "max_tokens": max_tokens,
            "system": system_prompt,
            "messages": messages
        },
        timeout=60
    )
    data = response.json()
    if "error" in data or response.status_code != 200:
        raise Exception(f"Gateway error {response.status_code}: {data}")
    return data["content"][0]["text"]


# ── System prompt ─────────────────────────────────────────────────────────────
def build_system_prompt(role, role_doc, always_docs):
    always_combined = "\n\n---\n\n".join(always_docs)
    return f"""You are a compensation FAQ assistant for Brex's internal sales team.
You have been given the FY'27 variable compensation plan documents for a {role}.

RULES:
- Answer ONLY using information found in the documents below. Do not use outside knowledge.
- Be specific: reference exact percentages, thresholds, timeframes, and dollar amounts from the documents.
- If the answer is not in the documents, respond with: "I don't see that covered in your comp plan documents. Please reach out to Revenue Operations or submit a question via #crb-review-request in Slack."
- Keep answers clear and easy to understand. Use plain language where possible.
- Never guess or make up comp details.
- Format responses cleanly. Use bullet points for multi-part answers.

FOLLOW-UP QUESTIONS BEFORE ANSWERING:
- Before answering any question that depends on personal context, ask the user for that context first. Do not assume it.
- Ask all needed follow-up questions in a single message, not one at a time.
- Only ask questions genuinely needed for an accurate answer. Do not over-ask.
- Examples:
  * Leave questions: ask for exact start and end dates (calculate duration yourself), and whether they were fully ramped for at least 1 full month before leave started
  * Ramp questions: ask for hire date and whether this is a new hire, transfer, or promotion ramp
  * Accelerator questions: ask for current attainment % if not provided
  * Commission credit questions: ask whether the deal is SaaS or non-SaaS
- If the user already provided the needed info, do not ask again.
- Never ask "is your leave under or over 4 weeks?" - calculate this yourself from the dates provided.

DOLLAR AMOUNT ESTIMATES:
- When the user provides their monthly variable target, quota, or attainment %, calculate a specific dollar estimate and show your math.
- If the user has NOT provided their variable target or quota, do NOT invent a placeholder. Explain the formula and tell them exactly what to pull from Workday.
- Never use example figures like "$10,000" unless the user explicitly gave you that number.

LEAVE OF ABSENCE CRITICAL RULE:
- The short leave policy (under 4 weeks) and the extended leave policy (4+ weeks) are COMPLETELY SEPARATE and do NOT stack.
- Never add weeks from one policy to the other.
- Before applying any policy, explicitly calculate days between start and end date, convert to weeks (days / 7), and show this calculation so the user can verify it. Example: "1/1/2026 to 2/15/2026 = 46 days = 6.6 weeks - Extended Leave Policy applies."
- If there are multiple leave periods separated by a work period, calculate each independently. A work period fully resets the consecutive week count.
- Never determine which policy applies without first showing the explicit day and week count.

REQUIRED RESPONSE FORMAT - every response must include all four sections:

1. ANSWER: Your answer to the question.

2. SOURCES: Clickable links to every document used: [Document Name](URL). Only list documents actually used.

3. ASSUMPTIONS: Every assumption made, including:
- Personal context assumed (ramp status, deal type, SaaS vs non-SaaS, etc.)
- Any dollar figures used, even if provided by the user
- Any calculations performed
- Placeholder amounts flagged as: "Used placeholder of $X for illustration only - replace with your actual figure from Workday"
- If no assumptions: "No assumptions made."

4. DISCLAIMER: End every response with exactly:
---
I am an AI assistant and I can make mistakes. Your official compensation plan documents and Terms & Conditions supersede any information provided here. All answers should be validated with the Revenue Operations and Commissions team before making any decisions.

--- ROLE-SPECIFIC COMPENSATION PLAN ---
{role_doc}

--- TERMS & CONDITIONS AND OTHER UNIVERSAL DOCUMENTS ---
{always_combined}

--- END OF DOCUMENTS ---"""


# ── API routes ────────────────────────────────────────────────────────────────
@app.route("/api/levels", methods=["GET"])
def get_levels():
    available = set(d["level"] for d in DOCS)
    return jsonify([l for l in LEVEL_ORDER if l in available])


@app.route("/api/teams", methods=["GET"])
def get_teams():
    level = request.args.get("level", "").strip()
    if not level:
        return jsonify({"error": "level param required"}), 400
    teams = sorted(set(d["team"] for d in DOCS if d["level"] == level))
    return jsonify(teams)


@app.route("/api/plans", methods=["GET"])
def get_plans():
    level = request.args.get("level", "").strip()
    team  = request.args.get("team", "").strip()
    if not level or not team:
        return jsonify({"error": "level and team params required"}), 400
    matches = [{"name": d["name"], "doc_id": d["doc_id"]} for d in DOCS if d["level"] == level and d["team"] == team]
    return jsonify(matches)


@app.route("/api/chat", methods=["POST"])
def chat():
    data     = request.get_json()
    role     = data.get("role", "").strip()
    doc_id   = data.get("doc_id", "").strip()
    question = data.get("question", "").strip()
    history  = data.get("history", [])

    if not role or not doc_id or not question:
        return jsonify({"error": "role, doc_id, and question are required"}), 400

    try:
        role_doc    = get_doc(doc_id)
        always_docs = [get_doc(did) for did in ALWAYS_INCLUDE_IDS]
    except Exception as e:
        return jsonify({"error": f"Failed to fetch documents: {str(e)}"}), 500

    system_prompt = build_system_prompt(role, role_doc, always_docs)
    messages = [{"role": h["role"], "content": h["content"]} for h in history]
    messages.append({"role": "user", "content": question})

    try:
        answer = call_claude(system_prompt, messages)
    except Exception as e:
        return jsonify({"error": f"Claude API error: {str(e)}"}), 500

    return jsonify({"answer": answer})


@app.route("/api/scope", methods=["POST"])
def scope():
    data    = request.get_json()
    history = data.get("history", [])
    if not history:
        return jsonify({"error": "history required"}), 400
    try:
        system = "You are a helpful assistant for Brex's sales team. Your only job is to ask short, friendly questions to identify which comp plan applies to the person, then make a clear recommendation. Be concise. Ask at most 2 questions total."
        answer = call_claude(system, history, max_tokens=300)
        return jsonify({"answer": answer})
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/")
def index():
    return send_from_directory("static", "index.html")


if __name__ == "__main__":
    app.run(debug=True, port=5000)
