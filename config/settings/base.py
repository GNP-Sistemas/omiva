# ruff: noqa: ERA001, E501
"""Base settings to build other settings files upon."""

from pathlib import Path

import environ
from django.contrib.messages import constants as messages
from django.utils.csp import CSP

BASE_DIR = Path(__file__).resolve(strict=True).parent.parent.parent
# gnp_lms/
APPS_DIR = BASE_DIR / "gnp_lms"
env = environ.Env()

# GENERAL
# ------------------------------------------------------------------------------
# https://docs.djangoproject.com/en/dev/ref/settings/#debug
DEBUG = env.bool("DJANGO_DEBUG", False)
# Local time zone. Choices are
# http://en.wikipedia.org/wiki/List_of_tz_zones_by_name
# though not all of them may be available with every OS.
# In Windows, this must be set to your system time zone.
TIME_ZONE = "America/Sao_Paulo"
# https://docs.djangoproject.com/en/dev/ref/settings/#language-code
LANGUAGE_CODE = "pt-br"
# https://docs.djangoproject.com/en/dev/ref/settings/#languages
# from django.utils.translation import gettext_lazy as _
# LANGUAGES = [
#     ('en', _('English')),
#     ('fr-fr', _('French')),
#     ('pt-br', _('Portuguese')),
# ]
# https://docs.djangoproject.com/en/dev/ref/settings/#site-id
SITE_ID = 1
# Endereço público do site, sem barra no fim, para os links absolutos montados
# fora de uma request (e-mails enviados pelas tasks Celery, ver
# gnp_lms/core/emails.py). O Site acima não serve: a migration o fixa num
# domínio só, e produção e homologação rodam com domínios diferentes. Em
# produção vem do DOMINIO da stack (config/settings/production.py).
URL_BASE = "http://localhost:8000"
# https://docs.djangoproject.com/en/dev/ref/settings/#use-i18n
USE_I18N = True
# https://docs.djangoproject.com/en/dev/ref/settings/#use-tz
USE_TZ = True
# https://docs.djangoproject.com/en/dev/ref/settings/#locale-paths
LOCALE_PATHS = [str(BASE_DIR / "locale")]

# DATABASES
# ------------------------------------------------------------------------------
# https://docs.djangoproject.com/en/dev/ref/settings/#databases
DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": env("POSTGRES_DB", default="gnp_lms"),
        "USER": env("POSTGRES_USER", default="gnp_lms"),
        "PASSWORD": env("POSTGRES_PASSWORD"),
        "HOST": env("POSTGRES_HOST", default="postgres"),
        "PORT": env("POSTGRES_PORT", default=5432),
    }
}
DATABASES["default"]["ATOMIC_REQUESTS"] = True
# https://docs.djangoproject.com/en/stable/ref/settings/#std:setting-DEFAULT_AUTO_FIELD

# URLS
# ------------------------------------------------------------------------------
# https://docs.djangoproject.com/en/dev/ref/settings/#root-urlconf
ROOT_URLCONF = "config.urls"
# https://docs.djangoproject.com/en/dev/ref/settings/#wsgi-application
WSGI_APPLICATION = "config.wsgi.application"

# APPS
# ------------------------------------------------------------------------------
DJANGO_APPS = [
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.sites",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    # "django.contrib.humanize", # Handy template tags
    "django.contrib.admin",
    # Lookup unaccent da busca do catálogo (issue #246).
    "django.contrib.postgres",
    "django.forms",
]
THIRD_PARTY_APPS = [
    "crispy_forms",
    "crispy_bootstrap5",
    "allauth",
    "allauth.account",
    "allauth.mfa",
    "allauth.socialaccount",
    "django_celery_beat",
]

LOCAL_APPS = [
    "gnp_lms.core",
    "gnp_lms.usuarios",
    "gnp_lms.conteudos",
    "gnp_lms.vendas",
    "gnp_lms.pagamentos",
    "gnp_lms.paginas",
]
# https://docs.djangoproject.com/en/dev/ref/settings/#installed-apps
INSTALLED_APPS = DJANGO_APPS + THIRD_PARTY_APPS + LOCAL_APPS

