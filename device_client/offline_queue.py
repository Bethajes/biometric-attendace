"""Offline event queue for handling internet outages.

Stores attendance events and enrollment results locally when the server
is unreachable, then synchronizes them when connectivity returns.
Uses idempotency keys to prevent duplicate events.
"""

import json
import time
import uuid
from pathlib import Path

from .config import BASE_DIR

QUEUE_FILE = BASE_DIR / 'offline_queue.json'


class OfflineQueue:
    """Persistent queue for events that could not be sent to the server."""

    def __init__(self):
        self._events = self._load()

    def _load(self):
        if QUEUE_FILE.exists():
            try:
                with open(QUEUE_FILE, 'r') as f:
                    return json.load(f)
            except (json.JSONDecodeError, OSError):
                pass
        return []

    def _save(self):
        with open(QUEUE_FILE, 'w') as f:
            json.dump(self._events, f, indent=2)

    def enqueue(self, event_type: str, data: dict) -> str:
        """Add an event to the queue.

        Returns a unique event_id for idempotency.
        """
        event_id = str(uuid.uuid4())
        entry = {
            'event_id': event_id,
            'event_type': event_type,
            'data': data,
            'created_at': time.time(),
            'attempts': 0,
        }
        self._events.append(entry)
        self._save()
        return event_id

    def get_pending(self) -> list:
        """Return all pending events."""
        return list(self._events)

    def mark_sent(self, event_id: str):
        """Remove an event from the queue after successful delivery."""
        self._events = [e for e in self._events if e['event_id'] != event_id]
        self._save()

    def mark_failed(self, event_id: str):
        """Increment attempt count for a failed event."""
        for entry in self._events:
            if entry['event_id'] == event_id:
                entry['attempts'] += 1
                entry['last_attempt'] = time.time()
                break
        self._save()

    def clear_old(self, max_age_seconds: int = 86400):
        """Remove events older than max_age_seconds."""
        cutoff = time.time() - max_age_seconds
        self._events = [e for e in self._events if e.get('created_at', 0) > cutoff]
        self._save()

    @property
    def count(self) -> int:
        return len(self._events)
