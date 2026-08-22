"""Serve the built React SPA (frontend/dist) from Django.

The SPA owns every URL under /app/. Deep links (e.g. /app/employees/12)
must return index.html so React Router can resolve them; bundled assets
are streamed straight from the dist folder.
"""
from pathlib import Path

from django.conf import settings
from django.http import FileResponse, Http404

DIST_DIR = Path(getattr(settings, 'SPA_DIST_DIR', Path(__file__).resolve().parents[2] / 'frontend' / 'dist'))


def _resolve(relative):
    target = (DIST_DIR / relative).resolve()
    if not str(target).startswith(str(DIST_DIR.resolve())):
        raise Http404
    return target


def spa(request, path=''):
    candidate = _resolve(path)
    if candidate.is_file():
        # Real build output (hashed bundles, favicon, fonts, …).
        return FileResponse(candidate.open('rb'))
    if path.startswith('assets/'):
        # Stale hashed bundle — do not mask it with the HTML shell.
        raise Http404
    index = DIST_DIR / 'index.html'
    if not index.is_file():
        raise Http404('SPA build missing — run `npm run build` in frontend/')
    return FileResponse(index.open('rb'))