# MIGRATIONS
# ------------------------------------------------------------------------------
# https://docs.djangoproject.com/en/dev/ref/settings/#migration-modules
MIGRATION_MODULES = {"sites": "gnp_lms.contrib.sites.migrations"}

# AUTHENTICATION
# ------------------------------------------------------------------------------
# https://docs.djangoproject.com/en/dev/ref/settings/#authentication-backends
AUTHENTICATION_BACKENDS = [
    "django.contrib.auth.backends.ModelBackend",
    "allauth.account.auth_backends.AuthenticationBackend",
]
# https://docs.djangoproject.com/en/dev/ref/settings/#auth-user-model
AUTH_USER_MODEL = "usuarios.Usuario"
# https://docs.djangoproject.com/en/dev/ref/settings/#login-redirect-url
LOGIN_REDIRECT_URL = "usuarios:redirect"
# https://docs.djangoproject.com/en/dev/ref/settings/#login-url
LOGIN_URL = "account_login"

# PASSWORDS
# ------------------------------------------------------------------------------
# https://docs.djangoproject.com/en/dev/ref/settings/#password-hashers
PASSWORD_HASHERS = [
    # https://docs.djangoproject.com/en/dev/topics/auth/passwords/#using-argon2-with-django
    "django.contrib.auth.hashers.Argon2PasswordHasher",
    "django.contrib.auth.hashers.PBKDF2PasswordHasher",
    "django.contrib.auth.hashers.PBKDF2SHA1PasswordHasher",
    "django.contrib.auth.hashers.BCryptSHA256PasswordHasher",
]
# https://docs.djangoproject.com/en/dev/ref/settings/#auth-password-validators
AUTH_PASSWORD_VALIDATORS = [
    {
        "NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator",
    },
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

# MIDDLEWARE
# ------------------------------------------------------------------------------
# https://docs.djangoproject.com/en/dev/ref/settings/#middleware
MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.middleware.csp.ContentSecurityPolicyMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.locale.LocaleMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "allauth.account.middleware.AccountMiddleware",
    "gnp_lms.core.middleware.RatelimitedMiddleware",
    "gnp_lms.usuarios.middleware.StaffMfaObrigatorioMiddleware",
]

# STATIC
# ------------------------------------------------------------------------------
# https://docs.djangoproject.com/en/dev/ref/settings/#static-root
STATIC_ROOT = str(BASE_DIR / "staticfiles")
# https://docs.djangoproject.com/en/dev/ref/settings/#static-url
STATIC_URL = "/static/"
# https://docs.djangoproject.com/en/dev/ref/contrib/staticfiles/#std:setting-STATICFILES_DIRS
STATICFILES_DIRS = [str(APPS_DIR / "static")]
# https://docs.djangoproject.com/en/dev/ref/contrib/staticfiles/#staticfiles-finders
STATICFILES_FINDERS = [
    "django.contrib.staticfiles.finders.FileSystemFinder",
    "django.contrib.staticfiles.finders.AppDirectoriesFinder",
]

# MEDIA
# ------------------------------------------------------------------------------
# https://docs.djangoproject.com/en/dev/ref/settings/#media-root
MEDIA_ROOT = str(APPS_DIR / "midia")
# https://docs.djangoproject.com/en/dev/ref/settings/#media-url
MEDIA_URL = "/midia/"

