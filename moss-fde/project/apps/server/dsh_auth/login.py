"""Bounded, instance-local admission for a password login."""

import base64
import hmac
import io
import ipaddress
import json
import math
import secrets
import sqlite3
import time
import wave
from contextlib import closing, contextmanager
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont


WINDOW = 15 * 60
CHALLENGE_AFTER = 3
COOLDOWN_AFTER = 6
COOLDOWN = 30
CHALLENGE_LIFETIME = 120
PENDING_LIFETIME = 30
_random = secrets.SystemRandom()


class LoginStep(Exception):
    def __init__(self, status, detail):
        super().__init__(detail['message'])
        self.status = status
        self.detail = detail


def _peer(source):
    try:
        address = ipaddress.ip_address(source)
    except ValueError:
        return 'unknown'
    if address.version == 4:
        return str(address)
    if address.ipv4_mapped:
        return str(address.ipv4_mapped)
    return str(ipaddress.ip_network(f'{address}/64', strict=False).network_address)


def _data_url(media_type, data):
    return f'data:{media_type};base64,{base64.b64encode(data).decode("ascii")}'


@lru_cache(maxsize=1)
def _audio_samples():
    path = Path(__file__).with_name('digits.json')
    return {digit: base64.b64decode(raw, validate=True) for digit, raw in json.loads(path.read_text()).items()}


def _render(answer):
    image = Image.new('RGB', (180, 52), (249, 250, 252))
    draw = ImageDraw.Draw(image)
    for _ in range(12):
        draw.line([(_random.randrange(180), _random.randrange(52)) for _ in range(2)],
                  fill=(163, 177, 196), width=1)
    font = ImageFont.load_default(size=31)
    for index, digit in enumerate(answer):
        tile = Image.new('RGBA', (35, 45))
        ImageDraw.Draw(tile).text((8, 0), digit, font=font, fill=(20, 41, 66))
        tile = tile.rotate(_random.randint(-22, 22), resample=Image.Resampling.BICUBIC)
        image.paste(tile, (10 + 31 * index, _random.randint(1, 7)), tile)
    png = io.BytesIO()
    image.save(png, format='PNG')
    wav = io.BytesIO()
    samples = _audio_samples()
    with wave.open(wav, 'wb') as output:
        output.setparams((1, 2, 8000, 0, 'NONE', 'not compressed'))
        for digit in answer:
            output.writeframes(samples[digit])
            output.writeframes(b'\0' * 3200)
    return {'image': _data_url('image/png', png.getvalue()), 'audio': _data_url('audio/wav', wav.getvalue())}


