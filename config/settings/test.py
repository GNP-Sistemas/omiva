"""
With these settings, tests run faster.
"""

from .base import *  # noqa: F403
from .base import APPS_DIR
from .base import TEMPLATES
from .base import env

# GENERAL
# ------------------------------------------------------------------------------
# https://docs.djangoproject.com/en/dev/ref/settings/#secret-key
SECRET_KEY = env(
    "DJANGO_SECRET_KEY",
    default="4oT9LsbE2mpgF695B8PajNAPZmDVD6FgDotdEomqEv4gH2R507tEPRZToKdQByfB",
)
# https://docs.djangoproject.com/en/dev/ref/settings/#test-runner
TEST_RUNNER = "django.test.runner.DiscoverRunner"

# PASSWORDS
# ------------------------------------------------------------------------------
# https://docs.djangoproject.com/en/dev/ref/settings/#password-hashers
PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]

# EMAIL
# ------------------------------------------------------------------------------
# https://docs.djangoproject.com/en/dev/ref/settings/#mailers
MAILERS = {"default": {"BACKEND": "django.core.mail.backends.locmem.EmailBackend"}}

# STATIC
# ------------------------------------------------------------------------------
# O collectstatic não roda nos testes; sem isto o WhiteNoise avisa que o
# STATIC_ROOT não existe. Os arquivos vêm dos finders, como em desenvolvimento.
# https://whitenoise.readthedocs.io/en/stable/django.html#WHITENOISE_AUTOREFRESH
WHITENOISE_AUTOREFRESH = True

# DEBUGGING FOR TEMPLATES
# ------------------------------------------------------------------------------
TEMPLATES[0]["OPTIONS"]["debug"] = True  # type: ignore[index]
# O checkout embutido renderiza pagamentos/pagamento_checkout_<provedor>.html,
# que vem com cada adaptador; o provedor dos testes (omiva/conftest.py) usa o
# desta pasta.
TEMPLATES[0]["DIRS"].append(str(APPS_DIR / "pagamentos" / "tests" / "templates"))  # type: ignore[index]

# MEDIA
# ------------------------------------------------------------------------------
# https://docs.djangoproject.com/en/dev/ref/settings/#media-url
MEDIA_URL = "http://media.testserver/"

# Celery
# ------------------------------------------------------------------------------
# Tasks rodam na hora, no mesmo processo, sem broker.
# https://docs.celeryq.dev/en/stable/userguide/configuration.html#task-always-eager
CELERY_TASK_ALWAYS_EAGER = True
# https://docs.celeryq.dev/en/stable/userguide/configuration.html#task-eager-propagates
CELERY_TASK_EAGER_PROPAGATES = True

# django-ratelimit
# ------------------------------------------------------------------------------
# Desligado por padrão para não travar os testes de fluxo (login/checkout
# repetidos no mesmo teste, por exemplo); os próprios testes de rate limit
# ligam de volta com override_settings(RATELIMIT_ENABLE=True).
RATELIMIT_ENABLE = False

# django-allauth
# ------------------------------------------------------------------------------
# Mesma lógica: os testes que usam staff (admin_client etc.) não precisam
# cadastrar TOTP; omiva/usuarios/tests/test_middleware.py liga de volta.
STAFF_MFA_OBRIGATORIO = False
# Fixo para os testes de login do admin não dependerem do .envs local
# (omiva/usuarios/admin.py lê o valor na importação).
DJANGO_ADMIN_FORCE_ALLAUTH = True

# Your stuff...
# ------------------------------------------------------------------------------