# MÍDIA PROTEGIDA (issue #195)
# ------------------------------------------------------------------------------
# Vídeos e arquivos pagos ficam fora de MEDIA_ROOT, num diretório que o nginx
# não serve em /midia/. Só saem por gnp_lms/conteudos/midia_protegida.py, que
# checa a posse a cada requisição e devolve X-Accel-Redirect.
MIDIA_PROTEGIDA_ROOT = env(
    "MIDIA_PROTEGIDA_ROOT", default=str(BASE_DIR / "midia_protegida")
)
# Prefixo público roteado pelo Traefik ao nginx (secure_link + proxy ao Django).
MIDIA_PROTEGIDA_URL = "/midia-protegida/"
# Location `internal` do nginx que aponta para MIDIA_PROTEGIDA_ROOT.
MIDIA_PROTEGIDA_X_ACCEL_PREFIX = "/_midia_protegida_interna/"
# Sem nginx na frente (runserver), o próprio Django entrega o arquivo.
MIDIA_PROTEGIDA_USAR_X_ACCEL = env.bool("MIDIA_PROTEGIDA_USAR_X_ACCEL", default=False)
# Segredo compartilhado com o secure_link_md5 do nginx. Vazio = deriva do
# SECRET_KEY (só serve sem nginx); em produção é obrigatório.
MIDIA_PROTEGIDA_SECURE_LINK_SECRET = env(
    "MIDIA_PROTEGIDA_SECURE_LINK_SECRET", default=""
)
# Validade das URLs assinadas. O player busca a playlist de novo quando elas
# expiram, então pode ser curta.
MIDIA_PROTEGIDA_URL_VALIDADE_SEGUNDOS = env.int(
    "MIDIA_PROTEGIDA_URL_VALIDADE_SEGUNDOS",
    default=10 * 60,
)

# https://docs.djangoproject.com/en/dev/ref/settings/#storages
STORAGES = {
    "default": {
        "BACKEND": "django.core.files.storage.FileSystemStorage",
    },
    "staticfiles": {
        "BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage",
    },
    "midia_protegida": {
        "BACKEND": "gnp_lms.conteudos.storage.MidiaProtegidaStorage",
    },
}

# TEMPLATES
# ------------------------------------------------------------------------------
# https://docs.djangoproject.com/en/dev/ref/settings/#templates
TEMPLATES = [
    {
        # https://docs.djangoproject.com/en/dev/ref/settings/#std:setting-TEMPLATES-BACKEND
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        # https://docs.djangoproject.com/en/dev/ref/settings/#dirs
        "DIRS": [str(APPS_DIR / "templates")],
        # https://docs.djangoproject.com/en/dev/ref/settings/#app-dirs
        "APP_DIRS": True,
        "OPTIONS": {
            # https://docs.djangoproject.com/en/dev/ref/settings/#template-context-processors
            "context_processors": [
                "django.template.context_processors.debug",
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.template.context_processors.i18n",
                "django.template.context_processors.media",
                "django.template.context_processors.static",
                "django.template.context_processors.tz",
                "django.template.context_processors.csp",
                "django.contrib.messages.context_processors.messages",
                "gnp_lms.usuarios.context_processors.allauth_settings",
                "gnp_lms.vendas.context_processors.carrinho",
                "gnp_lms.core.context_processors.sistema",
            ],
        },
    },
]

# https://docs.djangoproject.com/en/dev/ref/settings/#form-renderer
FORM_RENDERER = "django.forms.renderers.TemplatesSetting"

# http://django-crispy-forms.readthedocs.io/en/latest/install.html#template-packs
CRISPY_TEMPLATE_PACK = "bootstrap5"
CRISPY_ALLOWED_TEMPLATE_PACKS = "bootstrap5"

# MESSAGES
# ------------------------------------------------------------------------------
# https://docs.djangoproject.com/en/dev/ref/settings/#message-tags
# Os toasts (base/_mensagens.html) usam o level_tag como cor do Bootstrap
# (text-bg-*): "error" e "debug" não existem lá.
MESSAGE_TAGS = {
    messages.DEBUG: "secondary",
    messages.ERROR: "danger",
}

# FIXTURES
# ------------------------------------------------------------------------------
# https://docs.djangoproject.com/en/dev/ref/settings/#fixture-dirs
FIXTURE_DIRS = (str(APPS_DIR / "fixtures"),)

