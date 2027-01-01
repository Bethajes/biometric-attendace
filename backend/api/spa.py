"""Serve the built React web app (frontend/dist) from Django.

The app owns every address under /app/. Deep links such as /app/employees/12
must return index.html, so that React Router can open them.

The app is built for the root of a domain (``base`` in vite.config.js), so its
page asks for /assets/... and /favicon.svg. Both are served here too. A web
server that serves frontend/dist by itself works with the same build.
"""
from pathlib import Path

from django.conf import settings
from django.http import FileResponse, Http404

DIST_DIR = Path(getattr(settings, 'SPA_DIST_DIR', Path(__file__).resolve().parents[2] / 'frontend' / 'dist'))


def _resolve(relative):
    target = (DIST_DIR / relative).resolve()
    if not target.is_relative_to(DIST_DIR.resolve()):
        raise Http404
    return target


def asset(request, path):
    """A file of the build. Everything in assets/ has a hash of its content in
    its name, so a browser may keep it for ever."""
    target = _resolve(path)
    if not target.is_file():
        # An old bundle. Do not answer with the page instead.
        raise Http404
    response = FileResponse(target.open('rb'))
    if path.startswith('assets/'):
        response['Cache-Control'] = 'public, max-age=31536000, immutable'
    return response


def spa(request, path=''):
    if path.startswith('assets/') or (path and _resolve(path).is_file()):
        return asset(request, path)
    index = DIST_DIR / 'index.html'
    if not index.is_file():
        raise Http404('The web app is not built. Run `npm run build` in frontend/.')
    response = FileResponse(index.open('rb'))
    # The page names the bundles, so an old copy would ask for files that the
    # last deploy removed, and stay blank.
    response['Cache-Control'] = 'no-cache'
    return response
