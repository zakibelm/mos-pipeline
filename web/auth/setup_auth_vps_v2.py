#!/usr/bin/env python3
# VPS setup script v2 — run via: python3 setup_auth_vps_v2.py
# Extends MOS auth service with clients, projects, research_entries tables + CRUD API
import os, sqlite3, subprocess

A = '/opt/mos-pipeline/auth'
D = '/opt/mos-pipeline/data'
os.makedirs(A, exist_ok=True)
os.makedirs(D, exist_ok=True)

open(A + '/auth_service.py', 'w').write(r'''#!/usr/bin/env python3
"""MOS Auth + Dossier Service - SQLite backend, port 5679"""
import sqlite3, hashlib, json, os, time, re, uuid, base64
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
        created_at INTEGER DEFAULT (strftime('%s','now'))
    )""")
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
    con.commit()
    con.close()

def row_to_dict(cursor, row):
    return {cursor.description[i][0]: row[i] for i in range(len(row))}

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
        # --- LOGIN ---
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

        # --- CREATE CLIENT ---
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
            row = con.execute("SELECT * FROM clients WHERE id=?", (cid,)).fetchone()
            cur = con.cursor(); cur.execute("SELECT * FROM clients WHERE id=?", (cid,))
            result = row_to_dict(cur, cur.fetchone())
            con.close()
            self.send_json(201, result); return

        # --- CREATE PROJECT ---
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

        # --- ADD RESEARCH ENTRY ---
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

        # --- LOG WORKFLOW RUN ---
        if path == '/api/mos/workflow-runs':
            email = self.auth_header()
            if not email:
                self.send_json(401, {"error": "Non autorisé"}); return
            data = self.read_body()
            con = sqlite3.connect(DB)
            con.execute(
                "INSERT INTO workflow_runs (project_id, client_id, client_type, project_type, agents_sequence, validation_mode, steps, outcome, quality_score, duration_minutes, notes) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (data.get('project_id'), data.get('client_id'), data.get('client_type'),
                 data.get('project_type'), json.dumps(data.get('agents_sequence', [])),
                 data.get('validation_mode'), json.dumps(data.get('steps', [])),
                 data.get('outcome', 'completed'), data.get('quality_score'),
                 data.get('duration_minutes'), data.get('notes', ''))
            )
            con.commit()
            con.close()
            self.send_json(201, {"ok": True}); return

        # --- CREATE LESSON ---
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

        self.send_json(404, {"error": "Route non trouvée"})

    def do_GET(self):
        path = self.path.rstrip('/')

        # --- LIST CLIENTS ---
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

        # --- GET CLIENT ---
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

        # --- LIST PROJECTS ---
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

        # --- LIST RESEARCH ---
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

        # --- SIMILAR WORKFLOW RUNS (for orchestrator context) ---
        if path.startswith('/api/mos/workflow-runs'):
            email = self.auth_header()
            if not email:
                self.send_json(401, {"error": "Non autorisé"}); return
            from urllib.parse import urlparse, parse_qs
            qs = parse_qs(urlparse(self.path).query)
            client_type = (qs.get('client_type', [''])[0] or '').strip()
            project_type = (qs.get('project_type', [''])[0] or '').strip()
            con = sqlite3.connect(DB)
            cur = con.cursor()
            if client_type and project_type:
                cur.execute("SELECT * FROM workflow_runs WHERE client_type=? AND project_type=? ORDER BY quality_score DESC, created_at DESC LIMIT 5",
                            (client_type, project_type))
            elif client_type:
                cur.execute("SELECT * FROM workflow_runs WHERE client_type=? ORDER BY quality_score DESC, created_at DESC LIMIT 5", (client_type,))
            else:
                cur.execute("SELECT * FROM workflow_runs ORDER BY quality_score DESC, created_at DESC LIMIT 10")
            rows = [row_to_dict(cur, r) for r in cur.fetchall()]
            con.close()
            self.send_json(200, {"runs": rows}); return

        # --- LESSONS ---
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

        # --- ALL PROJECTS (across all clients) ---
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

        self.send_json(404, {"error": "Route non trouvée"})

    def do_PUT(self):
        path = self.path.rstrip('/')

        # --- UPDATE CLIENT ---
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

        # --- UPDATE PROJECT STATUS ---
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

        # --- VALIDATE LESSON ---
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
print("MOS Auth+Dossier Service starting on port 5679...")
ReusableHTTPServer(('127.0.0.1', 5679), Handler).serve_forever()
''')

print("auth_service.py écrit.")

# Recharger et redémarrer le service
result = subprocess.run(
    ['nsenter', '-t', '1', '-m', '-u', '-i', '-n', '-p', '--',
     'bash', '-c', 'systemctl daemon-reload && systemctl restart mos-auth && systemctl is-active mos-auth'],
    capture_output=True, text=True
)
print("Service restart:", result.stdout.strip() or result.stderr.strip())
