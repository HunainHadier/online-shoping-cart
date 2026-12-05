"""
api/index.py - Vercel serverless entry point (Python WSGI).

Vercel routes every request here (see vercel.json); Flask + Flask-SQLAlchemy
handle the rest. NOTHING else changes: still Python/Flask, SQLite + SQLAlchemy,
Jinja2, Bootstrap. No external database is required.

IMPORTANT (honest note): Vercel serverless has an ephemeral, read-only
filesystem, so a *persistent* SQLite file cannot survive across invocations.
On Vercel this app will RUN, seed a temporary SQLite DB in /tmp, and serve
bundled static images, but data written at runtime (new products, orders,
admin changes, uploaded images) will NOT persist. For a production shopping
cart with SQLite + persistent writes, use Replit / a VPS / Render / Railway /
Fly.io with a persistent disk (see README). To make persistence work on
Vercel you would have to add an external database, which changes the stack.
"""

import os
import sys

# Make the project root importable regardless of where Vercel runs us from.
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app import app  # noqa: E402,F401  (WSGI callable)

# `app` is the Flask application. Vercel's @vercel/python serves it via WSGI.
