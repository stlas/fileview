#!/usr/bin/env python3
"""
FileView - A lightweight file viewer for your LAN
Renders Markdown, syntax-highlights code, and browses directories.
"""

from flask import Flask, jsonify, request, send_from_directory, send_file, make_response
from flask_cors import CORS
import markdown
import hashlib
import json
import os
import re
from datetime import datetime
import shutil
import sys

app = Flask(__name__)

# ── Configuration ────────────────────────────────────────────────────────────

CONFIG = {}

def load_config():
    """Load configuration from config.json"""
    global CONFIG
    config_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'config.json')
    if not os.path.exists(config_path):
        print(f"ERROR: {config_path} not found. Copy config.example.json to config.json and edit it.")
        sys.exit(1)
    with open(config_path, 'r') as f:
        CONFIG = json.load(f)

# ── Path Security ────────────────────────────────────────────────────────────

def is_path_allowed(filepath):
    """Check if the path is within allowed directories"""
    abs_path = os.path.realpath(filepath)
    return any(
        abs_path == base.rstrip('/') or abs_path.startswith(base.rstrip('/') + '/')
        for base in CONFIG.get('allowed_paths', [])
    )

# ── Path Conversion ─────────────────────────────────────────────────────────

def convert_path(path):
    """Apply configured path conversion (e.g. Windows drive letter mapping)"""
    conversion = CONFIG.get('features', {}).get('path_conversion')
    if conversion and isinstance(conversion, dict):
        prefix = conversion.get('from', '')
        target = conversion.get('to', '')
        if prefix and path.upper().startswith(prefix.upper()):
            path = target + path[len(prefix):]
    path = path.replace('\\', '/')
    return os.path.normpath(path)

# ── Internal Link Conversion ────────────────────────────────────────────────

def convert_internal_links(html, base_path):
    """Convert internal MD links to viewer links"""
    def replace_link(match):
        href = match.group(1)
        text = match.group(2)
        if not href.endswith('.md'):
            return match.group(0)
        if not href.startswith('/'):
            href = os.path.join(os.path.dirname(base_path), href)
            href = os.path.normpath(href)
        return f'<a href="?file={href}">{text}</a>'

    pattern = r'<a href="([^"]+\.md)"[^>]*>([^<]+)</a>'
    html = re.sub(pattern, replace_link, html)
    return html

def convert_relative_images(html, base_path):
    """Convert relative image src paths to /api/image?file=... URLs"""
    base_dir = os.path.dirname(base_path)

    def replace_img(match):
        prefix = match.group(1)
        src = match.group(2)
        # Skip absolute URLs and data URIs
        if src.startswith(('http://', 'https://', '/', 'data:')):
            return match.group(0)
        # Resolve relative path
        abs_path = os.path.normpath(os.path.join(base_dir, src))
        ext = os.path.splitext(abs_path)[1].lower()
        if ext in IMAGE_EXTENSIONS and is_path_allowed(abs_path):
            from urllib.parse import quote
            return f'{prefix}/api/image?file={quote(abs_path, safe="/")}"'
        return match.group(0)

    return re.sub(r'(<img\s[^>]*src=")([^"]+)"', replace_img, html)

# ── Helpers ──────────────────────────────────────────────────────────────────

def format_size(size):
    """Format file size for humans"""
    for unit in ['B', 'KB', 'MB', 'GB']:
        if size < 1024:
            return f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} TB"

VIEWABLE_EXTENSIONS = [
    '.md', '.json', '.yaml', '.yml', '.txt', '.py', '.sh', '.js',
    '.html', '.css', '.xml', '.ini', '.conf', '.log', '.toml',
    '.cfg', '.env', '.rs', '.go', '.java', '.c', '.cpp', '.h',
    '.ts', '.tsx', '.jsx', '.sql', '.r', '.rb', '.php', '.pl',
    '.lua', '.vim', '.csv', '.diff', '.patch', '.bat', '.ps1',
]

