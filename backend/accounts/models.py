from django.conf import settings
from django.db import models
from django.utils import timezone


class SignInFailure(models.Model):
    """One wrong password. Kept for a day, to slow down guessing.

    See ``accounts/sign_in_limit.py``. Deleting a person's rows in Django admin
    lets them try again at once.
    """

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.CASCADE, related_name='+',
        help_text='Empty when no account has the username that was typed.',
    )
    # A keyed hash of what was typed, never the text itself: people sometimes
    # type their password into the username box.
    username_hash = models.CharField(max_length=64, editable=False)
    address = models.CharField(max_length=45, help_text='Network address of the visitor.')
    created_at = models.DateTimeField(default=timezone.now, db_index=True)

    class Meta:
        ordering = ['-created_at']
        verbose_name = 'failed sign-in'
        indexes = [
            models.Index(fields=['username_hash', 'created_at'], name='signin_username_idx'),
            models.Index(fields=['address', 'created_at'], name='signin_address_idx'),
        ]

    def __str__(self):
        return f'{self.user or "unknown username"} from {self.address} at {self.created_at:%Y-%m-%d %H:%M}'
