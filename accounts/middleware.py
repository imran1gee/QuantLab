from brokers import context


class CurrentUserMiddleware:
    """Makes request.user visible to AlpacaBroker() for the length of the request."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        context.set_user(request.user)      # AnonymousUser has no keys -> NoKeys
        try:
            return self.get_response(request)
        finally:
            context.clear()
