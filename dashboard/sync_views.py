import json

from django.conf import settings
from django.http import HttpResponseNotAllowed, JsonResponse
from django.shortcuts import render

from portfolio import sync


def sync_start(request):
    if request.method != "POST":
        return HttpResponseNotAllowed(["POST"])
    if not request.user.is_superuser:
        return JsonResponse({"started": False, "error": "Only the owner can update market data."},
                            status=403)
    return JsonResponse({"started": sync.start_sync()})


def sync_status(request):
    return JsonResponse(sync.status_dict())


def rankings(request):
    folder = settings.BASE_DIR / "data"
    live = folder / "rankings_live.json"
    path = live if live.exists() else folder / "rankings.json"

    stocks = json.loads(path.read_text()) if path.exists() else []
    as_of = stocks[0]["date"] if stocks else None

    return render(request, "dashboard/rankings.html",
                  {"rankings": stocks, "as_of": as_of, "can_sync": request.user.is_superuser})
