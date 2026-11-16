"""DSH Go v1.1.0 supported loopback login; no task or redirect execution."""
import json
import os
import time
import tempfile
from pathlib import Path
from http.client import HTTPConnection, HTTPException
from http.cookies import SimpleCookie
from urllib.parse import urlsplit, parse_qs, urlencode


class DshConnection:
    authority = '127.0.0.1:3080'

    def __init__(self, path, factory=HTTPConnection):
        self.path = Path(path)
        self.factory = factory

    def _exchange(self, path, headers=None):
        connection = self.factory('127.0.0.1', 3080, timeout=2)
        try:
            connection.request('GET', path, headers=headers or {})
            response = connection.getresponse()
            return response.status, response.getheaders()
        finally:
            connection.close()

    def pair(self, launch_url):
        if not isinstance(launch_url, str) or len(launch_url) > 8192:
            return {'state': 'invalid_launch_url'}
        try:
            url = urlsplit(launch_url)
        except ValueError:
            return {'state': 'invalid_launch_url'}
        query = parse_qs(url.query)
        if (url.scheme != 'http' or url.netloc != self.authority or
                url.path not in ('', '/') or url.fragment or
                set(query) != {'token'} or len(query['token']) != 1):
            return {'state': 'invalid_launch_url'}
        try:
            status, headers = self._exchange('/?' + urlencode({'token': query['token'][0]}))
            if status not in (302, 303):
                return {'state': 'authentication_rejected'}
            for key, value in headers:
                if key.lower() != 'set-cookie':
                    continue
                cookie = SimpleCookie()
                cookie.load(value)
                for name, item in cookie.items():
                    if not name.startswith('dsh-auth-') or not item.value:
                        continue
                    age = min(int(item['max-age'] or 2592000), 2592000)
                    if age <= 0:
                        continue
                    record = {'authority': self.authority, 'cookie': item.OutputString(attrs=[]),
                              'expires': time.time() + age}
                    self.path.parent.mkdir(parents=True, exist_ok=True)
                    if self.path.is_symlink():
                        return {'state': 'pairing_failed'}
                    fd, temporary = tempfile.mkstemp(dir=self.path.parent, prefix='.dsh-cookie-')
                    try:
                        with os.fdopen(fd, 'w', encoding='utf-8') as stream:
                            json.dump(record, stream)
                            stream.flush()
                            os.fsync(stream.fileno())
                        os.chmod(temporary, 0o600)
                        os.replace(temporary, self.path)
                    finally:
                        if os.path.exists(temporary):
                            os.unlink(temporary)
                    return {'state': 'paired'}
            return {'state': 'missing_cookie'}
        except (OSError, ValueError, HTTPException):
            return {'state': 'pairing_failed'}

    def auth_headers(self):
        headers = {}
        try:
            if self.path.is_symlink() or self.path.stat().st_size > 16384:
                raise ValueError('invalid credential file')
            record = json.loads(self.path.read_text(encoding='utf-8'))
            if not isinstance(record, dict):
                raise ValueError('invalid credential schema')
            if record.get('authority') == self.authority and record.get('expires', 0) > time.time():
                value = record.get('cookie', '')
                if isinstance(value, str) and value.startswith('dsh-auth-') and '\r' not in value and '\n' not in value:
                    headers['Cookie'] = value
        except (OSError, ValueError, TypeError):
            pass
        return headers

    def status(self):
        headers = self.auth_headers()
        try:
            status, _ = self._exchange('/', headers)
            return {'reachable': True, 'http_status': status,
                    'authenticated': status == 200 and bool(headers),
                    'authentication_required': status in (401, 403),
                    'instruction': '仅验证连接与认证，不证明模型、任务或手机操控可用。'}
        except (OSError, HTTPException):
            return {'reachable': False, 'authenticated': False}
