import uuid

from django.contrib.auth.models import AbstractUser, BaseUserManager
from django.db import models
from django.db.models.functions import Lower
from django.utils import timezone as django_timezone


class UserManager(BaseUserManager):
    use_in_migrations = True

    def create_user(self, email, password=None, **extra_fields):
        if not email:
            raise ValueError('An email address is required.')
        user = self.model(email=email.strip().lower(), **extra_fields)
        user.set_password(password)
        user.save(using=self._db)
        return user

    def create_superuser(self, email, password=None, **extra_fields):
        extra_fields.setdefault('is_staff', True)
        extra_fields.setdefault('is_superuser', True)
        extra_fields.setdefault('role', 'director')
        extra_fields.setdefault('status', 'active')
        if not extra_fields['is_staff'] or not extra_fields['is_superuser']:
            raise ValueError('A superuser must have staff and superuser permissions.')
        return self.create_user(email, password, **extra_fields)


class User(AbstractUser):
    """A Communication Centre user who has entered Events, or an agent synced from it.

    Nobody has a usable password: identity and role arrive with each entry pass
    from the Communication Centre, keyed by cc_user_id.
    """
    class Role(models.TextChoices):
        DIRECTOR = 'director', 'Director'
        AGENT = 'agent', 'Agent'

    class Status(models.TextChoices):
        ACTIVE = 'active', 'Active'
        PENDING = 'pending', 'Pending'
        SUSPENDED = 'suspended', 'Suspended'

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    username = None
    email = models.EmailField(unique=True)
    full_name = models.CharField(max_length=255)
    role = models.CharField(max_length=10, choices=Role.choices, default=Role.AGENT)
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.ACTIVE)
    # The Communication Centre's auth_user id.
    cc_user_id = models.IntegerField(unique=True, null=True, blank=True)
    # The agent's Zoom Phone line (E.164), sent by the Communication Centre: calls are dialled from it.
    zoom_phone_number = models.CharField(max_length=20, blank=True, default='')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    USERNAME_FIELD = 'email'
    REQUIRED_FIELDS = ['full_name']
    objects = UserManager()

    class Meta:
        constraints = [models.UniqueConstraint(Lower('email'), name='accounts_email_ci_unique')]

    def save(self, *args, **kwargs):
        self.email = self.email.strip().lower()
        super().save(*args, **kwargs)

    @property
    def is_director(self):
        return self.is_active and self.status == self.Status.ACTIVE and (
            self.is_superuser or self.role == self.Role.DIRECTOR
        )


class EntryPassUse(models.Model):
    """Each entry pass is accepted once; its id is recorded here when used."""
    jti = models.CharField(max_length=64, primary_key=True)
    used_at = models.DateTimeField(default=django_timezone.now, db_index=True)


class ExternalIdentity(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(User, on_delete=models.PROTECT, related_name='external_identities')
    provider = models.CharField(max_length=40)
    subject = models.CharField(max_length=255)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['provider', 'subject'], name='external_subject_unique')]
