from django.core.exceptions import PermissionDenied

from .sign_in_limit import seconds_to_wait


class SignInLimitBackend:
    """Refuses a sign-in after repeated failures, before any password is checked.

    It must come first in ``AUTHENTICATION_BACKENDS``. It never signs anybody
    in, so it deliberately has no ``get_user``.
    """

    def authenticate(self, request, username=None, **credentials):
        if request is not None and username is not None and seconds_to_wait(request, username):
            # Stops Django from asking the next backend.
            raise PermissionDenied
        return None
