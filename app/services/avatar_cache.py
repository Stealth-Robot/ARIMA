"""On-disk cache of user profile images, so browsers load them same-origin with long cache headers."""

import glob
import hashlib
import ipaddress
import logging
import mimetypes
import os
import socket
import tempfile
import urllib.parse
import urllib.request

from app.extensions import db

logger = logging.getLogger(__name__)

_MAX_BYTES = 10 * 1024 * 1024
_TIMEOUT = 10
# Some image hosts refuse the default urllib User-Agent.
_UA = 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/141.0 Safari/537.36'


def url_key(url):
    return hashlib.sha1(url.encode()).hexdigest()


def _cache_dir():
    # Next to the SQLite DB, which is the persistent volume (/data) in production.
    path = os.path.join(os.path.dirname(os.path.abspath(db.engine.url.database)), 'avatar_cache')
    os.makedirs(path, exist_ok=True)
    return path


def _public_host(url):
    parts = urllib.parse.urlsplit(url)
    if parts.scheme not in ('http', 'https') or not parts.hostname:
        return False
    try:
        infos = socket.getaddrinfo(parts.hostname, parts.port or 443)
    except OSError:
        return False
    return all(ipaddress.ip_address(info[4][0]).is_global for info in infos)


class _PublicRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not _public_host(newurl):
            return None
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_opener = urllib.request.build_opener(_PublicRedirects)


def cached_path(url):
    """Return the local file for this image URL, fetching it on first use; None if it can't be fetched."""
    key = url_key(url)
    directory = _cache_dir()
    hits = glob.glob(os.path.join(directory, key + '.*'))
    if hits:
        return hits[0]
    if not _public_host(url):
        return None
    try:
        req = urllib.request.Request(url, headers={'User-Agent': _UA, 'Accept': 'image/*'})
        with _opener.open(req, timeout=_TIMEOUT) as resp:
            ctype = resp.headers.get_content_type()
            body = resp.read(_MAX_BYTES + 1)
    except Exception as e:
        logger.info('Avatar fetch failed for %s: %s', url, e)
        return None
    if not ctype.startswith('image/') or not body or len(body) > _MAX_BYTES:
        logger.info('Avatar fetch rejected for %s: %s, %d bytes', url, ctype, len(body))
        return None
    ext = mimetypes.guess_extension(ctype) or '.img'
    path = os.path.join(directory, key + ext)
    fd, tmp = tempfile.mkstemp(dir=directory)
    with os.fdopen(fd, 'wb') as f:
        f.write(body)
    os.replace(tmp, path)
    return path
