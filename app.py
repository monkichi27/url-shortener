from flask import Flask, request, redirect, render_template, jsonify, url_for
import sqlite3
import string
import random
import qrcode
import io
import base64
from datetime import datetime, timedelta
import os

app = Flask(__name__)

def init_db():
    conn = sqlite3.connect('urls.db')
    c = conn.cursor()
    c.execute('''CREATE TABLE IF NOT EXISTS urls
                 (id INTEGER PRIMARY KEY AUTOINCREMENT,
                  original_url TEXT NOT NULL,
                  short_code TEXT UNIQUE NOT NULL,
                  click_count INTEGER DEFAULT 0,
                  expires_at TIMESTAMP NULL,
                  created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)''')

    c.execute('''CREATE TABLE IF NOT EXISTS clicks
                 (id INTEGER PRIMARY KEY AUTOINCREMENT,
                  url_id INTEGER,
                  ip_address TEXT,
                  user_agent TEXT,
                  clicked_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                  FOREIGN KEY (url_id) REFERENCES urls (id))''')

    conn.commit()
    conn.close()

def generate_short_code(length=6):
    characters = string.ascii_letters + string.digits
    return ''.join(random.choice(characters) for _ in range(length))

def get_db_connection():
    conn = sqlite3.connect('urls.db')
    conn.row_factory = sqlite3.Row
    return conn

@app.route('/')
def index():
    return render_template('index.html')

@app.route('/shorten', methods=['POST'])
def shorten_url():
    original_url = request.form['url']
    custom_code = request.form.get('custom_code', '').strip()
    expires_days = request.form.get('expires_days', '')

    if not original_url:
        return jsonify({'error': 'URL is required'}), 400

    if not original_url.startswith(('http://', 'https://')):
        original_url = 'http://' + original_url

    conn = get_db_connection()

    # Calculate expiration date
    expires_at = None
    if expires_days and expires_days.isdigit():
        expires_at = datetime.now() + timedelta(days=int(expires_days))

    # Check if URL already exists
    existing = conn.execute('SELECT short_code FROM urls WHERE original_url = ?',
                           (original_url,)).fetchone()

    if existing:
        short_code = existing['short_code']
    else:
        # Use custom code or generate random
        if custom_code:
            # Check if custom code is available
            if conn.execute('SELECT id FROM urls WHERE short_code = ?',
                           (custom_code,)).fetchone():
                conn.close()
                return jsonify({'error': 'Custom code already exists'}), 400
            short_code = custom_code
        else:
            # Generate unique short code
            while True:
                short_code = generate_short_code()
                if not conn.execute('SELECT id FROM urls WHERE short_code = ?',
                                   (short_code,)).fetchone():
                    break

        # Insert new URL
        conn.execute('INSERT INTO urls (original_url, short_code, expires_at) VALUES (?, ?, ?)',
                    (original_url, short_code, expires_at))
        conn.commit()

    conn.close()

    short_url = request.host_url + short_code

    # Generate QR code
    qr = qrcode.QRCode(version=1, box_size=10, border=5)
    qr.add_data(short_url)
    qr.make(fit=True)

    img = qr.make_image(fill_color="black", back_color="white")
    buffered = io.BytesIO()
    img.save(buffered, format="PNG")
    img_str = base64.b64encode(buffered.getvalue()).decode()

    return jsonify({
        'short_url': short_url,
        'original_url': original_url,
        'qr_code': img_str,
        'expires_at': expires_at.isoformat() if expires_at else None
    })

@app.route('/<short_code>')
def redirect_to_url(short_code):
    conn = get_db_connection()
    url_data = conn.execute('SELECT id, original_url, expires_at FROM urls WHERE short_code = ?',
                           (short_code,)).fetchone()

    if not url_data:
        conn.close()
        return "URL not found", 404

    # Check if URL has expired
    if url_data['expires_at']:
        expires_at = datetime.fromisoformat(url_data['expires_at'])
        if datetime.now() > expires_at:
            conn.close()
            return "URL has expired", 410

    # Update click count
    conn.execute('UPDATE urls SET click_count = click_count + 1 WHERE id = ?',
                (url_data['id'],))

    # Log click details
    ip_address = request.environ.get('HTTP_X_FORWARDED_FOR', request.environ.get('REMOTE_ADDR'))
    user_agent = request.environ.get('HTTP_USER_AGENT')
    conn.execute('INSERT INTO clicks (url_id, ip_address, user_agent) VALUES (?, ?, ?)',
                (url_data['id'], ip_address, user_agent))

    conn.commit()
    conn.close()

    return redirect(url_data['original_url'])

@app.route('/stats')
def stats():
    conn = get_db_connection()
    urls = conn.execute('SELECT * FROM urls ORDER BY created_at DESC').fetchall()
    conn.close()

    return render_template('stats.html', urls=urls)

@app.route('/analytics/<short_code>')
def analytics(short_code):
    conn = get_db_connection()

    # Get URL info
    url_data = conn.execute('SELECT * FROM urls WHERE short_code = ?',
                           (short_code,)).fetchone()

    if not url_data:
        conn.close()
        return "URL not found", 404

    # Get click history
    clicks = conn.execute('''SELECT DATE(clicked_at) as click_date, COUNT(*) as click_count
                            FROM clicks WHERE url_id = ?
                            GROUP BY DATE(clicked_at)
                            ORDER BY click_date DESC''',
                         (url_data['id'],)).fetchall()

    # Get recent clicks
    recent_clicks = conn.execute('''SELECT ip_address, user_agent, clicked_at
                                   FROM clicks WHERE url_id = ?
                                   ORDER BY clicked_at DESC LIMIT 10''',
                                (url_data['id'],)).fetchall()

    conn.close()

    return render_template('analytics.html',
                         url_data=url_data,
                         clicks=clicks,
                         recent_clicks=recent_clicks)

@app.route('/api/stats')
def api_stats():
    conn = get_db_connection()

    total_urls = conn.execute('SELECT COUNT(*) as count FROM urls').fetchone()['count']
    total_clicks = conn.execute('SELECT SUM(click_count) as count FROM urls').fetchone()['count'] or 0

    top_urls = conn.execute('''SELECT short_code, original_url, click_count
                              FROM urls ORDER BY click_count DESC LIMIT 5''').fetchall()

    conn.close()

    return jsonify({
        'total_urls': total_urls,
        'total_clicks': total_clicks,
        'top_urls': [dict(url) for url in top_urls]
    })

if __name__ == '__main__':
    init_db()
    port = int(os.environ.get('PORT', 5000))
    app.run(host='0.0.0.0', port=port, debug=False)