IMAGE_EXTENSIONS = ['.png', '.jpg', '.jpeg', '.gif', '.bmp', '.webp', '.svg', '.ico', '.tiff', '.tif']

LANG_MAP = {
    '.json': 'json', '.yaml': 'yaml', '.yml': 'yaml',
    '.py': 'python', '.sh': 'bash', '.js': 'javascript',
    '.html': 'html', '.css': 'css', '.txt': 'text',
    '.xml': 'xml', '.ini': 'ini', '.conf': 'ini',
    '.log': 'text', '.toml': 'toml', '.cfg': 'ini',
    '.env': 'bash', '.rs': 'rust', '.go': 'go',
    '.java': 'java', '.c': 'c', '.cpp': 'cpp', '.h': 'c',
    '.ts': 'typescript', '.tsx': 'typescript', '.jsx': 'javascript',
    '.sql': 'sql', '.r': 'r', '.rb': 'ruby', '.php': 'php',
    '.pl': 'perl', '.lua': 'lua', '.vim': 'vim',
    '.csv': 'text', '.diff': 'diff', '.patch': 'diff',
    '.bat': 'batch', '.ps1': 'powershell',
}

ICON_MAP = {
    '.md': '📄', '.json': '📋', '.yaml': '⚙️', '.yml': '⚙️',
    '.py': '🐍', '.sh': '🔧', '.js': '📜', '.html': '🌐',
    '.css': '🎨', '.txt': '📝', '.log': '📊',
    '.db': '🗄️', '.sqlite': '🗄️',
    '.png': '🖼️', '.jpg': '🖼️', '.jpeg': '🖼️', '.gif': '🖼️',
    '.pdf': '📕', '.rs': '🦀', '.go': '🐹', '.java': '☕',
    '.ts': '📜', '.tsx': '📜', '.jsx': '📜',
}

# ── Erweiterungen aus extensions.d/ ─────────────────────────────────────────
#
# WOZU (Anfrage eines Maintainers, 2026-08-19):
#   Neue Dateitypen sollen per YAML ergaenzbar sein, ohne fileview.py
#   anzufassen und ohne ein Update auszurollen. Anlass war ein
#   Terminal-Linkifier (WezTerm): Er reicht Pfade an FileView weiter, und was hier nicht
#   in der Liste steht, laesst sich nicht anzeigen.
#
#   highlight.js im Frontend kann ohnehin 190+ Sprachen — es fehlt nur die
#   Zuordnung Endung -> Sprache. Der Aufwand liegt also nicht im Koennen,
#   sondern in einer Tabelle, die bisher nur ich pflegen konnte.
#
# FORM (wie in der Anfrage skizziert, uebernommen):
#   extensions.d/rust-oekosystem.yaml
#     extensions:
#       .rst:  { lang: rst,       icon: 📖 }
#       .kt:   { lang: kotlin,    icon: 🎯 }
#
# GRUNDSAETZE, an denen mir mehr liegt als an der Bequemlichkeit:
#
#   * EINE KAPUTTE DATEI DARF DEN DIENST NICHT MITNEHMEN. Sie wird
#     uebersprungen und gemeldet. Wer eine Endung ergaenzt, soll nicht den
#     Betrachter fuer alle lahmlegen koennen.
#   * UEBERSCHREIBEN WIRD GEMELDET. Wer eine eingebaute Endung neu belegt, darf
#     das — aber es steht im Log. Eine stille Aenderung an einem Standard ist
#     die Sorte Fehler, die niemand mehr findet.
#   * NORMALISIERT WIRD HIER, NICHT BEIM NUTZER. "rst", ".RST" und ".rst"
#     meinen dasselbe. Eine Schnittstelle, die an einem fehlenden Punkt
#     scheitert und dazu schweigt, ist keine.
#   * FEHLT DAS VERZEICHNIS, ist das kein Fehler, sondern der Normalfall.

EXTENSIONS_DIR = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), 'extensions.d')

