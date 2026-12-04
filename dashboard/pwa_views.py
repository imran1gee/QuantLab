import json

from django.conf import settings
from django.contrib.auth.decorators import login_not_required
from django.http import FileResponse, Http404, HttpResponse

PWA = settings.BASE_DIR / "pwa"
ICONS = {"icon-192.png", "icon-512.png", "icon-maskable-512.png", "apple-touch-icon.png"}

MANIFEST = {
    "name": "QuantLab",
    "short_name": "QuantLab",
    "description": "Paper-trading lab for learning algorithmic trading",
    "start_url": "/",
    "scope": "/",
    "display": "standalone",
    "background_color": "#ffffff",
    "theme_color": "#17365d",
    "icons": [
        {"src": "/pwa/icon-192.png", "sizes": "192x192", "type": "image/png", "purpose": "any"},
        {"src": "/pwa/icon-512.png", "sizes": "512x512", "type": "image/png", "purpose": "any"},
        {"src": "/pwa/icon-maskable-512.png", "sizes": "512x512", "type": "image/png",
         "purpose": "maskable"},
    ],
}


@login_not_required
def manifest(request):
    return HttpResponse(json.dumps(MANIFEST), content_type="application/manifest+json")


@login_not_required
def service_worker(request):
    resp = FileResponse(open(PWA / "sw.js", "rb"), content_type="application/javascript")
    resp["Service-Worker-Allowed"] = "/"
    resp["Cache-Control"] = "no-cache"
    return resp


@login_not_required
def offline(request):
    return FileResponse(open(PWA / "offline.html", "rb"), content_type="text/html")


@login_not_required
def icon(request, name):
    if name not in ICONS:
        raise Http404
    resp = FileResponse(open(PWA / name, "rb"), content_type="image/png")
    resp["Cache-Control"] = "public, max-age=86400"
    return resp
