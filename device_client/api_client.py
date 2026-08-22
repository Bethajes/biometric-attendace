"""HTTP client for communicating with the SmartAttend Django API."""

import requests


class DjangoApiClient:
    """HTTP client for the SmartAttend API with optional device authentication."""

    def __init__(self, base_url: str, api_key: str = ''):
        self.base_url = base_url.rstrip('/') + '/'
        self.api_key = api_key

    def _headers(self):
        """Build request headers including auth token if available."""
        headers = {'Content-Type': 'application/json'}
        if self.api_key:
            headers['Authorization'] = f'Bearer {self.api_key}'
        return headers

    def _json_or_empty(self, response):
        if response.headers.get('content-type', '').startswith('application/json'):
            return response.json()
        return {}

    def post(self, path: str, data=None, timeout=10):
        url = f"{self.base_url}{path.lstrip('/')}"
        try:
            response = requests.post(
                url, json=data or {},
                headers=self._headers(),
                timeout=timeout,
            )
            return response.status_code, self._json_or_empty(response)
        except requests.exceptions.ConnectionError:
            return 0, {'error': 'Connection failed'}
        except requests.exceptions.Timeout:
            return 0, {'error': 'Request timed out'}
        except requests.exceptions.RequestException as exc:
            return 0, {'error': str(exc)}

    def get(self, path: str, timeout=10):
        url = f"{self.base_url}{path.lstrip('/')}"
        try:
            response = requests.get(
                url,
                headers=self._headers(),
                timeout=timeout,
            )
            return response.status_code, self._json_or_empty(response)
        except requests.exceptions.ConnectionError:
            return 0, {'error': 'Connection failed'}
        except requests.exceptions.Timeout:
            return 0, {'error': 'Request timed out'}
        except requests.exceptions.RequestException as exc:
            return 0, {'error': str(exc)}
