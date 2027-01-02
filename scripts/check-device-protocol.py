"""Compare every example in docs/device-protocol.md with its JSON schema.

    pip install jsonschema && python scripts/check-device-protocol.py
"""

import json
import re
import sys
from pathlib import Path

from jsonschema import Draft202012Validator

DOCS = Path(__file__).resolve().parent.parent / 'docs'
schema = json.loads((DOCS / 'device-protocol.schema.json').read_text(encoding='utf-8'))
Draft202012Validator.check_schema(schema)
examples = re.findall(r'```json (\S+)\n(.*?)```', (DOCS / 'device-protocol.md').read_text(encoding='utf-8'), re.S)
messages = {name for name in schema['$defs'] if '.' in name}
wrong = [f'{name}: no example' for name in sorted(messages - {name for name, _ in examples})]
for name, text in examples:
    check = Draft202012Validator({'$ref': f'#/$defs/{name}', '$defs': schema['$defs']})
    wrong += [f'{name}: {error.json_path}: {error.message}' for error in check.iter_errors(json.loads(text))]
if wrong:
    sys.exit('\n'.join(wrong))
print(f'{len(examples)} examples fit the schema')
