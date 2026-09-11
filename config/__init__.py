# Garante que o app Celery é importado quando o Django sobe, para que o
# decorator shared_task dos apps use esta instância.
from .celery_app import app as celery_app

__all__ = ("celery_app",)