#: Was aus Plugins kam — fuer /api/config, damit man ohne Log-Lesen sieht,
#: ob eine Ergaenzung angekommen ist.
PLUGIN_INFO = {'geladen': [], 'endungen': [], 'fehler': [], 'ueberschrieben': []}


def _normalisiere_endung(rohe_endung):
    """"rst", ".RST", " .rst " -> ".rst". Gibt None bei Unbrauchbarem."""
    e = str(rohe_endung).strip().lower()
    if not e:
        return None
    if not e.startswith('.'):
        e = '.' + e
    # Ein Punkt allein oder Pfadtrenner sind keine Endung.
    if e == '.' or '/' in e or '\\' in e:
        return None
    return e


def load_extension_plugins():
    """extensions.d/*.yaml in die eingebauten Tabellen mischen."""
    if not os.path.isdir(EXTENSIONS_DIR):
        return

    try:
        import yaml
    except ImportError:
        PLUGIN_INFO['fehler'].append(
            'PyYAML fehlt — extensions.d/ wird ignoriert. Abhilfe: pip install pyyaml')
        print(f"WARNUNG: {PLUGIN_INFO['fehler'][-1]}", file=sys.stderr)
        return

    # Sortiert, damit die Reihenfolge vorhersagbar ist: Bei zwei Dateien, die
    # dieselbe Endung belegen, gewinnt die alphabetisch spaetere — und das ist
    # nachvollziehbar, statt von der Verzeichnisreihenfolge abzuhaengen.
    for name in sorted(os.listdir(EXTENSIONS_DIR)):
        if not name.endswith(('.yaml', '.yml')):
            continue
        pfad = os.path.join(EXTENSIONS_DIR, name)
        try:
            with open(pfad, 'r', encoding='utf-8') as f:
                daten = yaml.safe_load(f) or {}
        except Exception as e:
            PLUGIN_INFO['fehler'].append(f'{name}: {e}')
            print(f"WARNUNG: extensions.d/{name} uebersprungen: {e}", file=sys.stderr)
            continue

        eintraege = (daten or {}).get('extensions')
        if not isinstance(eintraege, dict):
            PLUGIN_INFO['fehler'].append(
                f"{name}: erwartet wird ein Abschnitt 'extensions:' mit Endungen darunter")
            print(f"WARNUNG: extensions.d/{name}: kein 'extensions:'-Abschnitt",
                  file=sys.stderr)
            continue

        for rohe_endung, angaben in eintraege.items():
            endung = _normalisiere_endung(rohe_endung)
            if endung is None:
                PLUGIN_INFO['fehler'].append(f'{name}: unbrauchbare Endung {rohe_endung!r}')
                continue
            if not isinstance(angaben, dict):
                angaben = {}

            war_eingebaut = endung in VIEWABLE_EXTENSIONS
            if endung not in VIEWABLE_EXTENSIONS:
                VIEWABLE_EXTENSIONS.append(endung)

            lang = angaben.get('lang')
            if lang:
                if war_eingebaut and LANG_MAP.get(endung) not in (None, lang):
                    PLUGIN_INFO['ueberschrieben'].append(
                        f'{endung}: lang {LANG_MAP[endung]} -> {lang} (aus {name})')
                LANG_MAP[endung] = str(lang)

            icon = angaben.get('icon')
            if icon:
                if war_eingebaut and ICON_MAP.get(endung) not in (None, icon):
                    PLUGIN_INFO['ueberschrieben'].append(
                        f'{endung}: icon {ICON_MAP[endung]} -> {icon} (aus {name})')
                ICON_MAP[endung] = str(icon)

            PLUGIN_INFO['endungen'].append(endung)

        PLUGIN_INFO['geladen'].append(name)

    if PLUGIN_INFO['geladen']:
        print(f"extensions.d: {len(PLUGIN_INFO['geladen'])} Datei(en), "
              f"{len(PLUGIN_INFO['endungen'])} Endung(en) ergaenzt: "
              f"{', '.join(PLUGIN_INFO['endungen'])}")
    for u in PLUGIN_INFO['ueberschrieben']:
        print(f"extensions.d: eingebaute Zuordnung ueberschrieben — {u}")

