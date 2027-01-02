import json
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase

from attendance.services.ingestion import REASONS, TOO_SOON

DOCS = Path(settings.BASE_DIR).parent / 'docs'


class DeviceProtocolTests(SimpleTestCase):
    def test_the_document_and_the_schema_know_every_reason_of_the_server(self):
        schema = json.loads((DOCS / 'device-protocol.schema.json').read_text(encoding='utf-8'))
        described = set(schema['$defs']['result']['properties']['reason']['enum'])
        self.assertEqual(described, {*REASONS, TOO_SOON, 'accepted', 'server_error'})
        text = (DOCS / 'device-protocol.md').read_text(encoding='utf-8')
        self.assertEqual([reason for reason in described if f'| `{reason}` |' not in text], [])
