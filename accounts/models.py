from django.contrib.auth.base_user import AbstractBaseUser, BaseUserManager
from django.contrib.auth.hashers import UNUSABLE_PASSWORD_PREFIX
from django.core.exceptions import ValidationError
from django.db import models

from .validators import normalize_mobile


class UserManager(BaseUserManager):
    def get_by_natural_key(self, username):
        return super().get_by_natural_key(normalize_mobile(username))

    async def aget_by_natural_key(self, username):
        return await super().aget_by_natural_key(normalize_mobile(username))


class User(AbstractBaseUser):
    id = models.BigAutoField(primary_key=True)
    mobile = models.CharField(max_length=11, unique=True)
    is_active = models.BooleanField(default=True)
    password = models.CharField(max_length=128, default=UNUSABLE_PASSWORD_PREFIX, editable=False)

    USERNAME_FIELD = "mobile"
    objects = UserManager()

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=models.Q(mobile__regex=r"^09[0-9]{9}$"),
                name="accounts_user_mobile_format",
            ),
            models.CheckConstraint(
                condition=models.Q(password__startswith=UNUSABLE_PASSWORD_PREFIX),
                name="accounts_user_password_disabled",
            ),
        ]

    def clean(self):
        # Django's default username normalization also accepts full-width digits.
        try:
            self.mobile = normalize_mobile(self.mobile)
        except ValidationError as error:
            raise ValidationError({"mobile": error}) from error
        if self.has_usable_password():
            raise ValidationError("ورود با گذرواژه مجاز نیست.")

    def save(self, *args, **kwargs):
        self.clean()
        super().save(*args, **kwargs)