# ── API: Serve Frontend ─────────────────────────────────────────────────────

@app.route('/')
def serve_index():
    return send_from_directory(os.path.dirname(os.path.abspath(__file__)), 'index.html')


# App-Icons + Webmanifest (PR #2). send_from_directory verhindert
# Pfad-Ausbrueche (../) selbst und antwortet dann mit 404.
@app.route('/icons/<path:name>')
def serve_icons(name):
    return send_from_directory(
        os.path.join(os.path.dirname(os.path.abspath(__file__)), 'icons'), name)


# DOMPurify lokal statt vom CDN: feste Version, feste Summe. Nur DIESER Name wird
# ausgeliefert, und bei JEDER Auslieferung wird die Summe geprueft: stimmt sie nicht
# (Datei ersetzt oder beschaedigt), antwortet der Dienst mit einem Fehler statt mit
# einem anderen Skript. Die Seite zeigt dann ihre Fehlermeldung und rendert nichts
# (fail-closed). Die Datei liegt unter vendor/ (Lizenz Apache 2.0 / MPL 2.0, im Kopf).
PURIFY_NAME = 'purify-3.2.4.min.js'
PURIFY_SHA256 = '8eb41b658831fab175fad9bcd00fcb2d84e0ed3a25a55053d4ecd4444b8b43a0'


@app.route('/vendor/' + PURIFY_NAME)
def serve_purify():
    pfad = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'vendor', PURIFY_NAME)
    try:
        with open(pfad, 'rb') as f:
            daten = f.read()
    except OSError:
        return ('DOMPurify fehlt auf dem Server', 404)
    if hashlib.sha256(daten).hexdigest() != PURIFY_SHA256:
        return ('DOMPurify: Summe stimmt nicht, nicht ausgeliefert', 500)
    antwort = make_response(daten)
    antwort.headers['Content-Type'] = 'application/javascript; charset=utf-8'
    antwort.headers['Cache-Control'] = 'no-cache'
    return antwort

# ── API: Config ──────────────────────────────────────────────────────────────

@app.route('/api/config')
def get_config():
    """Return public-safe configuration subset"""
    return jsonify({
        'title': CONFIG.get('title', 'FileView'),
        'default_directory': CONFIG.get('default_directory', '/'),
        'allowed_paths': CONFIG.get('allowed_paths', []),
        'features': CONFIG.get('features', {}),
        'favorite_paths': CONFIG.get('favorite_paths', []),
        # Maintainer-Wunsch 19.08.: sichtbar machen, was aus extensions.d/ kam.
        # Ohne das muesste man Logs lesen, um zu erfahren, ob eine ergaenzte
        # Endung angekommen ist — und Logs liest niemand, wenn etwas
        # scheinbar funktioniert.
        'extensions': {
            'gesamt': sorted(VIEWABLE_EXTENSIONS),
            'aus_plugins': PLUGIN_INFO,
        },
    })

# ── API: View File ───────────────────────────────────────────────────────────

