from allauth.account.forms import SignupForm
from allauth.socialaccount.forms import SignupForm as SocialSignupForm
from django.contrib.auth import forms as admin_forms
from django.forms import EmailField
from django.utils.translation import gettext_lazy as _

from .models import Usuario


class UsuarioAdminChangeForm(admin_forms.UserChangeForm):
    class Meta(admin_forms.UserChangeForm.Meta):
        model = Usuario
        field_classes = {"email": EmailField}


class UsuarioAdminCreationForm(admin_forms.AdminUserCreationForm):
    """
    Form for Usuario Creation in the Admin Area.
    To change Usuario signup, see UsuarioSignupForm and UsuarioSocialSignupForm.
    """

    class Meta(admin_forms.UserCreationForm.Meta):
        model = Usuario
        fields = ("email",)
        field_classes = {"email": EmailField}
        error_messages = {
            "email": {"unique": _("Esse e-mail já está sendo usado.")},
        }


class UsuarioSignupForm(SignupForm):
    """
    Form that will be rendered on a Usuario sign up section/screen.
    Default fields will be added automatically.
    Check UsuarioSocialSignupForm for accounts created from social.
    """


class UsuarioSocialSignupForm(SocialSignupForm):
    """
    Renders the form when Usuario has signed up using social accounts.
    Default fields will be added automatically.
    See UsuarioSignupForm otherwise.
    """
