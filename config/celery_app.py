import os

from celery import Celery

# Define o módulo de settings padrão para o programa "celery" (worker/beat).
# O Django em si usa o DJANGO_SETTINGS_MODULE do ambiente; este default só
# vale se a variável não estiver definida (ex.: rodando o worker na mão).
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings.local")

app = Celery("gnp_lms")

# Toda configuração do Celery vem do settings do Django, com prefixo CELERY_
# (ex.: CELERY_BROKER_URL -> broker_url).
app.config_from_object("django.conf:settings", namespace="CELERY")

# Carrega o tasks.py de cada app em INSTALLED_APPS.
app.autodiscover_tasks()


@app.task(bind=True)
def debug_task(self):
    """Smoke test: `debug_task.delay()` no shell deve aparecer no log do worker."""
    return f"Request: {self.request!r}"