class LoginProtection:
    def __init__(self, database, *, clock=time.time):
        self.database = str(database)
        self.clock = clock
        with self._transaction() as db:
            db.execute('CREATE TABLE IF NOT EXISTS secret (id INTEGER PRIMARY KEY CHECK(id=1), key BLOB NOT NULL)')
            db.execute('INSERT OR IGNORE INTO secret VALUES (1, ?)', (secrets.token_bytes(32),))
            self.key = db.execute('SELECT key FROM secret WHERE id=1').fetchone()[0]
            db.execute('CREATE TABLE IF NOT EXISTS attempts (id TEXT PRIMARY KEY, account BLOB NOT NULL, peer BLOB NOT NULL, at REAL NOT NULL, pending INTEGER NOT NULL)')
            db.execute('CREATE INDEX IF NOT EXISTS attempts_account_at ON attempts(account, at)')
            db.execute('CREATE INDEX IF NOT EXISTS attempts_at ON attempts(at)')
            db.execute('CREATE TABLE IF NOT EXISTS challenges (account BLOB NOT NULL, peer BLOB NOT NULL, id TEXT NOT NULL, expires REAL NOT NULL, PRIMARY KEY(account, peer))')
            db.execute('CREATE INDEX IF NOT EXISTS challenges_expiry ON challenges(expires)')

    @contextmanager
    def _transaction(self):
        with closing(sqlite3.connect(self.database, timeout=3)) as db, db:
            db.execute('BEGIN IMMEDIATE')
            yield db

    def _digest(self, purpose, value):
        return hmac.digest(self.key, (purpose + '\0' + value).encode('utf-8'), 'sha256')

    def _answer(self, token):
        digest = self._digest('answer', token)
        return f'{int.from_bytes(digest[:8], "big") % 100000:05d}'

    _media = staticmethod(_render)

    @staticmethod
    def _prune(db, now):
        db.execute('DELETE FROM attempts WHERE at<=?', (now-WINDOW,))
        db.execute('DELETE FROM challenges WHERE expires<=?', (now,))

    @staticmethod
    def _risk(db, account, peer, now):
        total, pair, latest = db.execute('''SELECT COUNT(*),
            COUNT(CASE WHEN peer=? THEN 1 END), MAX(CASE WHEN peer=? THEN at END)
            FROM attempts WHERE account=? AND (pending=0 OR at>?)''',
            (peer, peer, account, now-PENDING_LIFETIME)).fetchone()
        retry = math.ceil(latest + COOLDOWN - now) if pair >= COOLDOWN_AFTER else 0
        return total, max(0, retry)

    @staticmethod
    def _challenge(db, account, peer, now, current=None):
        if current:
            return current
        token = secrets.token_urlsafe(24)
        db.execute('INSERT OR REPLACE INTO challenges VALUES (?, ?, ?, ?)',
                   (account, peer, token, now+CHALLENGE_LIFETIME))
        return token

    def _prompt(self, token=None, wait=0):
        if wait:
            return LoginStep(429, {'code': 'login_retry_later', 'message': '尝试较频繁，请稍后重试。', 'retry_after': wait})
        if token:
            return LoginStep(428, {'code': 'login_challenge_required', 'message': '请完成验证后继续。',
                                   'challenge': {'id': token, **self._media(self._answer(token))}})
        return None

    def begin(self, username, source, challenge_id=None, answer=None):
        account = self._digest('account', username)
        peer = self._digest('peer', _peer(source))
        now = self.clock()
        with self._transaction() as db:
            self._prune(db, now)
            total, wait = self._risk(db, account, peer, now)
            challenge = None
            if not wait and total >= CHALLENGE_AFTER:
                row = db.execute('SELECT id FROM challenges WHERE account=? AND peer=?', (account, peer)).fetchone()
                current = row[0] if row else None
                if current and challenge_id == current:
                    db.execute('DELETE FROM challenges WHERE account=? AND peer=?', (account, peer))
                    if not isinstance(answer, str) or not answer.isascii() or not hmac.compare_digest(answer, self._answer(current)):
                        challenge = self._challenge(db, account, peer, now)
                else:
                    challenge = self._challenge(db, account, peer, now, current)
            if not wait and not challenge:
                attempt = secrets.token_urlsafe(24)
                db.execute('INSERT INTO attempts VALUES (?, ?, ?, ?, 1)', (attempt, account, peer, now))
                return attempt
        raise self._prompt(challenge, wait)

    def finish(self, attempt, *, failed):
        """Record a wrong password, a successful login, or an interrupted check (None)."""
        now = self.clock()
        with self._transaction() as db:
            row = db.execute('SELECT account, peer FROM attempts WHERE id=? AND pending=1', (attempt,)).fetchone()
            if not row:
                return None
            account, peer = row
            if failed is None:
                db.execute('DELETE FROM attempts WHERE id=?', (attempt,))
                return None
            if not failed:
                db.execute('DELETE FROM attempts WHERE account=? AND peer=? AND (pending=0 OR id=?)', (account, peer, attempt))
                db.execute('DELETE FROM challenges WHERE account=? AND peer=?', (account, peer))
                return None
            db.execute('UPDATE attempts SET pending=0, at=? WHERE id=?', (now, attempt))
            total, wait = self._risk(db, account, peer, now)
            challenge = None
            if not wait and total >= CHALLENGE_AFTER:
                row = db.execute('SELECT id FROM challenges WHERE account=? AND peer=? AND expires>?',
                                 (account, peer, now)).fetchone()
                challenge = self._challenge(db, account, peer, now, row[0] if row else None)
        return self._prompt(challenge, wait)

    def verify(self, username, source, challenge_id, answer, authenticate, is_bad_password):
        attempt = self.begin(username, source, challenge_id, answer)
        try:
            result = authenticate()
        except Exception as error:
            step = self.finish(attempt, failed=True if is_bad_password(error) else None)
            if step:
                raise step from None
            raise
        self.finish(attempt, failed=False)
        return result


@lru_cache(maxsize=8)
def for_database(database):
    return LoginProtection(database)
