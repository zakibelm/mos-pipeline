"""MOS Research — petite API HTTP autour d'Agent Reach (github.com/Panniantong/Agent-Reach).

Appelée par le workflow n8n « Recherche de contenu - MOS ». Elle lance la
commande `agent-reach <canal> search <requête>` et renvoie le JSON produit.
Seuls les canaux et actions listés ci-dessous sont permis.
"""
import json
import os
import subprocess

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

ALLOWED = {
    "web": {"search", "read"},
    "youtube": {"search", "read", "subtitle"},
    "github": {"search", "read"},
    "reddit": {"search", "read", "subreddit"},
}
TIMEOUT = int(os.getenv("RESEARCH_TIMEOUT", "90"))

app = FastAPI(title="MOS Research")


class ResearchRequest(BaseModel):
    channel: str = Field(..., description="web | youtube | github | reddit")
    action: str = "search"
    query: str = Field(..., min_length=2, max_length=300)
    limit: int = Field(5, ge=1, le=20)


@app.get("/health")
def health():
    out = subprocess.run(["agent-reach", "version"], capture_output=True, text=True, timeout=20)
    return {"ok": out.returncode == 0, "agent_reach": out.stdout.strip()[:200]}


@app.post("/research")
def research(req: ResearchRequest):
    if req.channel not in ALLOWED or req.action not in ALLOWED[req.channel]:
        raise HTTPException(400, f"canal ou action non permis: {req.channel} {req.action}")
    cmd = ["agent-reach", req.channel, req.action, req.query]
    if req.action in {"search", "subreddit"}:
        cmd += ["--limit", str(req.limit)]
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=TIMEOUT)
    except subprocess.TimeoutExpired:
        raise HTTPException(504, "agent-reach: délai dépassé")
    try:
        data = json.loads(out.stdout)
    except json.JSONDecodeError:
        raise HTTPException(502, "agent-reach: réponse illisible: " + (out.stderr or out.stdout)[:300])
    return {"channel": req.channel, "action": req.action, "query": req.query, "result": data}
