import hashlib

from rest_framework.throttling import ScopedRateThrottle


class LoginRateThrottle(ScopedRateThrottle):
    """Throttle password attempts by source address and normalized identity."""

    def get_cache_key(self, request, view):
        identity = str(request.data.get("email", "")).strip().casefold()
        identity_digest = hashlib.sha256(identity.encode("utf-8")).hexdigest()[:32]
        return self.cache_format % {
            "scope": self.scope,
            "ident": f"{self.get_ident(request)}:{identity_digest}",
        }