# SECURITY
# ------------------------------------------------------------------------------
# https://docs.djangoproject.com/en/dev/ref/settings/#session-cookie-httponly
SESSION_COOKIE_HTTPONLY = True
# https://docs.djangoproject.com/en/dev/ref/settings/#csrf-cookie-httponly
CSRF_COOKIE_HTTPONLY = True
# https://docs.djangoproject.com/en/dev/ref/settings/#x-frame-options
X_FRAME_OPTIONS = "DENY"

# CONTENT SECURITY POLICY (issue #157)
# ------------------------------------------------------------------------------
# https://docs.djangoproject.com/en/dev/ref/csp/
# JS e CSS do projeto ficam em arquivos de static/ (ver docs/frontend.rst), por
# isso não há 'unsafe-inline'. O nonce em style-src cobre o <style> da cor do
# painel (base/base.html) e o do admin. Domínios da Stripe conforme
# https://docs.stripe.com/security/guide#content-security-policy (Stripe.js,
# 3D Secure em hooks.stripe.com e Link). blob: em media-src/worker-src é do
# player HLS (MediaSource e worker do hls.js).
# Sem form-action: o Chrome aplica a diretiva ao redirect depois do POST, e o
# "Pagar agora" pode redirecionar ao checkout de um provedor
# (CobrancaCriada.url_pagamento), assim como o login social.
CSP_URL_RELATORIO = "/csp-relatorio/"
CSP_POLITICA = {
    "default-src": [CSP.SELF],
    "script-src": [
        CSP.SELF,
        "https://cdn.jsdelivr.net",
        "https://js.stripe.com",
        "https://*.js.stripe.com",
    ],
    "style-src": [CSP.SELF, CSP.NONCE, "https://cdn.jsdelivr.net"],
    "font-src": [CSP.SELF, "https://cdn.jsdelivr.net"],
    "img-src": [CSP.SELF, "data:", "https://*.stripe.com", "https://*.link.com"],
    "media-src": [CSP.SELF, "blob:"],
    "worker-src": [CSP.SELF, "blob:"],
    "connect-src": [
        CSP.SELF,
        "https://api.stripe.com",
        "https://link.com",
        "https://*.link.com",
    ],
    "frame-src": [
        "https://js.stripe.com",
        "https://*.js.stripe.com",
        "https://hooks.stripe.com",
        "https://link.com",
        "https://*.link.com",
    ],
    "object-src": [CSP.NONE],
    "base-uri": [CSP.SELF],
    "frame-ancestors": [CSP.NONE],
    "report-uri": [CSP_URL_RELATORIO],
}
# report-only: o navegador só relata as violações em CSP_URL_RELATORIO (rollout
# e desenvolvimento). enforce: bloqueia. off: sem header.
CSP_MODO = env.str(
    "DJANGO_CSP_MODO",
    default="report-only",
    choices=("report-only", "enforce", "off"),
)
SECURE_CSP = CSP_POLITICA if CSP_MODO == "enforce" else {}
SECURE_CSP_REPORT_ONLY = CSP_POLITICA if CSP_MODO == "report-only" else {}

# EMAIL
# ------------------------------------------------------------------------------
# https://docs.djangoproject.com/en/dev/ref/settings/#mailers
MAILERS = {
    "default": {
        "BACKEND": "django.core.mail.backends.smtp.EmailBackend",
        "OPTIONS": {"timeout": 5},
    },
}

# ADMIN
# ------------------------------------------------------------------------------
# Django Admin URL.
ADMIN_URL = "admin/"
# https://docs.djangoproject.com/en/dev/ref/settings/#admins
ADMINS = ['"Gustavo Nelson Paganelli" <gustavo@gnpsistemas.com.br>']
# https://docs.djangoproject.com/en/dev/ref/settings/#managers
MANAGERS = ADMINS
# https://cookiecutter-django.readthedocs.io/en/latest/settings.html#other-environment-settings
# Force the `admin` sign in process to go through the `django-allauth` workflow.
# Ligado por padrão: o login próprio do admin pula o 2FA e o rate limit (#199).
DJANGO_ADMIN_FORCE_ALLAUTH = env.bool("DJANGO_ADMIN_FORCE_ALLAUTH", default=True)

