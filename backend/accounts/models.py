from django.contrib.auth.models import AbstractUser
from django.db import models
from django.db.models.functions import Lower


class Role(models.TextChoices):
    VIEWER = "viewer", "Viewer"      # read
    EDITOR = "editor", "Editor"      # read + edit
    APPROVER = "approver", "Approver"  # read + edit + approve
    ADMIN = "admin", "Admin"  # approver + manage users and access
    OWNER = "owner", "God admin"  # one person (auth.owner): also makes and unmakes admins; nobody can change them


ROLE_RANK = {Role.VIEWER: 0, Role.EDITOR: 1, Role.APPROVER: 2, Role.ADMIN: 3, Role.OWNER: 4}
ADMIN_ROLES = (Role.ADMIN, Role.OWNER)  # reach every database, manage people


class User(AbstractUser):
    email = models.EmailField(unique=True)
    role = models.CharField(max_length=16, choices=Role.choices, default=Role.VIEWER)

    class Meta(AbstractUser.Meta):
        # emails are stored trimmed and lower-cased (accounts.services.normalize_email); this keeps
        # "Nolan@Gmail.com" and "nolan@gmail.com" from ever being two users, whoever writes the row
        constraints = [
            models.UniqueConstraint(Lower("email"), name="accounts_user_email_ci_unique"),
            models.UniqueConstraint(fields=["role"], condition=models.Q(role="owner"), name="accounts_user_one_owner"),
        ]

    @property
    def rank(self) -> int:
        return ROLE_RANK[Role(self.role)]

    @property
    def can_read(self) -> bool:
        return self.rank >= ROLE_RANK[Role.VIEWER]

    @property
    def can_edit(self) -> bool:
        return self.rank >= ROLE_RANK[Role.EDITOR]

    @property
    def can_approve(self) -> bool:
        return self.rank >= ROLE_RANK[Role.APPROVER]

    @property
    def can_admin(self) -> bool:
        return self.rank >= ROLE_RANK[Role.ADMIN]

    @property
    def is_owner(self) -> bool:
        return self.role == Role.OWNER


GRANT_ROLES = (Role.VIEWER, Role.EDITOR, Role.APPROVER)  # admin is global, never a grant
GRANT_NONE = "none"  # a deny on one database under a `*` grant; never on `*` itself (no row means none there)
GRANT_CHOICES = [(r.value, r.label) for r in GRANT_ROLES] + [(GRANT_NONE, "None")]


class SchemaGrant(models.Model):
    """A user's level on one database (a managed Postgres schema), or on all of them with schema `*`.

    The user's global role caps it; `accounts.access` is the only place that reads grants to decide.
    """

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="schema_grants")
    schema = models.CharField(max_length=63)  # a managed database name, or "*" (all, including later ones)
    role = models.CharField(max_length=16, choices=GRANT_CHOICES)  # GRANT_NONE only for a specific database
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["user_id", "schema"]
        constraints = [
            models.UniqueConstraint(fields=["user", "schema"], name="accounts_schemagrant_user_schema_unique"),
            models.CheckConstraint(
                condition=models.Q(role__in=[c for c, _ in GRANT_CHOICES]) & ~models.Q(schema="*", role=GRANT_NONE),
                name="accounts_schemagrant_role_valid"),
        ]

    def __str__(self) -> str:
        return f"{self.user_id}:{self.schema}={self.role}"


class McpToken(models.Model):
    """A personal access token for MCP clients (Claude Desktop, Cursor, ...).

    Only a hash is stored. The raw token is shown once, when it is created.
    """

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="mcp_tokens")
    name = models.CharField(max_length=64)
    token_hash = models.CharField(max_length=64, unique=True)
    prefix = models.CharField(max_length=12)  # first characters, so people can tell tokens apart
    created_at = models.DateTimeField(auto_now_add=True)
    last_used_at = models.DateTimeField(null=True, blank=True)
    revoked_at = models.DateTimeField(null=True, blank=True)
    # OAuth tokens only: the access token expires and is renewed with the refresh token (manual tokens never expire)
    expires_at = models.DateTimeField(null=True, blank=True)
    refresh_hash = models.CharField(max_length=64, blank=True, default="", db_index=True)

    class Meta:
        ordering = ["-created_at"]


class OAuthClient(models.Model):
    """An MCP client (Claude, Gemini, ...) that registered itself (RFC 7591)."""

    client_id = models.CharField(max_length=64, unique=True)
    name = models.CharField(max_length=100)
    redirect_uris = models.JSONField(default=list)
    created_at = models.DateTimeField(auto_now_add=True)


class OAuthCode(models.Model):
    """A one-time authorization code, bound to the client, the redirect and the PKCE challenge."""

    code_hash = models.CharField(max_length=64, unique=True)
    client = models.ForeignKey(OAuthClient, on_delete=models.CASCADE)
    user = models.ForeignKey(User, on_delete=models.CASCADE)
    redirect_uri = models.TextField()
    code_challenge = models.CharField(max_length=128)
    expires_at = models.DateTimeField()
    used = models.BooleanField(default=False)
