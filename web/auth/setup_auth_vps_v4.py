#!/usr/bin/env python3
# VPS setup script v4 — run via: python3 setup_auth_vps_v4.py
# Pipeline IA via plan d'abonnement : Claude (Anthropic) + ChatGPT (OpenAI)
# Les clés sont saisies via la page Paramètres et stockées en base SQLite.
import os, sqlite3, subprocess

A = '/opt/mos-pipeline/auth'
D = '/opt/mos-pipeline/data'
os.makedirs(A, exist_ok=True)
os.makedirs(D, exist_ok=True)

open(A + '/auth_service.py', 'w').write(r'''#!/usr/bin/env python3
"""MOS Auth + Dossier + Pipeline Service - SQLite backend, port 5679
Plan d'abonnement : Claude + ChatGPT via clés saisies dans Paramètres.
Les clés sont stockées dans la table ai_credentials — jamais dans override.conf."""
import sqlite3, hashlib, json, os, time, re, uuid, base64, threading, secrets
import urllib.request, urllib.error
from http.server import HTTPServer, BaseHTTPRequestHandler

DB = "/opt/mos-pipeline/data/users.db"
SECRET = os.environ.get("MOS_JWT_SECRET", "mos_jwt_secret_test_2024")

def hash_pw(pw):
    return hashlib.sha256((pw + "mos_salt_2024").encode()).hexdigest()

def make_token(email):
    payload = json.dumps({"email": email, "exp": int(time.time()) + 86400})
    sig = hashlib.sha256((payload + SECRET).encode()).hexdigest()[:16]
    return base64.b64encode((payload + "." + sig).encode()).decode()

def verify_token(token):
    try:
        decoded = base64.b64decode(token.encode()).decode()
        idx = decoded.rfind('.')
        payload_str, sig = decoded[:idx], decoded[idx+1:]
        payload = json.loads(payload_str)
        if payload.get('exp', 0) < int(time.time()):
            return None
        expected_sig = hashlib.sha256((payload_str + SECRET).encode()).hexdigest()[:16]
        if sig != expected_sig:
            return None
        return payload.get('email')
    except Exception:
        return None

def get_ai_cred(provider):
    """Lit la clé API et le modèle depuis ai_credentials. Retourne (api_key, model) ou (None, None)."""
    try:
        con = sqlite3.connect(DB)
        row = con.execute(
            "SELECT api_key, model FROM ai_credentials WHERE provider=?", (provider,)
        ).fetchone()
        con.close()
        return (row[0], row[1]) if row else (None, None)
    except Exception:
        return (None, None)

def init_db():
    os.makedirs(os.path.dirname(DB), exist_ok=True)
    con = sqlite3.connect(DB)
    con.execute("""CREATE TABLE IF NOT EXISTS users (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        email TEXT UNIQUE NOT NULL,
        password_hash TEXT NOT NULL,
        created_at INTEGER DEFAULT (strftime('%s','now'))
    )""")
    con.execute("""CREATE TABLE IF NOT EXISTS clients (
        id TEXT PRIMARY KEY,
        email TEXT NOT NULL,
        nom TEXT NOT NULL,
        secteur TEXT,
        contact_email TEXT,
        contact_tel TEXT,
        site_url TEXT,
        reseaux TEXT,
        objectif TEXT,
        clientele TEXT,
        positionnement TEXT,
        concurrents TEXT,
        marque_nom TEXT,
        marque_ton TEXT,
        marque_valeurs TEXT,
        marque_charte TEXT,
        produits TEXT,
        created_at INTEGER DEFAULT (strftime('%s','now')),
        updated_at INTEGER DEFAULT (strftime('%s','now'))
    )""")
    con.execute("""CREATE TABLE IF NOT EXISTS projects (
        id TEXT PRIMARY KEY,
        client_id TEXT NOT NULL,
        email TEXT NOT NULL,
        nom TEXT NOT NULL,
        type TEXT,
        mandat TEXT NOT NULL,
        validation_mode TEXT NOT NULL DEFAULT 'semi_automatique',
        statut TEXT DEFAULT 'actif',
        created_at INTEGER DEFAULT (strftime('%s','now')),
        updated_at INTEGER DEFAULT (strftime('%s','now'))
    )""")
    con.execute("""CREATE TABLE IF NOT EXISTS research_entries (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        client_id TEXT NOT NULL,
        project_id TEXT,
        email TEXT,
        agent TEXT,
        source TEXT,
        contenu TEXT,
        tags TEXT,
        created_at INTEGER DEFAULT (strftime('%s','now'))
    )""")
    con.execute("""CREATE TABLE IF NOT EXISTS workflow_runs (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        project_id TEXT,
        client_id TEXT,
        client_type TEXT,
        project_type TEXT,
        agents_sequence TEXT,
        validation_mode TEXT,
        steps TEXT,
        outcome TEXT,
        quality_score INTEGER,
        duration_minutes INTEGER,
        notes TEXT,
        pipeline_status TEXT DEFAULT 'pending',
        result TEXT,
        created_at INTEGER DEFAULT (strftime('%s','now'))
    )""")
    # Add columns if upgrading from v2
    for col, defn in [("pipeline_status", "TEXT DEFAULT 'pending'"), ("result", "TEXT")]:
        try:
            con.execute(f"ALTER TABLE workflow_runs ADD COLUMN {col} {defn}")
        except Exception:
            pass
    con.execute("""CREATE TABLE IF NOT EXISTS workflow_lessons (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        lesson_type TEXT,
        context TEXT,
        lesson TEXT,
        source_run_ids TEXT,
        validated INTEGER DEFAULT 0,
        applied_count INTEGER DEFAULT 0,
        created_at INTEGER DEFAULT (strftime('%s','now')),
        validated_at INTEGER
    )""")
    # Jetons d'abonnement MOS — accordés par l'admin aux clients
    con.execute("""CREATE TABLE IF NOT EXISTS mos_tokens (
        id TEXT PRIMARY KEY,
        client_email TEXT NOT NULL,
        label TEXT,
        plan TEXT DEFAULT 'standard',
        quota_runs INTEGER DEFAULT 10,
        used_runs INTEGER DEFAULT 0,
        actif INTEGER DEFAULT 1,
        created_at INTEGER DEFAULT (strftime('%s','now')),
        expires_at INTEGER
    )""")
    # Credentials IA — saisies via la page Paramètres, jamais via override.conf
    con.execute("""CREATE TABLE IF NOT EXISTS ai_credentials (
        id INTEGER PRIMARY KEY,
        provider TEXT UNIQUE NOT NULL,
        api_key TEXT NOT NULL,
        model TEXT NOT NULL,
        updated_at INTEGER DEFAULT (strftime('%s','now'))
    )""")
    con.commit()
    con.close()

def row_to_dict(cursor, row):
    return {cursor.description[i][0]: row[i] for i in range(len(row))}

# ─── Pipeline async ───────────────────────────────────────────────────────────

def update_run(run_id, status, result_text):
    con = sqlite3.connect(DB)
    con.execute("UPDATE workflow_runs SET pipeline_status=?, result=? WHERE id=?",
                (status, result_text, run_id))
    con.commit()
    con.close()

def build_prompt(p):
    return f"""Tu es l'Orchestrateur MOS v4.1 — Pipeline Vidéo IA.

## BRIEF CLIENT
- Client : {p.get('client_nom', 'N/A')}
- Site : {p.get('site_url', 'N/A')}
- Secteur : {p.get('secteur', 'N/A')}
- Objectif : {p.get('objectif', 'N/A')}
- Clientèle cible : {p.get('clientele', 'N/A')}
- Ton de marque : {p.get('marque_ton', 'N/A')}
- Concurrents : {p.get('concurrents', 'N/A')}

## MANDAT
- Titre : {p.get('nom', 'N/A')}
- Type : {p.get('type', 'vidéo')}
- Description : {p.get('mandat', 'N/A')}

---

Produis un rapport MOS complet, opérationnel, en 4 sections :

## 1. RECHERCHE MARCHÉ (Chercheur)
- Analyse du marché (taille, dynamiques, opportunités clés)
- 3 concurrents principaux et leur stratégie contenu
- Tendances vidéo dans ce secteur en 2025
- Insights spécifiques au marché local (Maroc si applicable)

## 2. STRATÉGIE DE CONTENU (Stratège)
- Positionnement recommandé et différenciateur unique
- 5 idées de vidéos concrètes (titre + angle + format + durée idéale)
- Plateformes prioritaires et justification
- Fréquence de publication recommandée

## 3. SCRIPT VIDÉO COMPLET (Scénariste)
Rédige le script complet pour la vidéo la plus stratégique :
- **Hook** (0–3s) : phrase verbale + action visuelle
- **Développement** (3–50s) : 3 séquences avec transitions
- **CTA** (50–60s) : appel à l'action clair et mesurable
- **Notes de réalisation** : B-roll, textes écran, ambiance musicale

## 4. OPTIMISATION SEO/GEO (Marketer)
- 10 mots-clés prioritaires avec intention de recherche
- Hashtags par plateforme (Instagram, LinkedIn, YouTube, TikTok)
- Description YouTube/Instagram optimisée — prête à copier-coller
- 2 recommandations Google Business Profile

---
Réponds en français. Sois concret, actionnable, adapté au contexte réel du client.
Pas de généralités — chaque recommandation doit être spécifique à ce client."""

def _call_claude(prompt):
    """Appel API Anthropic — clé lue depuis la table ai_credentials."""
    api_key, model = get_ai_cred('claude')
    if not api_key:
        raise ValueError("Clé Claude non configurée. Allez dans Paramètres > Connexions IA.")
    if not model:
        model = "claude-sonnet-4-5"
    payload = json.dumps({
        "model": model,
        "max_tokens": 8192,
        "messages": [{"role": "user", "content": prompt}]
    }).encode()
    req = urllib.request.Request(
        "https://api.anthropic.com/v1/messages",
        data=payload,
        headers={
            "x-api-key": api_key,
            "anthropic-version": "2023-06-01",
            "content-type": "application/json"
        },
        method="POST"
    )
    with urllib.request.urlopen(req, timeout=240) as resp:
        data = json.loads(resp.read())
        return data['content'][0]['text'], 'claude'

def _call_chatgpt(prompt):
    """Appel API OpenAI — clé lue depuis la table ai_credentials."""
    api_key, model = get_ai_cred('chatgpt')
    if not api_key:
        raise ValueError("Clé ChatGPT non configurée. Allez dans Paramètres > Connexions IA.")
    if not model:
        model = "gpt-4o"
    payload = json.dumps({
        "model": model,
        "max_tokens": 8192,
        "messages": [{"role": "user", "content": prompt}]
    }).encode()
    req = urllib.request.Request(
        "https://api.openai.com/v1/chat/completions",
        data=payload,
        headers={
            "Authorization": f"Bearer {api_key}",
            "content-type": "application/json"
        },
        method="POST"
    )
    with urllib.request.urlopen(req, timeout=240) as resp:
        data = json.loads(resp.read())
        return data['choices'][0]['message']['content'], 'chatgpt'

def run_pipeline(run_id, project_id):
    try:
        claude_key, _  = get_ai_cred('claude')
        chatgpt_key, _ = get_ai_cred('chatgpt')

        if not claude_key and not chatgpt_key:
            update_run(run_id, 'error',
                '⚠️ Aucun modèle IA configuré.\n\n'
                'Allez dans Paramètres > Connexions IA et cliquez sur "Connecter"\n'
                'pour ajouter votre clé Claude (console.anthropic.com) ou\n'
                'ChatGPT (platform.openai.com/api-keys).')
            return

        con = sqlite3.connect(DB)
        cur = con.cursor()
        cur.execute("""
            SELECT p.*, c.nom as client_nom, c.secteur, c.site_url,
                   c.objectif, c.clientele, c.marque_ton, c.concurrents
            FROM projects p
            JOIN clients c ON p.client_id = c.id
            WHERE p.id = ?
        """, (project_id,))
        row = cur.fetchone()
        con.close()

        if not row:
            update_run(run_id, 'error', 'Projet introuvable en base.')
            return

        p = row_to_dict(cur, row)
        prompt = build_prompt(p)
        t0 = time.time()

        content = None
        provider = None
        last_error = None

        if claude_key:
            try:
                content, provider = _call_claude(prompt)
            except Exception as e:
                last_error = f'Claude: {type(e).__name__}: {e}'

        if content is None and chatgpt_key:
            try:
                content, provider = _call_chatgpt(prompt)
            except Exception as e:
                last_error = (last_error or '') + f'\nChatGPT: {type(e).__name__}: {e}'

        if content is None:
            update_run(run_id, 'error', f'Pipeline IA échoué.\n{last_error}')
            return

        duration = int((time.time() - t0) / 60)
        result_text = f'[{provider.upper()}]\n\n{content}'

        con = sqlite3.connect(DB)
        con.execute(
            "UPDATE workflow_runs SET pipeline_status='completed', result=?, duration_minutes=?, outcome='completed' WHERE id=?",
            (result_text, duration, run_id)
        )
        con.execute(
            "UPDATE projects SET statut='termine', updated_at=? WHERE id=?",
            (int(time.time()), project_id)
        )
        con.commit()
        con.close()

    except Exception as e:
        update_run(run_id, 'error', f'Erreur pipeline: {type(e).__name__}: {e}')

# ─── HTTP Handler ─────────────────────────────────────────────────────────────

class ReusableHTTPServer(HTTPServer):
    allow_reuse_address = True

class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass

    def send_json(self, code, data):
        body = json.dumps(data).encode()
        self.send_response(code)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', len(body))
        self.send_header('Access-Control-Allow-Origin', '*')
        self.end_headers()
        self.wfile.write(body)

    def read_body(self):
        length = int(self.headers.get('Content-Length', 0))
        return json.loads(self.rfile.read(length)) if length else {}

    def auth_header(self):
        auth = self.headers.get('Authorization', '')
        if auth.startswith('Bearer '):
            return verify_token(auth[7:])
        return None

    def do_OPTIONS(self):
        self.send_response(204)
        self.send_header('Access-Control-Allow-Origin', '*')
        self.send_header('Access-Control-Allow-Methods', 'GET, POST, PUT, DELETE, OPTIONS')
        self.send_header('Access-Control-Allow-Headers', 'Content-Type, Authorization')
        self.end_headers()

    def do_POST(self):
        path = self.path.rstrip('/')

        if path in ('/login', '/api/mos/login'):
            data = self.read_body()
            email = (data.get('email') or data.get('username') or '').strip().lower()
            pw = data.get('password', '')
            con = sqlite3.connect(DB)
            row = con.execute("SELECT email FROM users WHERE email=? AND password_hash=?",
                              (email, hash_pw(pw))).fetchone()
            con.close()
            if row:
                self.send_json(200, {"token": make_token(email), "redirect": "/dashboard"})
            else:
                self.send_json(401, {"error": "Identifiants invalides"})
            return

        if path == '/api/mos/clients':
            email = self.auth_header()
            if not email:
                self.send_json(401, {"error": "Non autorisé"}); return
            data = self.read_body()
            if not data.get('nom'):
                self.send_json(400, {"error": "nom requis"}); return
            cid = str(uuid.uuid4())
            con = sqlite3.connect(DB)
            con.execute(
                "INSERT INTO clients (id, email, nom, secteur, contact_email, contact_tel, site_url, reseaux, objectif, clientele, positionnement, concurrents, marque_nom, marque_ton, marque_valeurs, marque_charte, produits) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (cid, email, data.get('nom'), data.get('secteur'), data.get('contact_email'),
                 data.get('contact_tel'), data.get('site_url'),
                 json.dumps(data.get('reseaux', {})), data.get('objectif'),
                 data.get('clientele'), data.get('positionnement'), data.get('concurrents'),
                 data.get('marque_nom'), data.get('marque_ton'), data.get('marque_valeurs'),
                 data.get('marque_charte'), json.dumps(data.get('produits', [])))
            )
            con.commit()
            cur = con.cursor(); cur.execute("SELECT * FROM clients WHERE id=?", (cid,))
            result = row_to_dict(cur, cur.fetchone())
            con.close()
            self.send_json(201, result); return

        m = re.match(r'^/api/mos/clients/([^/]+)/projects$', path)
        if m:
            email = self.auth_header()
            if not email:
                self.send_json(401, {"error": "Non autorisé"}); return
            client_id = m.group(1)
            data = self.read_body()
            if not data.get('mandat'):
                self.send_json(400, {"error": "mandat requis"}); return
            pid = str(uuid.uuid4())
            con = sqlite3.connect(DB)
            con.execute(
                "INSERT INTO projects (id, client_id, email, nom, type, mandat, validation_mode) VALUES (?,?,?,?,?,?,?)",
                (pid, client_id, email, data.get('nom', 'Projet sans titre'), data.get('type', ''),
                 data.get('mandat'), data.get('validation_mode', 'semi_automatique'))
            )
            con.commit()
            cur = con.cursor(); cur.execute("SELECT * FROM projects WHERE id=?", (pid,))
            result = row_to_dict(cur, cur.fetchone())
            con.close()
            self.send_json(201, result); return

        m = re.match(r'^/api/mos/clients/([^/]+)/research$', path)
        if m:
            email = self.auth_header()
            if not email:
                self.send_json(401, {"error": "Non autorisé"}); return
            client_id = m.group(1)
            data = self.read_body()
            con = sqlite3.connect(DB)
            con.execute(
                "INSERT INTO research_entries (client_id, project_id, email, agent, source, contenu, tags) VALUES (?,?,?,?,?,?,?)",
                (client_id, data.get('project_id'), email, data.get('agent', ''),
                 data.get('source', ''), data.get('contenu', ''),
                 json.dumps(data.get('tags', [])))
            )
            con.commit()
            con.close()
            self.send_json(201, {"ok": True}); return

        # --- WORKFLOW RUN : fire pipeline in background ---
        if path == '/api/mos/workflow-runs':
            email = self.auth_header()
            if not email:
                self.send_json(401, {"error": "Non autorisé"}); return
            data = self.read_body()
            project_id = data.get('project_id')
            con = sqlite3.connect(DB)
            con.execute(
                "INSERT INTO workflow_runs (project_id, client_id, client_type, project_type, agents_sequence, validation_mode, steps, outcome, quality_score, duration_minutes, notes, pipeline_status) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (project_id, data.get('client_id'), data.get('client_type'),
                 data.get('project_type'), json.dumps(data.get('agents_sequence', [])),
                 data.get('validation_mode'), json.dumps(data.get('steps', [])),
                 'running', data.get('quality_score'), data.get('duration_minutes'),
                 data.get('notes', ''), 'running')
            )
            con.commit()
            run_id = con.execute("SELECT last_insert_rowid()").fetchone()[0]
            con.close()
            if project_id:
                t = threading.Thread(target=run_pipeline, args=(run_id, project_id), daemon=True)
                t.start()
            self.send_json(201, {"ok": True, "run_id": run_id}); return

        if path == '/api/mos/lessons':
            email = self.auth_header()
            if not email:
                self.send_json(401, {"error": "Non autorisé"}); return
            data = self.read_body()
            con = sqlite3.connect(DB)
            con.execute(
                "INSERT INTO workflow_lessons (lesson_type, context, lesson, source_run_ids) VALUES (?,?,?,?)",
                (data.get('lesson_type', 'general'), data.get('context', ''),
                 data.get('lesson', ''), json.dumps(data.get('source_run_ids', [])))
            )
            con.commit()
            con.close()
            self.send_json(201, {"ok": True}); return

        # --- ADMIN: créer un jeton MOS pour un client ---
        if path == '/api/mos/admin/tokens':
            email = self.auth_header()
            if not email:
                self.send_json(401, {"error": "Non autorisé"}); return
            data = self.read_body()
            if not data.get('client_email'):
                self.send_json(400, {"error": "client_email requis"}); return
            tid = secrets.token_hex(16)
            expires_days = data.get('expires_days')
            expires_at = int(time.time()) + expires_days * 86400 if expires_days else None
            con = sqlite3.connect(DB)
            con.execute(
                "INSERT INTO mos_tokens (id, client_email, label, plan, quota_runs, expires_at) VALUES (?,?,?,?,?,?)",
                (tid, data['client_email'], data.get('label', ''),
                 data.get('plan', 'standard'), data.get('quota_runs', 10), expires_at)
            )
            con.commit()
            cur = con.cursor(); cur.execute("SELECT * FROM mos_tokens WHERE id=?", (tid,))
            result = row_to_dict(cur, cur.fetchone())
            con.close()
            self.send_json(201, result); return

        # --- ADMIN: enregistrer / mettre à jour une clé IA ---
        if path == '/api/mos/admin/ai-credentials':
            email = self.auth_header()
            if not email:
                self.send_json(401, {"error": "Non autorisé"}); return
            data = self.read_body()
            provider = (data.get('provider') or '').strip()
            api_key  = (data.get('api_key')  or '').strip()
            model    = (data.get('model')    or '').strip()
            if provider not in ('claude', 'chatgpt'):
                self.send_json(400, {"error": "provider invalide — valeurs : claude | chatgpt"}); return
            if not api_key:
                self.send_json(400, {"error": "api_key requis"}); return
            if not model:
                model = 'claude-sonnet-4-5' if provider == 'claude' else 'gpt-4o'
            con = sqlite3.connect(DB)
            con.execute(
                "INSERT OR REPLACE INTO ai_credentials (provider, api_key, model, updated_at) VALUES (?,?,?,?)",
                (provider, api_key, model, int(time.time()))
            )
            con.commit()
            con.close()
            self.send_json(200, {"ok": True, "provider": provider, "model": model}); return

        self.send_json(404, {"error": "Route non trouvée"})

    def do_DELETE(self):
        path = self.path.rstrip('/')

        m = re.match(r'^/api/mos/admin/tokens/([a-f0-9]+)$', path)
        if m:
            email = self.auth_header()
            if not email:
                self.send_json(401, {"error": "Non autorisé"}); return
            tid = m.group(1)
            con = sqlite3.connect(DB)
            con.execute("UPDATE mos_tokens SET actif=0 WHERE id=?", (tid,))
            con.commit()
            con.close()
            self.send_json(200, {"ok": True, "revoked": tid}); return

        # --- ADMIN: supprimer une clé IA (déconnecter) ---
        m = re.match(r'^/api/mos/admin/ai-credentials/(claude|chatgpt)$', path)
        if m:
            email = self.auth_header()
            if not email:
                self.send_json(401, {"error": "Non autorisé"}); return
            provider = m.group(1)
            con = sqlite3.connect(DB)
            con.execute("DELETE FROM ai_credentials WHERE provider=?", (provider,))
            con.commit()
            con.close()
            self.send_json(200, {"ok": True, "disconnected": provider}); return

        self.send_json(404, {"error": "Route non trouvée"})

    def do_GET(self):
        path = self.path.rstrip('/')

        if path == '/api/mos/clients':
            email = self.auth_header()
            if not email:
                self.send_json(401, {"error": "Non autorisé"}); return
            con = sqlite3.connect(DB)
            cur = con.cursor()
            cur.execute("SELECT * FROM clients WHERE email=? ORDER BY created_at DESC", (email,))
            rows = [row_to_dict(cur, r) for r in cur.fetchall()]
            con.close()
            self.send_json(200, {"clients": rows}); return

        m = re.match(r'^/api/mos/clients/([^/]+)$', path)
        if m:
            email = self.auth_header()
            if not email:
                self.send_json(401, {"error": "Non autorisé"}); return
            client_id = m.group(1)
            con = sqlite3.connect(DB)
            cur = con.cursor()
            cur.execute("SELECT * FROM clients WHERE id=? AND email=?", (client_id, email))
            row = cur.fetchone()
            con.close()
            if row:
                self.send_json(200, row_to_dict(cur, row))
            else:
                self.send_json(404, {"error": "Client non trouvé"}); return

        m = re.match(r'^/api/mos/clients/([^/]+)/projects$', path)
        if m:
            email = self.auth_header()
            if not email:
                self.send_json(401, {"error": "Non autorisé"}); return
            client_id = m.group(1)
            con = sqlite3.connect(DB)
            cur = con.cursor()
            cur.execute("SELECT * FROM projects WHERE client_id=? AND email=? ORDER BY created_at DESC",
                        (client_id, email))
            rows = [row_to_dict(cur, r) for r in cur.fetchall()]
            con.close()
            self.send_json(200, rows); return

        m = re.match(r'^/api/mos/clients/([^/]+)/research$', path)
        if m:
            email = self.auth_header()
            if not email:
                self.send_json(401, {"error": "Non autorisé"}); return
            client_id = m.group(1)
            con = sqlite3.connect(DB)
            cur = con.cursor()
            cur.execute("SELECT * FROM research_entries WHERE client_id=? ORDER BY created_at DESC",
                        (client_id,))
            rows = [row_to_dict(cur, r) for r in cur.fetchall()]
            con.close()
            self.send_json(200, rows); return

        # --- GET SINGLE WORKFLOW RUN (poll for results) ---
        m = re.match(r'^/api/mos/workflow-runs/(\d+)$', path)
        if m:
            email = self.auth_header()
            if not email:
                self.send_json(401, {"error": "Non autorisé"}); return
            run_id = m.group(1)
            con = sqlite3.connect(DB)
            cur = con.cursor()
            cur.execute("SELECT id, project_id, pipeline_status, result, outcome, duration_minutes, created_at FROM workflow_runs WHERE id=?", (run_id,))
            row = cur.fetchone()
            con.close()
            if row:
                self.send_json(200, row_to_dict(cur, row))
            else:
                self.send_json(404, {"error": "Run non trouvé"}); return

        # --- LIST WORKFLOW RUNS ---
        if path.startswith('/api/mos/workflow-runs'):
            email = self.auth_header()
            if not email:
                self.send_json(401, {"error": "Non autorisé"}); return
            from urllib.parse import urlparse, parse_qs
            qs = parse_qs(urlparse(self.path).query)
            project_id = (qs.get('project_id', [''])[0] or '').strip()
            client_type = (qs.get('client_type', [''])[0] or '').strip()
            project_type = (qs.get('project_type', [''])[0] or '').strip()
            con = sqlite3.connect(DB)
            cur = con.cursor()
            if project_id:
                cur.execute("SELECT * FROM workflow_runs WHERE project_id=? ORDER BY created_at DESC LIMIT 10", (project_id,))
            elif client_type and project_type:
                cur.execute("SELECT * FROM workflow_runs WHERE client_type=? AND project_type=? ORDER BY quality_score DESC, created_at DESC LIMIT 5", (client_type, project_type))
            elif client_type:
                cur.execute("SELECT * FROM workflow_runs WHERE client_type=? ORDER BY quality_score DESC, created_at DESC LIMIT 5", (client_type,))
            else:
                cur.execute("SELECT * FROM workflow_runs ORDER BY quality_score DESC, created_at DESC LIMIT 10")
            rows = [row_to_dict(cur, r) for r in cur.fetchall()]
            con.close()
            self.send_json(200, {"runs": rows}); return

        if path == '/api/mos/lessons':
            email = self.auth_header()
            if not email:
                self.send_json(401, {"error": "Non autorisé"}); return
            from urllib.parse import urlparse, parse_qs
            qs = parse_qs(urlparse(self.path).query)
            validated_only = qs.get('validated', ['0'])[0] == '1'
            con = sqlite3.connect(DB)
            cur = con.cursor()
            if validated_only:
                cur.execute("SELECT * FROM workflow_lessons WHERE validated=1 ORDER BY applied_count DESC, created_at DESC")
            else:
                cur.execute("SELECT * FROM workflow_lessons ORDER BY created_at DESC")
            rows = [row_to_dict(cur, r) for r in cur.fetchall()]
            con.close()
            self.send_json(200, {"lessons": rows}); return

        if path == '/api/mos/projects':
            email = self.auth_header()
            if not email:
                self.send_json(401, {"error": "Non autorisé"}); return
            con = sqlite3.connect(DB)
            cur = con.cursor()
            cur.execute("""
                SELECT p.*, c.nom as client_nom
                FROM projects p
                JOIN clients c ON p.client_id = c.id
                WHERE p.email=?
                ORDER BY p.created_at DESC
            """, (email,))
            rows = [row_to_dict(cur, r) for r in cur.fetchall()]
            con.close()
            self.send_json(200, rows); return

        # --- ADMIN: statut IA — lit depuis ai_credentials, ne retourne PAS les clés ---
        if path == '/api/mos/admin/ai-status':
            email = self.auth_header()
            if not email:
                self.send_json(401, {"error": "Non autorisé"}); return
            claude_key,  claude_model  = get_ai_cred('claude')
            chatgpt_key, chatgpt_model = get_ai_cred('chatgpt')
            self.send_json(200, {
                "claude":        bool(claude_key),
                "chatgpt":       bool(chatgpt_key),
                "claude_model":  claude_model,
                "chatgpt_model": chatgpt_model
            }); return

        # --- ADMIN: lister les jetons MOS ---
        if path == '/api/mos/admin/tokens':
            email = self.auth_header()
            if not email:
                self.send_json(401, {"error": "Non autorisé"}); return
            con = sqlite3.connect(DB)
            cur = con.cursor()
            cur.execute("SELECT * FROM mos_tokens ORDER BY created_at DESC")
            rows = [row_to_dict(cur, r) for r in cur.fetchall()]
            con.close()
            self.send_json(200, {"tokens": rows}); return

        self.send_json(404, {"error": "Route non trouvée"})

    def do_PUT(self):
        path = self.path.rstrip('/')

        m = re.match(r'^/api/mos/clients/([^/]+)$', path)
        if m:
            email = self.auth_header()
            if not email:
                self.send_json(401, {"error": "Non autorisé"}); return
            client_id = m.group(1)
            data = self.read_body()
            allowed = ['nom','secteur','contact_email','contact_tel','site_url','reseaux',
                       'objectif','clientele','positionnement','concurrents',
                       'marque_nom','marque_ton','marque_valeurs','marque_charte','produits']
            updates = {k: (json.dumps(v) if isinstance(v, (dict, list)) else v)
                       for k, v in data.items() if k in allowed}
            if not updates:
                self.send_json(400, {"error": "Aucun champ valide"}); return
            sets = ', '.join(f"{k}=?" for k in updates)
            vals = list(updates.values()) + [int(time.time()), client_id, email]
            con = sqlite3.connect(DB)
            con.execute(f"UPDATE clients SET {sets}, updated_at=? WHERE id=? AND email=?", vals)
            con.commit()
            cur = con.cursor()
            cur.execute("SELECT * FROM clients WHERE id=?", (client_id,))
            row = cur.fetchone()
            con.close()
            self.send_json(200, row_to_dict(cur, row) if row else {"ok": True}); return

        m = re.match(r'^/api/mos/projects/([^/]+)$', path)
        if m:
            email = self.auth_header()
            if not email:
                self.send_json(401, {"error": "Non autorisé"}); return
            project_id = m.group(1)
            data = self.read_body()
            allowed = ['nom', 'type', 'mandat', 'validation_mode', 'statut']
            updates = {k: v for k, v in data.items() if k in allowed}
            if not updates:
                self.send_json(400, {"error": "Aucun champ valide"}); return
            sets = ', '.join(f"{k}=?" for k in updates)
            vals = list(updates.values()) + [int(time.time()), project_id, email]
            con = sqlite3.connect(DB)
            con.execute(f"UPDATE projects SET {sets}, updated_at=? WHERE id=? AND email=?", vals)
            con.commit()
            cur = con.cursor()
            cur.execute("SELECT * FROM projects WHERE id=?", (project_id,))
            row = cur.fetchone()
            con.close()
            self.send_json(200, row_to_dict(cur, row) if row else {"ok": True}); return

        m = re.match(r'^/api/mos/lessons/(\d+)$', path)
        if m:
            email = self.auth_header()
            if not email:
                self.send_json(401, {"error": "Non autorisé"}); return
            lesson_id = m.group(1)
            data = self.read_body()
            con = sqlite3.connect(DB)
            if data.get('validated'):
                con.execute("UPDATE workflow_lessons SET validated=1, validated_at=? WHERE id=?",
                            (int(time.time()), lesson_id))
            if 'lesson' in data:
                con.execute("UPDATE workflow_lessons SET lesson=? WHERE id=?",
                            (data['lesson'], lesson_id))
            con.execute("UPDATE workflow_lessons SET applied_count=applied_count+1 WHERE id=?", (lesson_id,))
            con.commit()
            cur = con.cursor()
            cur.execute("SELECT * FROM workflow_lessons WHERE id=?", (lesson_id,))
            row = cur.fetchone()
            con.close()
            self.send_json(200, row_to_dict(cur, row) if row else {"ok": True}); return

        self.send_json(404, {"error": "Route non trouvée"})

init_db()
claude_key, claude_model   = get_ai_cred('claude')
chatgpt_key, chatgpt_model = get_ai_cred('chatgpt')
print("MOS Auth+Pipeline Service v4 starting on port 5679...")
print(f"Claude  : {'✓ ' + claude_model  if claude_key  else '— non configuré (Paramètres > Connexions IA)'}")
print(f"ChatGPT : {'✓ ' + chatgpt_model if chatgpt_key else '— non configuré (Paramètres > Connexions IA)'}")
ReusableHTTPServer(('127.0.0.1', 5679), Handler).serve_forever()
''')

print("auth_service.py v4 écrit.")

# Recharger et redémarrer le service
result = subprocess.run(
    ['nsenter', '-t', '1', '-m', '-u', '-i', '-n', '-p', '--',
     'bash', '-c', 'systemctl daemon-reload && systemctl restart mos-auth && systemctl is-active mos-auth'],
    capture_output=True, text=True
)
print("Service restart:", result.stdout.strip() or result.stderr.strip())