# LOGGING
# ------------------------------------------------------------------------------
# https://docs.djangoproject.com/en/dev/ref/settings/#logging
# See https://docs.djangoproject.com/en/dev/topics/logging for
# more details on how to customize your logging configuration.
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {
        "verbose": {
            "format": "%(levelname)s %(asctime)s %(module)s %(process)d %(thread)d %(message)s",
        },
    },
    "handlers": {
        "console": {
            "level": "DEBUG",
            "class": "logging.StreamHandler",
            "formatter": "verbose",
        },
    },
    "root": {"level": "INFO", "handlers": ["console"]},
}

REDIS_URL = env("REDIS_URL", default="redis://redis:6379/0")
REDIS_SSL = REDIS_URL.startswith("rediss://")

# Celery
# ------------------------------------------------------------------------------
# Lido por config/celery_app.py (namespace "CELERY"). O Redis já existente na
# stack serve de broker e de result backend.
if USE_TZ:
    # https://docs.celeryq.dev/en/stable/userguide/configuration.html#std:setting-timezone
    CELERY_TIMEZONE = TIME_ZONE
# https://docs.celeryq.dev/en/stable/userguide/configuration.html#std:setting-broker_url
CELERY_BROKER_URL = env("CELERY_BROKER_URL", default=REDIS_URL)
# https://docs.celeryq.dev/en/stable/userguide/configuration.html#std:setting-result_backend
CELERY_RESULT_BACKEND = CELERY_BROKER_URL
# https://docs.celeryq.dev/en/stable/userguide/configuration.html#result-extended
CELERY_RESULT_EXTENDED = True
# https://docs.celeryq.dev/en/stable/userguide/configuration.html#result-backend-always-retry
CELERY_RESULT_BACKEND_ALWAYS_RETRY = True
# https://docs.celeryq.dev/en/stable/userguide/configuration.html#result-backend-max-retries
CELERY_RESULT_BACKEND_MAX_RETRIES = 10
# https://docs.celeryq.dev/en/stable/userguide/configuration.html#std:setting-accept_content
CELERY_ACCEPT_CONTENT = ["json"]
# https://docs.celeryq.dev/en/stable/userguide/configuration.html#std:setting-task_serializer
CELERY_TASK_SERIALIZER = "json"
# https://docs.celeryq.dev/en/stable/userguide/configuration.html#std:setting-result_serializer
CELERY_RESULT_SERIALIZER = "json"
# https://docs.celeryq.dev/en/stable/userguide/configuration.html#task-time-limit
CELERY_TASK_TIME_LIMIT = 5 * 60
# https://docs.celeryq.dev/en/stable/userguide/configuration.html#task-soft-time-limit
CELERY_TASK_SOFT_TIME_LIMIT = 60
# https://docs.celeryq.dev/en/stable/userguide/configuration.html#worker-send-task-events
CELERY_WORKER_SEND_TASK_EVENTS = True
# https://docs.celeryq.dev/en/stable/userguide/configuration.html#std-setting-task_send_sent_event
CELERY_TASK_SEND_SENT_EVENT = True
# https://docs.celeryq.dev/en/stable/userguide/configuration.html#broker-connection-retry-on-startup
CELERY_BROKER_CONNECTION_RETRY_ON_STARTUP = True
# Agenda do beat no banco (django-celery-beat), editável pelo admin em
# "Periodic tasks"; o beat percebe mudanças sem reiniciar. As entradas de
# cada app são criadas por data migration (ver
# pagamentos/migrations/0006_agendar_reconciliacoes.py).
# https://django-celery-beat.readthedocs.io/
CELERY_BEAT_SCHEDULER = "django_celery_beat.schedulers:DatabaseScheduler"
# A transcodificação de vídeo vai para uma fila própria, consumida por um
# worker de concorrência 1 (celeryworker-hls em docker-compose.production.yml).
CELERY_TASK_ROUTES = {
    "gnp_lms.conteudos.tasks.gerar_hls_video": {"queue": "hls"},
}