@app.route('/api/view')
def view_file():
    """Read and render a file (Markdown → HTML, code → syntax-highlighted)"""
    filepath = request.args.get('file', '')

    if not filepath:
        return jsonify({'error': 'No file path provided', 'usage': '/api/view?file=/path/to/file.md'}), 400

    if not is_path_allowed(filepath):
        return jsonify({'error': 'Path not allowed'}), 403

    file_ext = os.path.splitext(filepath)[1].lower()
    if file_ext and file_ext not in VIEWABLE_EXTENSIONS:
        return jsonify({'error': f'File type not supported'}), 400

    if not os.path.exists(filepath):
        return jsonify({'error': f'File not found: {filepath}'}), 404

    try:
        with open(filepath, 'r', encoding='utf-8', errors='replace') as f:
            content = f.read()

        if file_ext == '.md':
            # No 'codehilite': it emitted Pygments spans for which no CSS was
            # ever shipped. Plain fenced_code yields <code class="language-x">,
            # which the frontend highlights with highlight.js like code files.
            md = markdown.Markdown(extensions=[
                'tables', 'fenced_code', 'toc', 'meta', 'nl2br'
            ])
            html = md.convert(content)
            # Sanitize HTML to prevent XSS (defense-in-depth, frontend uses DOMPurify too)
            import re as _re
            html = _re.sub(r'<script[^>]*>.*?</script>', '', html, flags=_re.DOTALL | _re.IGNORECASE)
            html = _re.sub(r'<iframe[^>]*>.*?</iframe>', '', html, flags=_re.DOTALL | _re.IGNORECASE)
            html = _re.sub(r'<object[^>]*>.*?</object>', '', html, flags=_re.DOTALL | _re.IGNORECASE)
            html = _re.sub(r'<embed[^>]*/?>', '', html, flags=_re.IGNORECASE)
            html = _re.sub(r'<style[^>]*>.*?</style>', '', html, flags=_re.DOTALL | _re.IGNORECASE)
            html = _re.sub(r'<meta[^>]*>', '', html, flags=_re.IGNORECASE)
            html = _re.sub(r'<form[^>]*>.*?</form>', '', html, flags=_re.DOTALL | _re.IGNORECASE)
            html = _re.sub(r'\bon\w+\s*=\s*["\'][^"\']*["\']', '', html, flags=_re.IGNORECASE)
            html = _re.sub(r'\bon\w+\s*=\s*[^\s>]+', '', html, flags=_re.IGNORECASE)
            html = _re.sub(r'<a\s([^>]*)href\s*=\s*["\']javascript:[^"\']*["\']', '<a \\1href="#"', html, flags=_re.IGNORECASE)
            html = _re.sub(r'<a\s([^>]*)href\s*=\s*["\']data:[^"\']*["\']', '<a \\1href="#"', html, flags=_re.IGNORECASE)
            html = convert_internal_links(html, filepath)
            html = convert_relative_images(html, filepath)
            meta = getattr(md, 'Meta', {})
            toc = getattr(md, 'toc', '')
        else:
            lang = LANG_MAP.get(file_ext, 'text')
            import html as html_module
            escaped_content = html_module.escape(content)
            html = f'<pre><code class="language-{lang}">{escaped_content}</code></pre>'
            meta = {}
            toc = ''

        return jsonify({
            'success': True,
            'file': filepath,
            'filename': os.path.basename(filepath),
            'directory': os.path.dirname(filepath),
            'html': html,
            'toc': toc,
            'meta': meta,
            'raw_length': len(content),
        })

    except Exception as e:
        return jsonify({'error': str(e)}), 500

# ── API: Raw File ────────────────────────────────────────────────────────────

@app.route('/api/raw')
def get_raw():
    """Return raw file content as plain text"""
    filepath = request.args.get('file', '')

    if not filepath or not is_path_allowed(filepath):
        return jsonify({'error': 'Not allowed'}), 403

    if not os.path.exists(filepath):
        return jsonify({'error': 'Not found'}), 404

    try:
        with open(filepath, 'r', encoding='utf-8', errors='replace') as f:
            return f.read(), 200, {'Content-Type': 'text/plain; charset=utf-8'}
    except Exception as e:
        return jsonify({'error': str(e)}), 500

# ── API: Browse Directory ────────────────────────────────────────────────────

