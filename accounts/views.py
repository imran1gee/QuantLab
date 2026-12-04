import hmac
import os

from django import forms
from django.contrib import messages
from django.contrib.auth import login
from django.contrib.auth.decorators import login_not_required
from django.contrib.auth.forms import UserCreationForm
from django.contrib.auth.views import LoginView, PasswordChangeView
from django.core.cache import cache
from django.shortcuts import redirect, render
from django.urls import reverse_lazy
from django.views.decorators.http import require_POST

from accounts.models import StudentProfile

MAX_FAILS = 5
WINDOW = 15 * 60


def _ip(request):
    return (request.META.get("HTTP_CF_CONNECTING_IP")
            or request.META.get("HTTP_X_FORWARDED_FOR", "").split(",")[0].strip()
            or request.META.get("REMOTE_ADDR", ""))


class ThrottledLoginView(LoginView):
    """Login with a simple brute-force lock: 5 failures -> 15 minutes."""

    template_name = "accounts/login.html"
    redirect_authenticated_user = True

    def _key(self, request):
        return f"loginfail:{_ip(request)}:{request.POST.get('username', '').lower()[:60]}"

    def post(self, request, *args, **kwargs):
        if cache.get(self._key(request), 0) >= MAX_FAILS:
            form = self.get_form()
            form.add_error(None, "Too many failed attempts. Try again in 15 minutes.")
            return self.render_to_response(self.get_context_data(form=form))
        return super().post(request, *args, **kwargs)

    def form_invalid(self, form):
        key = self._key(self.request)
        cache.set(key, cache.get(key, 0) + 1, WINDOW)
        return super().form_invalid(form)

    def form_valid(self, form):
        cache.delete(self._key(self.request))
        return super().form_valid(form)


class RegisterForm(UserCreationForm):
    invite_code = forms.CharField(max_length=100, strip=True)

    def clean_invite_code(self):
        expected = os.environ.get("QUANTLAB_INVITE_CODE", "")
        given = self.cleaned_data["invite_code"]
        if not expected or not hmac.compare_digest(expected.encode(), given.encode()):
            raise forms.ValidationError("Wrong invite code.")
        return given


@login_not_required
def register(request):
    if not os.environ.get("QUANTLAB_INVITE_CODE"):
        return render(request, "accounts/register.html", {"closed": True})
    form = RegisterForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        user = form.save()
        StudentProfile.objects.get_or_create(user=user)
        login(request, user)
        messages.success(request, "Welcome! Add your Alpaca paper keys to start trading.")
        return redirect("account")
    return render(request, "accounts/register.html", {"form": form})


def _validate_paper_keys(key, secret):
    """Returns '' if the keys work on Alpaca PAPER, else a short reason."""
    try:
        from alpaca.trading.client import TradingClient
        TradingClient(key, secret, paper=True).get_account()
        return ""
    except Exception:  # noqa: BLE001
        return "Alpaca rejected these keys. Use PAPER trading keys (not live)."


def account(request):
    profile, _ = StudentProfile.objects.get_or_create(user=request.user)
    return render(request, "accounts/account.html", {"profile": profile})


@require_POST
def save_keys(request):
    key = (request.POST.get("api_key") or "").strip()
    secret = (request.POST.get("secret_key") or "").strip()
    if not (8 <= len(key) <= 100 and 8 <= len(secret) <= 200) or " " in key + secret:
        messages.error(request, "Enter both the key ID and the secret key.")
        return redirect("account")
    problem = _validate_paper_keys(key, secret)
    if problem:
        messages.error(request, problem)
        return redirect("account")
    profile, _ = StudentProfile.objects.get_or_create(user=request.user)
    profile.set_keys(key, secret)
    messages.success(request, "Keys saved. You can start trading.")
    return redirect("account")


@require_POST
def remove_keys(request):
    profile, _ = StudentProfile.objects.get_or_create(user=request.user)
    profile.clear_keys()
    from portfolio.models import DayTradeConfig
    DayTradeConfig.objects.filter(user=request.user).update(enabled=False)
    messages.success(request, "Keys removed.")
    return redirect("account")


class PasswordChange(PasswordChangeView):
    template_name = "accounts/password.html"
    success_url = reverse_lazy("account")