# django-allauth
# ------------------------------------------------------------------------------
ACCOUNT_ALLOW_REGISTRATION = env.bool("DJANGO_ACCOUNT_ALLOW_REGISTRATION", True)
# https://docs.allauth.org/en/latest/account/configuration.html
ACCOUNT_LOGIN_METHODS = {"email"}
# https://docs.allauth.org/en/latest/account/configuration.html
ACCOUNT_SIGNUP_FIELDS = ["email*", "password1*", "password2*"]
# https://docs.allauth.org/en/latest/account/configuration.html
ACCOUNT_USER_MODEL_USERNAME_FIELD = None
# https://docs.allauth.org/en/latest/account/configuration.html
ACCOUNT_EMAIL_VERIFICATION = "mandatory"
# Conta com um e-mail só: adicionar um novo vira troca, concluída quando ele é
# verificado. Trocar e-mail exige reautenticação e o endereço antigo é avisado.
# https://docs.allauth.org/en/latest/account/configuration.html
ACCOUNT_CHANGE_EMAIL = True
# https://docs.allauth.org/en/latest/account/configuration.html
ACCOUNT_REAUTHENTICATION_REQUIRED = True
# https://docs.allauth.org/en/latest/account/configuration.html
ACCOUNT_EMAIL_NOTIFICATIONS = True
# https://docs.allauth.org/en/latest/account/configuration.html
ACCOUNT_ADAPTER = "gnp_lms.usuarios.adapters.AccountAdapter"
# https://docs.allauth.org/en/latest/account/forms.html
ACCOUNT_FORMS = {"signup": "gnp_lms.usuarios.forms.UsuarioSignupForm"}
# https://docs.allauth.org/en/latest/socialaccount/configuration.html
SOCIALACCOUNT_ADAPTER = "gnp_lms.usuarios.adapters.SocialAccountAdapter"
# https://docs.allauth.org/en/latest/socialaccount/configuration.html
SOCIALACCOUNT_FORMS = {"signup": "gnp_lms.usuarios.forms.UsuarioSocialSignupForm"}
# Staff e superuser sem TOTP são levados a ativá-lo antes de usar o sistema
# (ver gnp_lms.usuarios.middleware.StaffMfaObrigatorioMiddleware).
STAFF_MFA_OBRIGATORIO = env.bool("DJANGO_STAFF_MFA_OBRIGATORIO", default=True)


# Your stuff...
# ------------------------------------------------------------------------------

# Pagamentos
# ------------------------------------------------------------------------------
# Provedor usado para criar novas cobranças. Precisa ser uma chave registrada
# em gnp_lms.pagamentos.gateways.GATEWAYS.
PAGAMENTOS_GATEWAY_PADRAO = env("PAGAMENTOS_GATEWAY_PADRAO", default="stripe")
STRIPE_API_KEY = env("STRIPE_API_KEY", default="")
STRIPE_PUBLIC_KEY = env("STRIPE_PUBLIC_KEY", default="")
STRIPE_WEBHOOK_SECRET = env("STRIPE_WEBHOOK_SECRET", default="")
# Prefixo somado ao pk do Pagamento nas idempotency keys enviadas à Stripe
# (ver gnp_lms.pagamentos.services.chave_idempotencia) — evita que dois
# ambientes usando o mesmo modo (test/live) de chave colidam nas mesmas
# chaves (pk 42 de um pisando no pk 42 do outro). Aqui tem default para
# desenvolvimento/testes não exigirem configuração; em produção
# (config/settings/production.py) é obrigatório, para forçar um valor
# distinto por ambiente real — ver também pagamentos.W003 em checks.py.
STRIPE_IDEMPOTENCY_PREFIX = env("STRIPE_IDEMPOTENCY_PREFIX", default="gnp-lms")