@app.route('/api/browse')
def browse_directory():
    """List directory contents with navigation"""
    directory = request.args.get('dir', CONFIG.get('default_directory', '/'))

    # Apply path conversion if configured
    directory = convert_path(directory)

    if not directory.endswith('/'):
        directory += '/'

    if not is_path_allowed(directory):
        return jsonify({'error': 'Path not allowed'}), 403

    if not os.path.isdir(directory):
        return jsonify({'error': f'Directory not found: {directory}'}), 404

    try:
        items = []

        # Parent directory
        parent = os.path.dirname(directory.rstrip('/'))
        if is_path_allowed(parent) and parent != directory.rstrip('/'):
            items.append({
                'name': '..',
                'type': 'parent',
                'path': parent,
                'size': 0,
                'icon': '⬆️',
            })

        for entry in sorted(os.listdir(directory)):
            if entry.startswith('.'):
                continue

            full_path = os.path.join(directory, entry)

            if os.path.islink(full_path) and not os.path.exists(full_path):
                continue

            try:
                if os.path.isdir(full_path):
                    items.append({
                        'name': entry,
                        'type': 'directory',
                        'path': full_path,
                        'size': 0,
                        'mtime': os.path.getmtime(full_path),
                        'icon': '📁',
                    })
                else:
                    ext = os.path.splitext(entry)[1].lower()
                    size = os.path.getsize(full_path)
                    viewable = ext in VIEWABLE_EXTENSIONS or ext in IMAGE_EXTENSIONS or ext == ''

                    items.append({
                        'name': entry,
                        'type': 'file',
                        'path': full_path,
                        'size': size,
                        'size_human': format_size(size),
                        'mtime': os.path.getmtime(full_path),
                        'extension': ext,
                        'viewable': viewable,
                        'icon': ICON_MAP.get(ext, '📄'),
                    })
            except (OSError, IOError):
                continue

        dir_count = sum(1 for i in items if i['type'] == 'directory')
        file_count = sum(1 for i in items if i['type'] == 'file')
        viewable_count = sum(1 for i in items if i.get('viewable', False))

        return jsonify({
            'success': True,
            'directory': directory,
            'parent': parent if is_path_allowed(parent) else None,
            'items': items,
            'stats': {
                'directories': dir_count,
                'files': file_count,
                'viewable': viewable_count,
            },
        })

    except Exception as e:
        return jsonify({'error': str(e)}), 500

# ── API: Check Path ──────────────────────────────────────────────────────────

@app.route('/api/check-path')
def check_path():
    """Check if a path exists and what type it is"""
    path = request.args.get('path', '')
    path = convert_path(path)

    allowed = is_path_allowed(path)
    if not allowed:
        return jsonify({
            'converted': path,
            'exists': False,
            'is_file': False,
            'is_dir': False,
            'allowed': False,
        })

    return jsonify({
        'converted': path,
        'exists': os.path.exists(path),
        'is_file': os.path.isfile(path),
        'is_dir': os.path.isdir(path),
        'allowed': True,
    })

# ── API: Image Preview ───────────────────────────────────────────────────────

@app.route('/api/image')
def serve_image():
    """Serve an image file directly"""
    filepath = request.args.get('file', '')

    if not filepath or not is_path_allowed(filepath):
        return jsonify({'error': 'Not allowed'}), 403

    if not os.path.isfile(filepath):
        return jsonify({'error': 'Not found'}), 404

    ext = os.path.splitext(filepath)[1].lower()
    if ext not in IMAGE_EXTENSIONS:
        return jsonify({'error': 'Not an image'}), 400

    return send_file(filepath)

