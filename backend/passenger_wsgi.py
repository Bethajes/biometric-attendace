import os
import sys

# 1. Define backend root path
BASE_DIR = os.path.dirname(os.path.abspath(__file__))

# 2. Add backend to Python path & fix working directory for .env discovery
sys.path.insert(0, BASE_DIR)
os.chdir(BASE_DIR)

# 3. Set Django production settings module
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings.production')

# 4. Load WSGI application
from django.core.wsgi import get_wsgi_application
application = get_wsgi_application()

# 5. Tell the deploy script which database the application uses
from attendance.services.deployment import record_database_in_use
record_database_in_use()