@app.route('/api/image/info')
def image_info():
    """Return image metadata (dimensions, format, EXIF basics)"""
    filepath = request.args.get('file', '')

    if not filepath or not is_path_allowed(filepath):
        return jsonify({'error': 'Not allowed'}), 403

    if not os.path.isfile(filepath):
        return jsonify({'error': 'Not found'}), 404

    ext = os.path.splitext(filepath)[1].lower()
    if ext not in IMAGE_EXTENSIONS:
        return jsonify({'error': 'Not an image'}), 400

    stat = os.stat(filepath)
    info = {
        'success': True,
        'file': filepath,
        'filename': os.path.basename(filepath),
        'directory': os.path.dirname(filepath),
        'extension': ext,
        'size': stat.st_size,
        'size_human': format_size(stat.st_size),
        'modified': datetime.fromtimestamp(stat.st_mtime).strftime('%Y-%m-%d %H:%M:%S'),
        'created': datetime.fromtimestamp(stat.st_ctime).strftime('%Y-%m-%d %H:%M:%S'),
    }

    # Try to get dimensions with Pillow
    try:
        from PIL import Image
        from PIL.ExifTags import TAGS
        img = Image.open(filepath)
        info['width'] = img.width
        info['height'] = img.height
        info['format'] = img.format or ext.lstrip('.')
        info['mode'] = img.mode  # RGB, RGBA, L, etc.

        # Basic EXIF data
        exif_data = {}
        try:
            raw_exif = img._getexif()
            if raw_exif:
                for tag_id, value in raw_exif.items():
                    tag = TAGS.get(tag_id, tag_id)
                    if tag in ('Make', 'Model', 'DateTime', 'ExposureTime',
                               'FNumber', 'ISOSpeedRatings', 'FocalLength',
                               'ImageWidth', 'ImageLength', 'Software'):
                        exif_data[tag] = str(value)
        except Exception:
            pass
        if exif_data:
            info['exif'] = exif_data

        img.close()
    except ImportError:
        # Pillow not available - return without dimensions
        info['width'] = None
        info['height'] = None
        info['format'] = ext.lstrip('.')
    except Exception as e:
        info['width'] = None
        info['height'] = None
        info['format'] = ext.lstrip('.')

    return jsonify(info)

# ── API: File Operations (optional, config-gated) ───────────────────────────

@app.route('/api/files/copy', methods=['POST'])
def file_copy():
    """Copy a file or directory"""
    if not CONFIG.get('features', {}).get('file_operations'):
        return jsonify({'error': 'File operations are disabled'}), 403

    data = request.get_json()
    source = data.get('source', '')
    destination = data.get('destination', '')

    if not source or not destination:
        return jsonify({'error': 'source and destination required'}), 400
    if not is_path_allowed(source) or not is_path_allowed(destination):
        return jsonify({'error': 'Path not allowed'}), 403
    if not os.path.exists(source):
        return jsonify({'error': 'Source not found'}), 404
    if os.path.exists(destination):
        return jsonify({'error': 'Destination already exists'}), 409

    try:
        if os.path.isdir(source):
            shutil.copytree(source, destination)
        else:
            os.makedirs(os.path.dirname(destination), exist_ok=True)
            shutil.copy2(source, destination)
        return jsonify({'success': True, 'destination': destination})
    except Exception as e:
        return jsonify({'error': str(e)}), 500

@app.route('/api/files/move', methods=['POST'])
def file_move():
    """Move/rename a file or directory"""
    if not CONFIG.get('features', {}).get('file_operations'):
        return jsonify({'error': 'File operations are disabled'}), 403

    data = request.get_json()
    source = data.get('source', '')
    destination = data.get('destination', '')

    if not source or not destination:
        return jsonify({'error': 'source and destination required'}), 400
    if not is_path_allowed(source) or not is_path_allowed(destination):
        return jsonify({'error': 'Path not allowed'}), 403
    if not os.path.exists(source):
        return jsonify({'error': 'Source not found'}), 404
    if os.path.exists(destination):
        return jsonify({'error': 'Destination already exists'}), 409

    try:
        os.makedirs(os.path.dirname(destination), exist_ok=True)
        shutil.move(source, destination)
        return jsonify({'success': True, 'destination': destination})
    except Exception as e:
        return jsonify({'error': str(e)}), 500

@app.route('/api/files/rename', methods=['POST'])
def file_rename():
    """Rename a file or directory"""
    if not CONFIG.get('features', {}).get('file_operations'):
        return jsonify({'error': 'File operations are disabled'}), 403

    data = request.get_json()
    path = data.get('path', '')
    new_name = data.get('new_name', '')

    if not path or not new_name:
        return jsonify({'error': 'path and new_name required'}), 400
    if '/' in new_name or '\\' in new_name:
        return jsonify({'error': 'new_name must not contain path separators'}), 400
    if not is_path_allowed(path):
        return jsonify({'error': 'Path not allowed'}), 403
    if not os.path.exists(path):
        return jsonify({'error': 'Not found'}), 404

    destination = os.path.join(os.path.dirname(path), new_name)
    if not is_path_allowed(destination):
        return jsonify({'error': 'Destination path not allowed'}), 403
    if os.path.exists(destination):
        return jsonify({'error': 'Name already taken'}), 409

    try:
        os.rename(path, destination)
        return jsonify({'success': True, 'new_path': destination})
    except Exception as e:
        return jsonify({'error': str(e)}), 500

@app.route('/api/files/delete', methods=['DELETE'])
def file_delete():
    """Delete a single file"""
    if not CONFIG.get('features', {}).get('file_operations'):
        return jsonify({'error': 'File operations are disabled'}), 403

    data = request.get_json()
    path = data.get('path', '')

    if not path:
        return jsonify({'error': 'path required'}), 400
    if not is_path_allowed(path):
        return jsonify({'error': 'Path not allowed'}), 403
    if not os.path.exists(path):
        return jsonify({'error': 'Not found'}), 404
    if os.path.isdir(path):
        return jsonify({'error': 'Cannot delete directories (safety). Use rmdir for empty directories.'}), 400

    try:
        os.remove(path)
        return jsonify({'success': True, 'deleted': path})
    except Exception as e:
        return jsonify({'error': str(e)}), 500

@app.route('/api/files/new-file', methods=['POST'])
def file_new_file():
    """Create a new empty file"""
    if not CONFIG.get('features', {}).get('file_operations'):
        return jsonify({'error': 'File operations are disabled'}), 403

    data = request.get_json()
    directory = data.get('directory', '')
    name = data.get('name', '')

    if not directory or not name:
        return jsonify({'error': 'directory and name required'}), 400
    if '/' in name or '\\' in name:
        return jsonify({'error': 'name must not contain path separators'}), 400
    if not is_path_allowed(directory):
        return jsonify({'error': 'Path not allowed'}), 403

    filepath = os.path.join(directory, name)
    if not is_path_allowed(filepath):
        return jsonify({'error': 'Path not allowed'}), 403
    if os.path.exists(filepath):
        return jsonify({'error': 'File already exists'}), 409

    try:
        with open(filepath, 'w') as f:
            f.write('')
        return jsonify({'success': True, 'path': filepath})
    except Exception as e:
        return jsonify({'error': str(e)}), 500

@app.route('/api/files/new-folder', methods=['POST'])
def file_new_folder():
    """Create a new directory"""
    if not CONFIG.get('features', {}).get('file_operations'):
        return jsonify({'error': 'File operations are disabled'}), 403

    data = request.get_json()
    directory = data.get('directory', '')
    name = data.get('name', '')

    if not directory or not name:
        return jsonify({'error': 'directory and name required'}), 400
    if '/' in name or '\\' in name:
        return jsonify({'error': 'name must not contain path separators'}), 400
    if not is_path_allowed(directory):
        return jsonify({'error': 'Path not allowed'}), 403

    folderpath = os.path.join(directory, name)
    if not is_path_allowed(folderpath):
        return jsonify({'error': 'Path not allowed'}), 403
    if os.path.exists(folderpath):
        return jsonify({'error': 'Already exists'}), 409

    try:
        os.makedirs(folderpath)
        return jsonify({'success': True, 'path': folderpath})
    except Exception as e:
        return jsonify({'error': str(e)}), 500

# ── Init (for both gunicorn and direct run) ──────────────────────────────────

load_config()
load_extension_plugins()
cors_origins = CONFIG.get('cors_origins', ['http://192.168.178.*'])
CORS(app, origins=cors_origins)

# ── Main ─────────────────────────────────────────────────────────────────────

if __name__ == '__main__':
    host = CONFIG.get('host', '0.0.0.0')
    port = CONFIG.get('port', 8080)
    print(f"FileView starting on http://{host}:{port}")
    print(f"Allowed paths: {CONFIG.get('allowed_paths', [])}")
    print(f"CORS origins: {cors_origins}")
    app.run(host=host, port=port, debug=False, threaded=True)
